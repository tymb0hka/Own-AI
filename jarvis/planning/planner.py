"""Планировщик: быстрый путь + нейросеть + проверка плана.

Порядок:
1. быстрые локальные правила (без сети);
2. структурированный запрос к модели (JSON по схеме);
3. строгий разбор и проверка каждого шага;
4. при ошибке формата — ровно одна попытка исправления;
5. при недоступности модели — корректное сообщение, агент не падает.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..models.base import ChatMessage, ModelError, ModelUnavailable
from ..prompts import PLAN_SCHEMA, planning_messages, report_messages
from ..tools.registry import ToolRegistry
from ..tools.validation import ArgumentError, validate_arguments
from .fast_commands import FastCommandMatcher
from .plan import Plan, PlanFormatError
from .references import validate_plan_references

MAX_HISTORY_FOR_PLAN = 4


@dataclass(frozen=True)
class PlanningOutcome:
    kind: str  # plan | clarify | chat | unavailable | error
    plan: Plan | None = None
    message: str = ""
    source: str = "llm"
    details: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.kind in {"plan", "clarify", "chat"}


@dataclass(frozen=True)
class PlanValidation:
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors


def extract_json(text: str) -> Any:
    """Достаёт JSON из ответа модели, допуская обрамление ```json."""

    if not isinstance(text, str) or not text.strip():
        raise PlanFormatError("модель вернула пустой ответ")
    candidate = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", candidate, re.DOTALL)
    if fence:
        candidate = fence.group(1).strip()
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(candidate[start : end + 1])
            except json.JSONDecodeError as exc:
                raise PlanFormatError(f"некорректный JSON: {exc.msg}") from exc
        raise PlanFormatError("ответ не содержит JSON-объекта")


class PlanValidator:
    """Проверяет план до выполнения: инструменты, аргументы, ссылки."""

    def __init__(self, registry: ToolRegistry, *, max_steps: int = 8) -> None:
        self.registry = registry
        self.max_steps = max_steps

    def validate(self, plan: Plan) -> PlanValidation:
        errors: list[str] = []
        if len(plan.steps) > self.max_steps:
            errors.append(f"в плане {len(plan.steps)} шагов, допустимо не более {self.max_steps}")

        payload_steps = [{"arguments": step.arguments} for step in plan.steps]
        errors.extend(validate_plan_references(payload_steps))

        for step in plan.steps:
            tool = self.registry.get(step.tool)
            if tool is None:
                available = ", ".join(self.registry.names)
                errors.append(f"шаг {step.number}: неизвестный инструмент «{step.tool}». Доступно: {available}")
                continue
            masked = _mask_with_schema(step.arguments, tool.parameters)
            try:
                validate_arguments(tool.parameters, masked)
            except ArgumentError as exc:
                errors.append(f"шаг {step.number} ({step.tool}): {exc}")
        return PlanValidation(tuple(errors))


def _mask_references(value: Any, spec: Mapping[str, Any] | None = None) -> Any:
    """Заменяет ссылки на шаги значениями-заглушками для проверки типов."""

    if isinstance(value, str):
        def replacement(match: re.Match[str]) -> str:
            return "" if spec is None else _placeholder(spec)

        return re.sub(r"\{\{\s*step_\d+(?:\.\w+)*\s*\}\}", replacement, value)
    if isinstance(value, Mapping):
        return {key: _mask_references(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_references(item) for item in value]
    return value


def _placeholder(spec: Mapping[str, Any]) -> str:
    kind = spec.get("type", "string")
    if kind == "integer":
        return str(spec.get("minimum", 0) if isinstance(spec.get("minimum"), int) else 1)
    if kind == "number":
        return "1"
    if kind == "boolean":
        return "true"
    return "значение"


def _mask_with_schema(step_args: Mapping[str, Any], schema: Mapping[str, Any]) -> dict[str, Any]:
    """Более аккуратная маскировка: учитывает тип каждого поля."""

    properties = schema.get("properties", {}) if isinstance(schema, Mapping) else {}
    masked: dict[str, Any] = {}
    for key, value in step_args.items():
        spec = properties.get(key) if isinstance(properties, Mapping) else None
        mask = re.compile(r"\{\{\s*step_\d+(?:\.\w+)*\s*\}\}")
        if isinstance(value, str) and mask.fullmatch(value.strip()) and isinstance(spec, Mapping):
            masked[key] = _placeholder(spec)
        else:
            masked[key] = _mask_references(value, spec if isinstance(spec, Mapping) else None)
    return masked


class Planner:
    def __init__(
        self,
        provider,
        registry: ToolRegistry,
        *,
        max_steps: int = 8,
        fast_matcher: FastCommandMatcher | None = None,
        logger=None,
        clock=time.monotonic,
        max_response_tokens: int = 900,
        planning_timeout: float | None = None,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.max_steps = max_steps
        self.fast = fast_matcher if fast_matcher is not None else FastCommandMatcher()
        self.logger = logger
        self._clock = clock
        self.max_response_tokens = max_response_tokens
        self.planning_timeout = planning_timeout
        self.validator = PlanValidator(registry, max_steps=max_steps)
        self.last_validation: PlanValidation = PlanValidation()

    # ------------------------------------------------------------------
    # Основной вход
    # ------------------------------------------------------------------
    def plan(
        self,
        user_text: str,
        *,
        history: Sequence[ChatMessage] = (),
        allow_fast: bool = True,
        feedback: str | None = None,
    ) -> PlanningOutcome:
        if not isinstance(user_text, str) or not user_text.strip():
            return PlanningOutcome(kind="error", message="пустое поручение", source="local")

        if allow_fast and feedback is None:
            fast_plan = self.fast.match(user_text)
            if fast_plan is not None:
                validation = self.validator.validate(fast_plan)
                if validation.ok:
                    return PlanningOutcome(kind="plan", plan=fast_plan, source="fast")
                # если правило дало невалидный план — передаём задачу модели

        outcome = self._ask_model(user_text, history=history, feedback=feedback)
        return outcome

    # ------------------------------------------------------------------
    def _ask_model(
        self,
        user_text: str,
        *,
        history: Sequence[ChatMessage],
        feedback: str | None,
    ) -> PlanningOutcome:
        messages = planning_messages(
            user_text=user_text,
            tools=self.registry.catalog(),
            history=list(history)[-MAX_HISTORY_FOR_PLAN:],
            max_steps=self.max_steps,
        )
        if feedback:
            messages.append(ChatMessage.user(f"Дополнительный контекст от системы: {feedback}"))

        plan, error = self._request_and_parse(messages, origin="llm")
        if plan is not None:
            return self._finalize(plan, user_text)

        if error is None:
            return PlanningOutcome(
                kind="unavailable",
                message="Локальная нейросеть недоступна. Простые команды продолжают работать.",
                source="llm",
            )

        # Одна попытка исправления
        repair_messages = list(messages)
        repair_messages.append(ChatMessage.assistant(error["raw"]))
        repair_messages.append(ChatMessage.user(error["repair"]))
        repaired, second_error = self._request_and_parse(repair_messages, origin="repair")
        if repaired is not None:
            return self._finalize(repaired, user_text)

        if second_error is None:
            return PlanningOutcome(
                kind="unavailable",
                message="Локальная нейросеть недоступна. Простые команды продолжают работать.",
                source="llm",
            )
        return PlanningOutcome(
            kind="error",
            message="Не удалось получить корректный план от нейросети.",
            details=tuple(second_error.get("details", ())),
            source="llm",
        )

    # ------------------------------------------------------------------
    def _request_and_parse(self, messages, *, origin: str) -> tuple[Plan | None, dict[str, Any] | None]:
        started = self._clock()
        try:
            reply = self.provider.chat(
                messages,
                format_schema=PLAN_SCHEMA,
                temperature=0.1,
                max_tokens=self.max_response_tokens,
                timeout=self.planning_timeout,
            )
        except ModelUnavailable as exc:
            self._log_call("planning", False, started, str(exc))
            return None, None
        except ModelError as exc:
            self._log_call("planning", False, started, str(exc))
            return None, {
                "raw": "",
                "repair": f"Ошибка модели: {exc}. Верни корректный JSON-план.",
                "details": (str(exc),),
            }
        self._log_call("planning", True, started)

        prompt_error = ""
        try:
            payload = extract_json(reply.content)
            plan = Plan.from_payload(payload, max_steps=self.max_steps, origin=origin)
        except PlanFormatError as exc:
            prompt_error = str(exc)
            return None, {
                "raw": reply.content,
                "repair": _repair_text(prompt_error),
                "details": (prompt_error,),
            }

        validation = self.validator.validate(plan)
        self.last_validation = validation
        if not validation.ok:
            errors = "; ".join(validation.errors)
            return None, {
                "raw": reply.content,
                "repair": _repair_text("план не прошёл проверку: " + errors),
                "details": validation.errors,
            }
        return plan, None

    # ------------------------------------------------------------------
    def _finalize(self, plan: Plan, user_text: str) -> PlanningOutcome:
        if plan.is_empty:
            if plan.needs_clarification:
                return PlanningOutcome(kind="clarify", plan=plan, message=plan.clarification, source=plan.origin)
            return PlanningOutcome(
                kind="chat",
                plan=plan,
                message="Для этого поручения инструменты не требуются.",
                source=plan.origin,
            )
        return PlanningOutcome(kind="plan", plan=plan, message=plan.goal, source=plan.origin)

    # ------------------------------------------------------------------
    # Режим обычного диалога (без подмены системного профиля модели)
    # ------------------------------------------------------------------
    def chat_reply(self, user_text: str, *, history: Sequence[ChatMessage] = ()) -> str:
        messages = list(history) + [ChatMessage.user(user_text)]
        if not messages:
            messages = [ChatMessage.user(user_text)]
        started = self._clock()
        try:
            reply = self.provider.chat(messages, temperature=0.6, max_tokens=400, timeout=self.planning_timeout)
        except ModelError as exc:
            self._log_call("dialog", False, started, str(exc))
            raise
        self._log_call("dialog", True, started)
        return reply.content.strip()

    # ------------------------------------------------------------------
    # Режим краткого отчёта
    # ------------------------------------------------------------------
    def summarize(self, user_text: str, results: Sequence[Mapping[str, Any]]) -> str | None:
        messages = report_messages(user_text=user_text, results=results)
        started = self._clock()
        try:
            reply = self.provider.chat(messages, temperature=0.3, max_tokens=300, timeout=self.planning_timeout)
        except ModelError as exc:
            self._log_call("report", False, started, str(exc))
            return None
        self._log_call("report", True, started)
        return reply.content.strip() or None

    # ------------------------------------------------------------------
    def _log_call(self, mode: str, ok: bool, started: float, detail: str | None = None) -> None:
        if self.logger is not None:
            self.logger.model_call(mode, ok, self._clock() - started, detail)


def _repair_text(error: str) -> str:
    """Текст запроса на исправление плана (одна попытка)."""

    from ..prompts import REPAIR_INSTRUCTION

    return REPAIR_INSTRUCTION.format(error=error)
