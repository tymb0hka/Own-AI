"""Ядро агента: полный цикл выполнения поручения.

1. получение поручения → 2. определение намерения → 3. выбор инструментов
→ 4. план → 5. проверка аргументов и разрешений → 6. показ плана
→ 7. выполнение → 8. результат → 9. проверка → 10. корректировка
→ 11. итоговый отчёт.

Границы жёстко заданы: не более ``max_steps`` действий, не более
``max_step_retries`` повторов шага, ``max_replans`` попыток исправления
плана, общий таймаут задачи. Необратимые действия не повторяются и не
перепланируются автоматически. Отсутствие результата никогда не
выдаётся за успех.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ..confirmations import ConfirmationRequest
from ..models.base import ModelError, ModelUnavailable
from ..permissions import PermissionLevel
from ..planning.plan import Plan, PlanStep
from ..planning.planner import Planner
from ..planning.references import ReferenceError_, resolve_arguments
from ..tools.base import Tool, ToolContext
from ..tools.executor import CANCELLED, PERMISSION_DENIED, TIMEOUT, ToolExecution, ToolExecutor
from ..tools.registry import ToolRegistry
from ..tools.validation import ArgumentError, validate_arguments
from .task import Task, TaskCancelled, TaskManager, TaskState

MAX_VERIFY_MESSAGE = 400


@dataclass(frozen=True)
class StepReport:
    number: int
    tool: str
    label: str
    ok: bool
    message: str
    data: Mapping[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    duration: float = 0.0
    attempts: int = 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "step": self.number,
            "tool": self.tool,
            "label": self.label,
            "ok": self.ok,
            "message": self.message[:MAX_VERIFY_MESSAGE],
            "error": self.error_code,
        }


@dataclass(frozen=True)
class TaskReport:
    task_id: str
    state: TaskState
    goal: str = ""
    title: str = ""
    steps: tuple[StepReport, ...] = ()
    summary: str = ""
    question: str = ""
    reply: str = ""
    plan: Plan | None = None
    details: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.state is TaskState.COMPLETED

    @property
    def is_dialog(self) -> bool:
        return bool(self.reply) and not self.steps


class _StepBlocked(Exception):
    """Шаг остановлен политикой безопасности или отказом пользователя."""

    def __init__(self, report: StepReport, reason: str) -> None:
        super().__init__(reason)
        self.report = report
        self.reason = reason


class _PlanRun:
    def __init__(self) -> None:
        self.reports: list[StepReport] = []
        self.results: dict[int, dict[str, Any]] = {}
        self.failure: StepReport | None = None
        self.blocked_reason: str | None = None


class AgentCore:
    def __init__(
        self,
        *,
        config,
        registry: ToolRegistry,
        executor: ToolExecutor,
        permissions,
        planner: Planner,
        memory,
        confirmations,
        tasks: TaskManager | None = None,
        logger=None,
        tool_context: ToolContext | None = None,
        on_plan: Callable[[Plan], None] | None = None,
        on_step: Callable[[StepReport], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.registry = registry
        self.executor = executor
        self.permissions = permissions
        self.planner = planner
        self.memory = memory
        self.confirmations = confirmations
        self.logger = logger
        self.context = tool_context
        self.on_plan = on_plan
        self.on_step = on_step
        self._clock = clock
        self.tasks = tasks or TaskManager(
            max_steps=config.agent.max_steps,
            task_timeout=config.agent.task_timeout,
            logger=logger,
        )

    # ==================================================================
    # Публичный вход
    # ==================================================================
    def handle(self, text: str) -> TaskReport:
        task = self.tasks.start(text)
        try:
            return self._handle(task, text)
        except TaskCancelled as exc:
            self.tasks.finish(task, TaskState.CANCELLED)
            message = f"Задача отменена: {exc}" if str(exc) else "Задача отменена."
            self.memory.add_turn(text, message)
            return TaskReport(task_id=task.id, state=TaskState.CANCELLED, summary=message)
        except KeyboardInterrupt:
            task.cancel("прерывание с клавиатуры")
            self.tasks.finish(task, TaskState.CANCELLED)
            message = "Выполнение прервано пользователем."
            self.memory.add_turn(text, message)
            return TaskReport(task_id=task.id, state=TaskState.CANCELLED, summary=message)
        except Exception as exc:  # noqa: BLE001 - агент не должен падать на одном поручении
            self.tasks.finish(task, TaskState.FAILED)
            if self.logger is not None:
                self.logger.event("task.error", task_id=task.id, error=repr(exc))
            message = f"Внутренняя ошибка при выполнении задачи: {exc}"
            self.memory.add_turn(text, message)
            return TaskReport(task_id=task.id, state=TaskState.FAILED, summary=message)
        finally:
            self.permissions.revoke_all()

    # ==================================================================
    def _handle(self, task: Task, text: str) -> TaskReport:
        task.state = TaskState.PLANNING
        history = self.memory.dialog_messages(limit=6)

        try:
            outcome = self.planner.plan(text, history=history)
        except TaskCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - планировщик не должен валить ядро
            self.tasks.finish(task, TaskState.FAILED)
            message = f"Ошибка планирования: {exc}"
            self.memory.add_turn(text, message)
            return TaskReport(task_id=task.id, state=TaskState.FAILED, summary=message)

        # --- 1. Модель недоступна -------------------------------------
        if outcome.kind == "unavailable":
            self.tasks.finish(task, TaskState.UNAVAILABLE)
            self.memory.add_turn(text, outcome.message)
            return TaskReport(task_id=task.id, state=TaskState.UNAVAILABLE, summary=outcome.message)

        # --- 2. Ошибка формата плана ----------------------------------
        if outcome.kind == "error":
            self.tasks.finish(task, TaskState.FAILED)
            message = outcome.message
            if outcome.details:
                message += "\nПричина: " + "; ".join(outcome.details[:3])
            self.memory.add_turn(text, message)
            return TaskReport(task_id=task.id, state=TaskState.FAILED, summary=message)

        # --- 3. Нужен уточняющий вопрос -------------------------------
        if outcome.kind == "clarify":
            self.tasks.finish(task, TaskState.AWAITING_INPUT)
            question = outcome.message or "Уточните, пожалуйста, задачу."
            self.memory.add_turn(text, question)
            return TaskReport(
                task_id=task.id,
                state=TaskState.AWAITING_INPUT,
                question=question,
                summary=question,
                plan=outcome.plan,
            )

        # --- 4. Обычный диалог ----------------------------------------
        if outcome.kind == "chat":
            return self._dialog(task, text, history)

        plan = outcome.plan
        assert plan is not None
        task.steps_total = len(plan.steps)
        task.state = TaskState.RUNNING
        self.memory.add_user(text)

        if self.on_plan is not None and self.config.ui.show_plan:
            self.on_plan(plan)

        run_reports: list[StepReport] = []
        failure: StepReport | None = None
        blocked: str | None = None
        replans_left = self.config.agent.max_replans
        current_plan = plan
        final_run_ok = False

        # ---- 5..10: выполнение с ограниченной корректировкой ----------
        while True:
            task.check()
            run = self._run_plan(task, current_plan)
            run_reports.extend(run.reports)
            failure = run.failure
            blocked = run.blocked_reason
            if failure is None and blocked is None:
                final_run_ok = True
                break
            if failure is None or blocked is not None:
                break
            failed_tool = self.registry.get(failure.tool)
            # Необратимые действия не повторяем и не перепланируем автоматически.
            if failed_tool is not None and failed_tool.irreversible:
                blocked = f"действие «{failure.label}» необратимо и не будет повторено автоматически"
                break
            if replans_left <= 0 or failure.error_code in {PERMISSION_DENIED}:
                break
            replans_left -= 1
            feedback = self._build_feedback(text, run_reports, failure)
            correction = self.planner.plan(text, history=history, allow_fast=False, feedback=feedback)
            if correction.kind != "plan" or correction.plan is None or correction.plan.is_empty:
                break
            current_plan = correction.plan
            task.steps_total += len(current_plan.steps)
            if task.remaining_steps <= 0:
                blocked = "исчерпан лимит действий"
                break
            if self.on_plan is not None and self.config.ui.show_plan:
                self.on_plan(current_plan)

        # ---- 11. Итоговый отчёт --------------------------------------
        if blocked is not None:
            state = TaskState.CANCELLED if "пользовател" in blocked else TaskState.FAILED
        elif final_run_ok:
            # Исправленный план выполнен полностью: задача завершена,
            # но неудачные попытки остаются в отчёте.
            state = TaskState.COMPLETED
        else:
            state = TaskState.FAILED

        summary = self._build_summary(
            task=task,
            goal=plan.goal,
            reports=run_reports,
            state=state,
            blocked=blocked,
        )
        self.tasks.finish(task, state)
        self.memory.add_assistant(summary)
        if self.logger is not None:
            self.logger.event(
                "task.summary",
                task_id=task.id,
                state=state.value,
                steps=len(run_reports),
                success=sum(1 for report in run_reports if report.ok),
            )
        return TaskReport(
            task_id=task.id,
            state=state,
            goal=plan.goal,
            steps=tuple(run_reports),
            summary=summary,
            plan=plan,
            details=(blocked,) if blocked else (),
        )

    # ==================================================================
    # Выполнение плана
    # ==================================================================
    def _run_plan(self, task: Task, plan: Plan) -> _PlanRun:
        run = _PlanRun()
        queue = deque(plan.steps)

        while queue:
            task.check()
            step = queue.popleft()
            if task.remaining_steps <= 0:
                run.blocked_reason = f"исчерпан лимит действий ({task.max_steps})"
                break
            task.consume_step()
            try:
                report = self._run_step(task, step, run.results)
            except (_StepBlocked) as blocked:
                run.reports.append(blocked.report)
                run.blocked_reason = blocked.reason
                run.failure = blocked.report
                self._emit_step(blocked.report)
                break
            run.reports.append(report)
            self._emit_step(report)
            if report.ok:
                run.results[report.number] = {**dict(report.data), "message": report.message}
                continue
            run.failure = report
            break
        return run

    # ------------------------------------------------------------------
    def _run_step(self, task: Task, step: PlanStep, results: Mapping[int, dict[str, Any]]) -> StepReport:
        tool = self.registry.get(step.tool)
        if tool is None:
            return self._failure(
                step,
                label=f"шаг {step.number}",
                message=f"инструмент «{step.tool}» не зарегистрирован — шаг не выполнен",
                code="unknown_tool",
            )

        if self.context is None:
            return self._failure(step, label=tool.label(step.arguments), message="окружение инструментов не задано", code="failed")

        # --- подстановка ссылок на предыдущие результаты ---------------
        try:
            arguments = resolve_arguments(dict(step.arguments), results)
        except ReferenceError_ as exc:
            return self._failure(
                step,
                label=tool.label(step.arguments),
                message=f"не удалось подставить результат предыдущего шага: {exc}",
                code="reference_error",
            )
        if not isinstance(arguments, Mapping):
            return self._failure(step, label=tool.label({}), message="аргументы шага повреждены", code="invalid_arguments")

        arguments = self._enrich_arguments(step.tool, dict(arguments), results)
        label = tool.label(arguments)

        # --- проверка аргументов до выполнения ------------------------
        # Нормализуем аргументы (значения по умолчанию, типы) до расчёта
        # подписи подтверждения, чтобы она совпала с подписью исполнителя.
        try:
            arguments = validate_arguments(tool.parameters, arguments)
        except ArgumentError as exc:
            return self._failure(
                step,
                label=label,
                message=f"недопустимые аргументы: {exc}",
                code="invalid_arguments",
            )

        decision = self.permissions.evaluate(
            step.tool, arguments, requested=tool.requested_permission(arguments)
        )

        if decision.level is PermissionLevel.DENY:
            if self.logger is not None:
                self.logger.security("permission_denied", tool=step.tool, reason=decision.reason)
            raise _StepBlocked(
                self._failure(
                    step,
                    label=label,
                    message=f"действие запрещено политикой: {decision.reason or 'безопасность'}",
                    code=PERMISSION_DENIED,
                ),
                f"действие «{label}» запрещено политикой безопасности",
            )

        if decision.level is PermissionLevel.CONFIRM:
            approved = self._ask_confirmation(decision, tool, arguments, label)
            if not approved:
                raise _StepBlocked(
                    self._failure(
                        step,
                        label=label,
                        message="выполнение отклонено пользователем",
                        code=PERMISSION_DENIED,
                    ),
                    "пользователь отклонил подтверждение",
                )
            self.permissions.grant(decision.signature, ttl=self.config.agent.confirmation_ttl)

        # --- выполнение с ограниченным числом повторов -----------------
        attempts = 0
        execution: ToolExecution | None = None
        while True:
            task.check()
            execution = self.executor.execute(
                step.tool,
                arguments,
                self.context,
                cancel_check=lambda: task.cancelled,
            )
            if execution.ok:
                break
            if execution.error_code == CANCELLED:
                task.cancel("действие отменено")
                raise TaskCancelled(task.cancel_reason)
            if (
                not execution.retryable
                or tool.irreversible
                or attempts >= self.config.agent.max_step_retries
            ):
                break
            attempts += 1
            if decision.level is PermissionLevel.CONFIRM:
                # подтверждение одноразовое: после повтора спрашиваем снова
                if not self._ask_confirmation(decision, tool, arguments, label):
                    raise _StepBlocked(
                        self._failure(
                            step, label=label, message="повтор отклонён пользователем", code=PERMISSION_DENIED
                        ),
                        "пользователь отклонил подтверждение",
                    )
                self.permissions.grant(decision.signature, ttl=self.config.agent.confirmation_ttl)

        assert execution is not None
        if not execution.ok:
            return self._failure(
                step,
                label=label,
                message=execution.message,
                code=execution.error_code or "failed",
                data=dict(execution.data),
                duration=execution.duration,
                attempts=attempts + 1,
            )
        verification_error = self._verify(step.tool, execution)
        if verification_error is not None:
            return self._failure(
                step,
                label=label,
                message=verification_error,
                code="verification_failed",
                data=dict(execution.data),
                duration=execution.duration,
                attempts=attempts + 1,
            )

        return StepReport(
            number=step.number,
            tool=step.tool,
            label=label,
            ok=True,
            message=execution.message,
            data=dict(execution.data),
            error_code=None,
            duration=execution.duration,
            attempts=attempts + 1,
        )

    # ------------------------------------------------------------------
    def _ask_confirmation(self, decision, tool: Tool, arguments: Mapping[str, Any], label: str) -> bool:
        request = ConfirmationRequest(
            tool=tool.name,
            title=label,
            signature=decision.signature,
            arguments=dict(arguments),
            reason=decision.reason,
            risk=decision.risk,
            explicit_ack=decision.explicit_ack,
            irreversible=tool.irreversible,
        )
        if self.logger is not None:
            self.logger.permission(tool.name, "confirm", None, decision.signature)
        try:
            return bool(self.confirmations.request(request))
        except KeyboardInterrupt:
            return False

    # ------------------------------------------------------------------
    def _verify(self, tool_name: str, execution: ToolExecution) -> str | None:
        """Проверка результата после выполнения (файлы проверяются на диске)."""

        if not execution.ok:
            return execution.message

        if tool_name == "create_report":
            raw_path = execution.data.get("absolute_path")
            if not raw_path:
                return "инструмент не сообщил путь к отчёту — результат не подтверждён"
            path = Path(str(raw_path))
            try:
                if not path.is_file():
                    return f"файл отчёта не найден: {raw_path}"
                if path.stat().st_size <= 0:
                    return "файл отчёта пуст"
            except OSError as exc:
                return f"не удалось проверить файл отчёта: {exc}"

        if tool_name == "create_folder":
            raw_path = execution.data.get("absolute_path")
            if not raw_path or not Path(str(raw_path)).is_dir():
                return "папка не найдена после создания"
        return None

    # ------------------------------------------------------------------
    def _enrich_arguments(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        results: Mapping[int, Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Дополняет отчёт результатами предыдущих шагов, если текста нет."""

        if tool_name != "create_report":
            return arguments
        content = arguments.get("content")
        if isinstance(content, str) and content.strip():
            return arguments
        if not results:
            return arguments
        lines = ["Отчёт JARVIS", f"Сформирован: {self._now_text()}", ""]
        for number in sorted(results):
            payload = results[number]
            title = str(payload.get("message", "")).strip()
            lines.append(f"[{number}] {title}")
            for key, value in payload.items():
                if key in {"message", "absolute_path"}:
                    continue
                lines.append(f"    {key}: {_render(value)}")
        text = "\n".join(lines)[: self.config.agent.max_report_chars]
        updated = dict(arguments)
        updated["content"] = text
        return updated

    def _now_text(self) -> str:
        try:
            return self.context.bridge.now().strftime("%d.%m.%Y %H:%M") if self.context else ""
        except Exception:  # noqa: BLE001
            return ""

    # ------------------------------------------------------------------
    def _dialog(self, task: Task, text: str, history: Sequence[Any]) -> TaskReport:
        try:
            reply = self.planner.chat_reply(text, history=history)
        except ModelUnavailable as exc:
            self.tasks.finish(task, TaskState.UNAVAILABLE)
            message = (
                "Локальная нейросеть недоступна, поэтому на свободный вопрос ответить не могу. "
                "Простые команды работают."
            )
            if self.logger is not None:
                self.logger.event("model.unavailable", reason=str(exc))
            self.memory.add_turn(text, message)
            return TaskReport(task_id=task.id, state=TaskState.UNAVAILABLE, summary=message)
        except ModelError as exc:
            self.tasks.finish(task, TaskState.FAILED)
            message = f"Ошибка нейросети: {exc}"
            self.memory.add_turn(text, message)
            return TaskReport(task_id=task.id, state=TaskState.FAILED, summary=message)

        self.tasks.finish(task, TaskState.COMPLETED)
        self.memory.add_turn(text, reply)
        return TaskReport(task_id=task.id, state=TaskState.COMPLETED, summary=reply, reply=reply)

    # ==================================================================
    def _build_summary(
        self,
        *,
        task: Task,
        goal: str,
        reports: Sequence[StepReport],
        state: TaskState,
        blocked: str | None,
    ) -> str:
        if self.config.agent.summary_mode == "llm" and reports:
            try:
                llm_text = self.planner.summarize(
                    task.text, [report.as_dict() for report in reports]
                )
                if llm_text:
                    return llm_text
            except Exception:  # noqa: BLE001 - отчёт не должен ломать задачу
                pass

        if not reports:
            if blocked:
                return f"Задача не выполнена: {blocked}."
            return "Не удалось выполнить задачу."

        lines: list[str] = []
        recovered = any(not report.ok for report in reports)
        if state is TaskState.COMPLETED and recovered:
            lines.append(
                f"Выполнено с исправлениями: {goal}. Действий: {len(reports)}."
            )
        elif state is TaskState.COMPLETED:
            lines.append(f"Готово: {goal}. Выполнено действий: {len(reports)}.")
        elif state is TaskState.CANCELLED:
            lines.append(f"Задача остановлена: {blocked or 'отменено'}.")
        else:
            reason = f" Причина: {blocked}." if blocked else ""
            lines.append(f"Задача выполнена не полностью: {goal}.{reason}")

        for index, report in enumerate(reports, start=1):
            mark = "✓" if report.ok else "✗"
            lines.append(f"  {mark} [{index}] {report.label}: {report.message}")

        failures = [report for report in reports if not report.ok]
        if failures and state is not TaskState.COMPLETED:
            lines.append("Невыполненные действия не считаются успешными.")
        elif failures:
            lines.append(
                "Замечание: первый вариант плана не удался, задача исправлена перепланированием."
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------
    def _build_feedback(
        self, text: str, reports: Sequence[StepReport], failure: StepReport
    ) -> str:
        done = [f"шаг {r.number} {r.tool}: {r.message}" for r in reports if r.ok]
        done_text = "; ".join(done) if done else "нет успешных шагов"
        return (
            f"Уже выполнено: {done_text}. "
            f"Шаг {failure.number} ({failure.tool}) не выполнен: {failure.message}. "
            "Составь исправленный план только для оставшейся части задачи, "
            "не повторяй уже выполненные шаги. Нумерация шагов в новом плане "
            "начинается с 1; результаты прошлых шагов уже учтены."
        )

    # ------------------------------------------------------------------
    def _failure(
        self,
        step: PlanStep,
        *,
        label: str,
        message: str,
        code: str,
        data: Mapping[str, Any] | None = None,
        duration: float = 0.0,
        attempts: int = 1,
    ) -> StepReport:
        return StepReport(
            number=step.number,
            tool=step.tool,
            label=label,
            ok=False,
            message=message,
            data=dict(data or {}),
            error_code=code,
            duration=duration,
            attempts=attempts,
        )

    def _emit_step(self, report: StepReport) -> None:
        if self.on_step is not None:
            try:
                self.on_step(report)
            except Exception:  # noqa: BLE001 - интерфейс не должен ломать задачу
                pass


def _render(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(_render(item) for item in value)
    if isinstance(value, Mapping):
        return "; ".join(f"{key}={_render(item)}" for key, item in value.items())
    if value is None:
        return "—"
    return str(value)
