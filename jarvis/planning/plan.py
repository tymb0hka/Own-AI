"""Структура плана и его строгий разбор.

Модель возвращает JSON. Здесь он превращается в неизменяемые объекты
``Plan``/``PlanStep``. Всё, что не соответствует формату, отклоняется
с понятной ошибкой — дальше такой план не исполняется.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

MAX_GOAL_LENGTH = 300
MAX_PURPOSE_LENGTH = 200


class PlanFormatError(Exception):
    """Ответ модели не является корректным планом."""


@dataclass(frozen=True)
class PlanStep:
    number: int
    tool: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    purpose: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "arguments": dict(self.arguments), "purpose": self.purpose}


@dataclass(frozen=True)
class Plan:
    goal: str
    steps: tuple[PlanStep, ...] = ()
    clarification: str = ""
    origin: str = "llm"  # "llm" | "fast" | "repair"

    @property
    def is_empty(self) -> bool:
        return not self.steps

    @property
    def needs_clarification(self) -> bool:
        return bool(self.clarification.strip()) and self.is_empty

    def as_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "steps": [step.as_dict() for step in self.steps],
            "clarification": self.clarification,
        }

    # ------------------------------------------------------------------
    @classmethod
    def from_payload(cls, payload: Any, *, max_steps: int = 8, origin: str = "llm") -> "Plan":
        if not isinstance(payload, Mapping):
            raise PlanFormatError("ответ должен быть JSON-объектом с полями goal и steps")

        goal = payload.get("goal", "")
        if not isinstance(goal, str) or not goal.strip():
            raise PlanFormatError("поле goal должно быть непустой строкой")
        goal = goal.strip()[:MAX_GOAL_LENGTH]

        clarification = payload.get("clarification") or payload.get("question") or ""
        if clarification is not None and not isinstance(clarification, str):
            raise PlanFormatError("поле clarification должно быть строкой")
        clarification = (clarification or "").strip()[:MAX_GOAL_LENGTH]

        raw_steps = payload.get("steps", [])
        if raw_steps is None:
            raw_steps = []
        if not isinstance(raw_steps, list):
            raise PlanFormatError("поле steps должно быть массивом")

        if len(raw_steps) > max_steps:
            raise PlanFormatError(
                f"в плане {len(raw_steps)} шагов, допустимо не более {max_steps}"
            )

        steps: list[PlanStep] = []
        for index, item in enumerate(raw_steps, start=1):
            if not isinstance(item, Mapping):
                raise PlanFormatError(f"шаг {index} должен быть объектом")
            tool = item.get("tool") or item.get("name")
            if not isinstance(tool, str) or not tool.strip():
                raise PlanFormatError(f"шаг {index}: поле tool должно быть непустой строкой")
            arguments = item.get("arguments", item.get("args", {}))
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, Mapping):
                raise PlanFormatError(f"шаг {index}: arguments должен быть объектом")
            purpose = item.get("purpose", "")
            if purpose is not None and not isinstance(purpose, str):
                raise PlanFormatError(f"шаг {index}: purpose должен быть строкой")
            steps.append(
                PlanStep(
                    number=index,
                    tool=tool.strip(),
                    arguments=dict(arguments),
                    purpose=(purpose or "").strip()[:MAX_PURPOSE_LENGTH],
                )
            )

        return cls(goal=goal, steps=tuple(steps), clarification=clarification, origin=origin)
