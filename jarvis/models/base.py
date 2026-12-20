"""Общий интерфейс нейросетей.

``ModelProvider`` — точка расширения для будущих облачных провайдеров:
достаточно реализовать ``health`` и ``chat``; ядро агента о них ничего
не знает.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence


class ModelError(Exception):
    """Ошибка провайдера нейросети."""


class ModelUnavailable(ModelError):
    """Провайдер недоступен (сервис не запущен, сеть, таймаут)."""


class ModelBadResponse(ModelError):
    """Провайдер вернул неожиданный ответ."""


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}

    @classmethod
    def user(cls, content: str) -> "ChatMessage":
        return cls("user", content)

    @classmethod
    def assistant(cls, content: str) -> "ChatMessage":
        return cls("assistant", content)

    @classmethod
    def system(cls, content: str) -> "ChatMessage":
        return cls("system", content)


@dataclass(frozen=True)
class ModelReply:
    content: str
    model: str = ""
    done_reason: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)
    duration: float = 0.0


@dataclass(frozen=True)
class ProviderStatus:
    available: bool
    model: str
    detail: str = ""
    models: tuple[str, ...] = ()


class ModelProvider(ABC):
    """Интерфейс нейросети."""

    name: str = "abstract"

    @abstractmethod
    def health(self) -> ProviderStatus:
        """Проверяет доступность провайдера и наличие модели."""

    @abstractmethod
    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        format_schema: Mapping[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
    ) -> ModelReply:
        """Запрос к модели. ``format_schema`` — JSON-схема структурированного ответа."""

    def close(self) -> None:  # pragma: no cover - заглушка для ресурсов
        return None

    def __enter__(self) -> "ModelProvider":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
