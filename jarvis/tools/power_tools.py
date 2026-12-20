"""Инструменты таймера выключения.

Оба действия проходят через ``ShutdownController``: только ``shutdown``
с проверенными аргументами, без ``/f`` и без оболочки. Установка таймера
всегда требует подтверждения владельца (политика + отдельное
предупреждение о риске потери данных).
"""

from __future__ import annotations

from typing import Any

from ..config import MAX_SHUTDOWN_DELAY, MIN_SHUTDOWN_DELAY
from ..power import ShutdownError
from .base import Tool, ToolContext, ToolFailure, ToolResult


def _schedule(args: dict[str, Any], context: ToolContext) -> ToolResult:
    seconds = int(args["seconds"])
    controller = context.shutdown
    try:
        outcome = controller.schedule(seconds)
    except ShutdownError as exc:
        raise ToolFailure(str(exc)) from exc
    return ToolResult.success(
        outcome.message,
        seconds=seconds,
        minutes=seconds // 60,
        scheduled=True,
        command=list(outcome.command),
    )


def _cancel(_args: dict[str, Any], context: ToolContext) -> ToolResult:
    controller = context.shutdown
    try:
        outcome = controller.cancel()
    except ShutdownError as exc:
        raise ToolFailure(str(exc)) from exc
    return ToolResult.success(outcome.message, scheduled=False, command=list(outcome.command))


def power_tools() -> list[Tool]:
    return [
        Tool(
            name="schedule_shutdown",
            description=(
                "Запланировать выключение компьютера через N секунд "
                f"({MIN_SHUTDOWN_DELAY}–{MAX_SHUTDOWN_DELAY}). Требует подтверждения."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "seconds": {
                        "type": "integer",
                        "minimum": MIN_SHUTDOWN_DELAY,
                        "maximum": MAX_SHUTDOWN_DELAY,
                        "description": "Задержка в секундах, минимум 60",
                    }
                },
                "required": ["seconds"],
                "additionalProperties": False,
            },
            returns="seconds, minutes, scheduled",
            handler=_schedule,
            plan_label="Таймер выключения через {seconds} с",
            irreversible=True,
            timeout=25.0,
            category="system",
        ),
        Tool(
            name="cancel_shutdown",
            description="Отменить запланированное выключение компьютера",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            returns="scheduled",
            handler=_cancel,
            plan_label="Отмена таймера выключения",
            timeout=25.0,
            category="system",
        ),
    ]
