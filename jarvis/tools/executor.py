"""Выполнение инструментов с проверкой аргументов и разрешений.

Каждая попытка выполнения проходит цепочку:
имя → аргументы → отмена → политика → подтверждение → выполнение с таймаутом
→ результат. Сбой на любом шаге возвращает честный ``ok=False``;
симуляции успеха нет.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from ..permissions import PermissionLevel
from .base import Tool, ToolContext, ToolFailure, ToolResult
from .registry import ToolRegistry
from .validation import ArgumentError, validate_arguments

# Коды ошибок
UNKNOWN_TOOL = "unknown_tool"
INVALID_ARGUMENTS = "invalid_arguments"
PERMISSION_DENIED = "permission_denied"
TIMEOUT = "timeout"
CANCELLED = "cancelled"
FAILED = "failed"


@dataclass(frozen=True)
class ToolExecution:
    tool: str
    arguments: Mapping[str, Any]
    ok: bool
    message: str
    data: Mapping[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    duration: float = 0.0
    permission: str = ""

    @property
    def retryable(self) -> bool:
        return self.error_code in {TIMEOUT, FAILED}

    def as_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "ok": self.ok,
            "message": self.message,
            "data": dict(self.data),
            "error": self.error_code,
        }


class ToolExecutor:
    def __init__(
        self,
        registry: ToolRegistry,
        permissions,
        *,
        default_timeout: float = 30.0,
        logger=None,
        clock=time.monotonic,
    ) -> None:
        self.registry = registry
        self.permissions = permissions
        self.default_timeout = float(default_timeout)
        self.logger = logger
        self._clock = clock

    # ------------------------------------------------------------------
    def precheck(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None,
        *,
        raw: bool = False,
    ) -> tuple[Tool | None, dict[str, Any], str | None, Any]:
        """Проверка без выполнения.

        Возвращает ``(tool, normalized_args, error_message, decision)``.
        ``raw=True`` — аргументы ещё содержат ссылки на шаги, поэтому
        проверяются только имя инструмента и разрешение по «верхнему» уровню.
        """

        tool = self.registry.get(tool_name)
        if tool is None:
            return None, {}, f"неизвестный инструмент: {tool_name}", None

        args: dict[str, Any] = dict(arguments or {})
        if not raw:
            try:
                args = validate_arguments(tool.parameters, args)
            except ArgumentError as exc:
                return tool, {}, f"недопустимые аргументы: {exc}", None

        requested = tool.requested_permission(args) if not raw else None
        decision = self.permissions.evaluate(tool_name, args, requested=requested)
        return tool, args, None, decision

    # ------------------------------------------------------------------
    def execute(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None,
        context: ToolContext,
        *,
        cancel_check: Callable[[], bool] | None = None,
        timeout: float | None = None,
    ) -> ToolExecution:
        started = self._clock()
        tool = self.registry.get(tool_name)
        if tool is None:
            self._log(tool_name, False, 0.0, "неизвестный инструмент", arguments)
            return ToolExecution(
                tool=str(tool_name),
                arguments=dict(arguments or {}),
                ok=False,
                message=f"инструмент «{tool_name}» недоступен",
                error_code=UNKNOWN_TOOL,
                duration=self._clock() - started,
            )

        try:
            args = validate_arguments(tool.parameters, arguments)
        except ArgumentError as exc:
            self._log(tool_name, False, self._clock() - started, str(exc), arguments)
            return ToolExecution(
                tool=tool_name,
                arguments=dict(arguments or {}),
                ok=False,
                message=f"недопустимые аргументы: {exc}",
                error_code=INVALID_ARGUMENTS,
                duration=self._clock() - started,
                permission="invalid",
            )

        if cancel_check is not None and cancel_check():
            return ToolExecution(
                tool=tool_name,
                arguments=args,
                ok=False,
                message="действие отменено пользователем",
                error_code=CANCELLED,
                duration=self._clock() - started,
            )

        decision = self.permissions.evaluate(
            tool_name, args, requested=tool.requested_permission(args)
        )
        if decision.level is PermissionLevel.DENY:
            if self.logger is not None:
                self.logger.permission(tool_name, decision.level.value, False, decision.signature)
                self.logger.security("permission_denied", tool=tool_name, reason=decision.reason)
            return ToolExecution(
                tool=tool_name,
                arguments=args,
                ok=False,
                message=f"действие запрещено: {decision.reason or 'политика безопасности'}",
                error_code=PERMISSION_DENIED,
                duration=self._clock() - started,
                permission=decision.level.value,
            )

        if decision.level is PermissionLevel.CONFIRM:
            if not self.permissions.consume(decision.signature):
                if self.logger is not None:
                    self.logger.permission(tool_name, decision.level.value, False, decision.signature)
                return ToolExecution(
                    tool=tool_name,
                    arguments=args,
                    ok=False,
                    message="нет подтверждения владельца для этого действия с этими параметрами",
                    error_code=PERMISSION_DENIED,
                    duration=self._clock() - started,
                    permission=decision.level.value,
                )
            if self.logger is not None:
                self.logger.permission(tool_name, decision.level.value, True, decision.signature)

        limit = timeout if timeout is not None else (tool.timeout or self.default_timeout)
        try:
            result = self._invoke(tool, args, context, limit)
        except _ToolTimeout:
            self._log(tool_name, False, self._clock() - started, "таймаут", args)
            return ToolExecution(
                tool=tool_name,
                arguments=args,
                ok=False,
                message=f"операция не завершилась за {limit:g} с и была прервана",
                error_code=TIMEOUT,
                duration=self._clock() - started,
                permission=decision.level.value,
            )
        except ToolFailure as exc:
            self._log(tool_name, False, self._clock() - started, str(exc), args)
            return ToolExecution(
                tool=tool_name,
                arguments=args,
                ok=False,
                message=str(exc),
                data=exc.data,
                error_code=exc.code,
                duration=self._clock() - started,
                permission=decision.level.value,
            )
        except Exception as exc:  # noqa: BLE001 - инструмент не должен валить агента
            self._log(tool_name, False, self._clock() - started, repr(exc), args)
            return ToolExecution(
                tool=tool_name,
                arguments=args,
                ok=False,
                message=f"внутренняя ошибка инструмента: {exc}",
                error_code=FAILED,
                duration=self._clock() - started,
                permission=decision.level.value,
            )

        duration = self._clock() - started
        self._log(tool_name, result.ok, duration, None if result.ok else result.message, args)
        return ToolExecution(
            tool=tool_name,
            arguments=args,
            ok=result.ok,
            message=result.message,
            data=result.data,
            error_code=None if result.ok else FAILED,
            duration=duration,
            permission=decision.level.value,
        )

    # ------------------------------------------------------------------
    def _invoke(self, tool: Tool, args: dict[str, Any], context: ToolContext, timeout: float) -> ToolResult:
        if timeout is None or timeout <= 0:
            return tool.handler(args, context)

        box: "queue.Queue[tuple[bool, Any]]" = queue.Queue(maxsize=1)

        def runner() -> None:
            try:
                box.put((True, tool.handler(args, context)))
            except BaseException as exc:  # noqa: BLE001 - передаём в вызывающий поток
                box.put((False, exc))

        thread = threading.Thread(target=runner, name=f"tool-{tool.name}", daemon=True)
        thread.start()
        try:
            ok, payload = box.get(timeout=timeout)
        except queue.Empty as exc:
            raise _ToolTimeout() from exc
        if ok:
            if not isinstance(payload, ToolResult):
                raise ToolFailure("инструмент вернул неожиданный результат")
            return payload
        raise payload

    def _log(self, tool: str, ok: bool, duration: float, error: str | None, args: Any) -> None:
        if self.logger is not None:
            self.logger.tool_result(tool, ok, duration, error=error, args=args)


class _ToolTimeout(Exception):
    """Внутреннее исключение таймаута инструмента."""
