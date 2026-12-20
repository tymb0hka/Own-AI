"""Управление контекстом диалога.

История хранится только в памяти процесса (если ``persist=False``), поэтому
разговоры не попадают на диск. Перед отправкой в модель история урезается
по количеству сообщений и приблизительному объёму токенов, чтобы не
выходить за 4096 токенов контекста.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Iterable, Sequence

from .models.base import ChatMessage

CHARS_PER_TOKEN_APPROX = 3  # для русского текста


def approx_tokens(text: str) -> int:
    return 0 if not text else max(1, len(text) // CHARS_PER_TOKEN_APPROX)


@dataclass(frozen=True)
class MemorySnapshot:
    messages: int
    chars: int
    tokens: int


class MemoryManager:
    def __init__(
        self,
        *,
        max_messages: int = 20,
        max_chars: int = 6000,
        token_budget: int = 1100,
    ) -> None:
        self.max_messages = max(1, int(max_messages))
        self.max_chars = max(100, int(max_chars))
        self.token_budget = max(0, int(token_budget))
        self._messages: list[ChatMessage] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    def add_user(self, text: str) -> None:
        self._append(ChatMessage.user(text))

    def add_assistant(self, text: str) -> None:
        self._append(ChatMessage.assistant(text))

    def add_turn(self, user_text: str, assistant_text: str) -> None:
        self.add_user(user_text)
        self.add_assistant(assistant_text)

    def extend(self, messages: Iterable[ChatMessage]) -> None:
        for message in messages:
            self._append(message)

    def _append(self, message: ChatMessage) -> None:
        if not message.content.strip():
            return
        with self._lock:
            self._messages.append(message)
            self._trim()

    # ------------------------------------------------------------------
    def _trim(self) -> None:
        # 1. ограничение по количеству сообщений
        excess = len(self._messages) - self.max_messages
        if excess > 0:
            del self._messages[:excess]
        # 2. ограничение по объёму — удаляем самые старые сообщения
        while len(self._messages) > 1 and (
            self._chars() > self.max_chars or self._tokens() > self.token_budget > 0
        ):
            self._messages.pop(0)

    def _chars(self) -> int:
        return sum(len(message.content) for message in self._messages)

    def _tokens(self) -> int:
        return sum(approx_tokens(message.content) for message in self._messages)

    # ------------------------------------------------------------------
    def dialog_messages(self, limit: int | None = None) -> tuple[ChatMessage, ...]:
        """История без системных сообщений — для обычного диалога.

        Системный профиль модели не подменяется: для диалога мы вообще не
        отправляем system-сообщение.
        """

        with self._lock:
            messages = tuple(m for m in self._messages if m.role != "system")
        if limit is not None and limit > 0:
            messages = messages[-limit:]
        return messages

    def snapshot(self) -> MemorySnapshot:
        with self._lock:
            return MemorySnapshot(
                messages=len(self._messages),
                chars=self._chars(),
                tokens=self._tokens(),
            )

    def all_messages(self) -> Sequence[ChatMessage]:
        with self._lock:
            return tuple(self._messages)

    def clear(self) -> int:
        with self._lock:
            count = len(self._messages)
            self._messages.clear()
        return count
