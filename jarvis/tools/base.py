"""Базовые типы инструментов.

Инструмент — декларативное описание (имя, JSON-схема аргументов, функция
выполнения). Новый инструмент добавляется регистрацией нового объекта
``Tool`` и политики в ``permissions.json``; ядро менять не нужно.

Инструмент получает ``ToolContext`` — доверенные зависимости. Доступа к
``PermissionManager`` у инструмента нет, поэтому он не может сам себя
разрешить.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from ..config import AppConfig
from ..permissions import PermissionLevel
from ..platform_bridge import PlatformBridge


class ToolFailure(Exception):
    """Ожидаемая ошибка выполнения инструмента (без трассировки)."""

    def __init__(self, message: str, *, code: str = "failed", data: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = dict(data or {})


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    message: str
    data: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def success(cls, message: str, **data: Any) -> "ToolResult":
        return cls(True, message, data)

    @classmethod
    def failure(cls, message: str, **data: Any) -> "ToolResult":
        return cls(False, message, data)

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "message": self.message, "data": dict(self.data)}


@dataclass(frozen=True)
class ToolContext:
    """Доверенное окружение инструментов."""

    config: AppConfig
    bridge: PlatformBridge
    workspace: Any  # Workspace
    shutdown: Any  # ShutdownController
    started_at: float = 0.0
    registry: Any = None  # ToolRegistry — только для справки list_capabilities

    def now(self):
        return self.bridge.now()


ParameterOverride = Callable[[Mapping[str, Any]], PermissionLevel | None]
ArgumentValidator = Callable[[Mapping[str, Any]], dict[str, Any]]
Handler = Callable[[dict[str, Any], ToolContext], ToolResult]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: Mapping[str, Any]
    returns: str
    handler: Handler
    plan_label: str
    validator: ArgumentValidator | None = None
    permission_override: ParameterOverride | None = None
    irreversible: bool = False
    timeout: float | None = None
    category: str = "general"

    # ------------------------------------------------------------------
    def spec(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": dict(self.parameters),
            "returns": self.returns,
        }

    def shell(self) -> dict[str, Any]:
        """Описание для промпта (без подробностей возврата)."""

        return {"name": self.name, "description": self.description, "parameters": dict(self.parameters)}

    def label(self, arguments: Mapping[str, Any] | None = None) -> str:
        args = arguments or {}
        try:
            return self.plan_label.format_map(_SafeDict(args))
        except (KeyError, IndexError, ValueError):
            return self.plan_label

    def requested_permission(self, arguments: Mapping[str, Any]) -> PermissionLevel | None:
        if self.permission_override is None:
            return None
        try:
            return self.permission_override(arguments)
        except Exception:  # noqa: BLE001 - сбой правила => самое строгое требование
            return PermissionLevel.CONFIRM


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # noqa: D105
        return ""
