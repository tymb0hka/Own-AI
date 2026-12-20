"""Система разрешений.

Политики хранятся в ``permissions.json`` (вне кода) и загружаются один раз.
Во время работы набор политик изменить нельзя: класса-мутатора нет, а
``PermissionManager`` не передаётся инструментам. Нейросеть не имеет
доступа к этому объекту, поэтому не может ни выдать, ни повысить себе
разрешение.

Подтверждение владельца привязано к подписи действия — SHA-256 от имени
инструмента и канонического JSON аргументов. Изменение любого аргумента
даёт другую подпись, поэтому старое подтверждение не подходит.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Mapping


class PermissionLevel(str, Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"

    @property
    def severity(self) -> int:
        return {"allow": 0, "confirm": 1, "deny": 2}[self.value]

    @classmethod
    def parse(cls, value: Any) -> "PermissionLevel":
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise ValueError("уровень разрешения должен быть строкой")
        normalized = value.strip().lower()
        aliases = {
            "allow": cls.ALLOW,
            "allowed": cls.ALLOW,
            "разрешено": cls.ALLOW,
            "confirm": cls.CONFIRM,
            "ask": cls.CONFIRM,
            "подтверждение": cls.CONFIRM,
            "deny": cls.DENY,
            "denied": cls.DENY,
            "forbidden": cls.DENY,
            "запрещено": cls.DENY,
        }
        if normalized not in aliases:
            raise ValueError(f"неизвестный уровень разрешения: {value!r}")
        return aliases[normalized]


def stricter(a: PermissionLevel, b: PermissionLevel | None) -> PermissionLevel:
    """Возвращает более строгий из двух уровней."""

    if b is None:
        return a
    return a if a.severity >= b.severity else b


@dataclass(frozen=True)
class Policy:
    level: PermissionLevel
    reason: str = ""
    risk: str = ""
    explicit_ack: bool = False


@dataclass(frozen=True)
class Decision:
    tool: str
    level: PermissionLevel
    reason: str
    risk: str
    explicit_ack: bool
    signature: str

    @property
    def allowed(self) -> bool:
        return self.level is PermissionLevel.ALLOW

    @property
    def needs_confirmation(self) -> bool:
        return self.level is PermissionLevel.CONFIRM

    @property
    def denied(self) -> bool:
        return self.level is PermissionLevel.DENY


class PermissionError_(Exception):
    """Действие запрещено политикой или отсутствует подтверждение."""


class PermissionsConfigError(Exception):
    """Некорректный файл permissions.json."""


class PermissionManager:
    """Неизменяемый внутри сессии реестр политик + хранилище подтверждений."""

    def __init__(
        self,
        policies: Mapping[str, Policy],
        *,
        default_level: PermissionLevel = PermissionLevel.DENY,
        confirmation_ttl: float = 120.0,
        clock=time.monotonic,
        logger=None,
    ) -> None:
        if not isinstance(default_level, PermissionLevel):
            default_level = PermissionLevel.parse(default_level)
        self._policies: dict[str, Policy] = dict(policies)
        for name, policy in self._policies.items():
            if not isinstance(name, str) or not name:
                raise PermissionsConfigError("имя инструмента в политике должно быть строкой")
            if not isinstance(policy, Policy):
                raise PermissionsConfigError(f"политика для {name} должна быть объектом Policy")
        self._default = default_level
        self._ttl = float(confirmation_ttl)
        self._clock = clock
        self._logger = logger
        self._grants: dict[str, float] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Загрузка
    # ------------------------------------------------------------------
    @classmethod
    def from_file(
        cls,
        path: Path | str,
        *,
        default_level: PermissionLevel = PermissionLevel.DENY,
        confirmation_ttl: float = 120.0,
        clock=time.monotonic,
        logger=None,
    ) -> "PermissionManager":
        path = Path(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise PermissionsConfigError(f"Файл разрешений не найден: {path}") from exc
        except (OSError, json.JSONDecodeError) as exc:
            raise PermissionsConfigError(f"Не удалось прочитать {path.name}: {exc}") from exc
        return cls.from_dict(
            raw,
            default_level=default_level,
            confirmation_ttl=confirmation_ttl,
            clock=clock,
            logger=logger,
        )

    @classmethod
    def from_dict(
        cls,
        raw: Mapping[str, Any],
        *,
        default_level: PermissionLevel = PermissionLevel.DENY,
        confirmation_ttl: float = 120.0,
        clock=time.monotonic,
        logger=None,
    ) -> "PermissionManager":
        if not isinstance(raw, Mapping):
            raise PermissionsConfigError("permissions.json: корневой элемент должен быть объектом")
        default = raw.get("default_level", default_level)
        try:
            default_level = PermissionLevel.parse(default)
        except ValueError as exc:
            raise PermissionsConfigError(str(exc)) from exc

        raw_policies = raw.get("policies", {})
        if not isinstance(raw_policies, Mapping):
            raise PermissionsConfigError("permissions.json: 'policies' должен быть объектом")

        policies: dict[str, Policy] = {}
        for name, value in raw_policies.items():
            if not isinstance(name, str) or not name.strip():
                raise PermissionsConfigError("permissions.json: имя политики должно быть строкой")
            if isinstance(value, str):
                entry: dict[str, Any] = {"level": value}
            elif isinstance(value, Mapping):
                entry = dict(value)
            else:
                raise PermissionsConfigError(f"permissions.json: политика {name} должна быть объектом")
            level_raw = entry.get("level", default_level)
            try:
                level = PermissionLevel.parse(level_raw)
            except ValueError as exc:
                raise PermissionsConfigError(f"{name}: {exc}") from exc
            policies[name.strip()] = Policy(
                level=level,
                reason=str(entry.get("reason", "") or ""),
                risk=str(entry.get("risk", "") or ""),
                explicit_ack=bool(entry.get("explicit_ack", False)),
            )
        return cls(
            policies,
            default_level=default_level,
            confirmation_ttl=confirmation_ttl,
            clock=clock,
            logger=logger,
        )

    # ------------------------------------------------------------------
    # Проверка
    # ------------------------------------------------------------------
    @staticmethod
    def signature(tool: str, arguments: Mapping[str, Any] | None) -> str:
        canonical = json.dumps(arguments or {}, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        payload = f"{tool}\x00{canonical}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    def policy_for(self, tool: str) -> Policy:
        return self._policies.get(tool, Policy(level=self._default, reason="политика по умолчанию"))

    def evaluate(
        self,
        tool: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        requested: PermissionLevel | None = None,
    ) -> Decision:
        """Оценивает действие.

        ``requested`` — уровень, вычисленный самим инструментом (например,
        запись поверх существующего файла). Он никогда не ослабляет политику
        из файла: применяется более строгий из двух уровней.
        """

        policy = self.policy_for(tool)
        level = stricter(policy.level, requested)
        reason = policy.reason
        if requested is not None and requested.severity > policy.level.severity:
            reason = "требование инструмента для этих аргументов" + (f": {reason}" if reason else "")
        if policy.level is PermissionLevel.DENY:
            reason = policy.reason or "действие запрещено политикой"
        return Decision(
            tool=tool,
            level=level,
            reason=reason,
            risk=policy.risk,
            explicit_ack=policy.explicit_ack and level is PermissionLevel.CONFIRM,
            signature=self.signature(tool, arguments),
        )

    # ------------------------------------------------------------------
    # Подтверждения (выдаются только доверенным кодом — консолью)
    # ------------------------------------------------------------------
    def grant(self, signature: str, *, ttl: float | None = None) -> None:
        """Регистрирует подтверждение конкретного действия.

        Вызывается исключительно интерфейсом пользователя после его ответа.
        Нейросеть, инструменты и содержимое файлов этого сделать не могут.
        """

        if not isinstance(signature, str) or len(signature) != 64:
            raise PermissionError_("некорректная подпись подтверждения")
        ttl = self._ttl if ttl is None else float(ttl)
        with self._lock:
            self._grants[signature] = self._clock() + ttl
        if self._logger is not None:
            self._logger.event("permission.granted", signature=signature[:16])

    def consume(self, signature: str) -> bool:
        """Проверяет и атомарно расходует подтверждение (одноразовое)."""

        now = self._clock()
        with self._lock:
            expiry = self._grants.pop(signature, None)
            expired = [key for key, exp in self._grants.items() if exp <= now]
            for key in expired:
                self._grants.pop(key, None)
        return expiry is not None and expiry > now

    def revoke_all(self) -> None:
        with self._lock:
            self._grants.clear()

    @property
    def pending_grants(self) -> int:
        with self._lock:
            return len(self._grants)

    # ------------------------------------------------------------------
    def snapshot(self) -> list[dict[str, Any]]:
        rows = []
        for name in sorted(self._policies):
            policy = self._policies[name]
            rows.append(
                {
                    "tool": name,
                    "level": policy.level.value,
                    "reason": policy.reason,
                    "risk": policy.risk,
                    "explicit_ack": policy.explicit_ack,
                }
            )
        rows.append(
            {
                "tool": "*",
                "level": self._default.value,
                "reason": "политика по умолчанию для неизвестных инструментов",
                "risk": "",
                "explicit_ack": False,
            }
        )
        return rows

    def __repr__(self) -> str:  # pragma: no cover - диагностика
        return f"PermissionManager(policies={len(self._policies)}, default={self._default.value})"
