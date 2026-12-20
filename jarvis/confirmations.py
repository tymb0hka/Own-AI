"""Канал подтверждений владельца.

Подтверждение может прийти только от человека через интерфейс. Ни модель,
ни файл, ни инструмент не реализуют этот интерфейс — поэтому ответ
нейросети или содержимое документа физически не может считаться
подтверждением.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class ConfirmationRequest:
    tool: str
    title: str
    signature: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    reason: str = ""
    risk: str = ""
    explicit_ack: bool = False
    irreversible: bool = False

    def describe(self) -> str:
        parts = [self.title]
        if self.arguments:
            rendered = ", ".join(f"{key}={value!r}" for key, value in self.arguments.items())
            parts.append(f"параметры: {rendered}")
        return "; ".join(parts)


class ConfirmationChannel(ABC):
    @abstractmethod
    def request(self, request: ConfirmationRequest) -> bool:
        """Возвращает True только при явном согласии владельца."""


class DenyAllConfirmation(ConfirmationChannel):
    """Безопасное значение по умолчанию: всё требует подтверждения → отказ."""

    def __init__(self, reason: str = "интерактивное подтверждение недоступно") -> None:
        self.reason = reason
        self.requests: list[ConfirmationRequest] = []

    def request(self, request: ConfirmationRequest) -> bool:
        self.requests.append(request)
        return False


class ScriptedConfirmation(ConfirmationChannel):
    """Для тестов: заранее заданная последовательность ответов."""

    def __init__(self, answers: list[bool] | Callable[[ConfirmationRequest], bool]) -> None:
        self._answers = answers
        self.requests: list[ConfirmationRequest] = []
        self._lock = threading.Lock()

    def request(self, request: ConfirmationRequest) -> bool:
        with self._lock:
            self.requests.append(request)
            if callable(self._answers):
                return bool(self._answers(request))
            if not self._answers:
                return False
            return bool(self._answers.pop(0))


class ConsoleConfirmation(ConfirmationChannel):
    """Диалог в консоли. Требует явного «да» для опасных действий."""

    def __init__(self, *, write: Callable[[str], None], ask: Callable[[str], str]) -> None:
        self._write = write
        self._ask = ask
        self.requests: list[ConfirmationRequest] = []

    def request(self, request: ConfirmationRequest) -> bool:
        self.requests.append(request)
        self._write("")
        self._write("Требуется подтверждение.")
        self._write(f"  Действие: {request.title}")
        if request.arguments:
            rendered = ", ".join(f"{key}={value!r}" for key, value in request.arguments.items())
            self._write(f"  Параметры: {rendered}")
        if request.reason:
            self._write(f"  Причина: {request.reason}")
        if request.risk:
            self._write(f"  Внимание: {request.risk}")
        if request.explicit_ack:
            self._write("  Это действие изменит состояние компьютера. Подтвердите словом «да».")
        try:
            answer = self._ask("Подтвердить? (да/нет): ")
        except (EOFError, KeyboardInterrupt):
            return False
        normalized = (answer or "").strip().lower().replace("ё", "е")
        return normalized in {"да", "д", "yes", "y"}
