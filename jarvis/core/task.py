"""Состояние задач, лимиты и отмена.

Задача всегда имеет жёсткий лимит действий и общий таймаут, поэтому
бесконечный цикл выполнения невозможен. Отмена кооперативная: агент
проверяет флаг между шагами и внутри инструмента через ``cancel_check``.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable


class TaskState(str, Enum):
    NEW = "new"
    PLANNING = "planning"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    AWAITING_INPUT = "awaiting_input"
    UNAVAILABLE = "unavailable"

    @property
    def finished(self) -> bool:
        return self in {
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.CANCELLED,
            TaskState.AWAITING_INPUT,
            TaskState.UNAVAILABLE,
        }


class TaskCancelled(Exception):
    """Задача отменена пользователем или превысила лимит времени."""


@dataclass
class Task:
    id: str
    text: str
    max_steps: int
    timeout: float
    started_at: float
    deadline: float
    state: TaskState = TaskState.NEW
    steps_total: int = 0
    steps_done: int = 0
    cancel_reason: str = ""
    clock: Callable[[], float] = field(default=time.monotonic, repr=False)
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)

    # ------------------------------------------------------------------
    def cancel(self, reason: str = "отменено пользователем") -> None:
        if not self.cancel_reason:
            self.cancel_reason = reason
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    @property
    def expired(self) -> bool:
        return self.clock() > self.deadline

    def check(self) -> None:
        if self.cancelled:
            raise TaskCancelled(self.cancel_reason or "задача отменена")
        if self.expired:
            self.cancel("превышено время выполнения задачи")
            raise TaskCancelled(self.cancel_reason)

    @property
    def remaining_steps(self) -> int:
        return max(0, self.max_steps - self.steps_done)

    def consume_step(self) -> None:
        self.steps_done += 1

    def __repr__(self) -> str:  # pragma: no cover
        return f"Task(id={self.id!r}, state={self.state.value}, steps={self.steps_done}/{self.max_steps})"


class TaskManager:
    def __init__(
        self,
        *,
        max_steps: int = 8,
        task_timeout: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
        logger=None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        self.max_steps = int(max_steps)
        self.task_timeout = float(task_timeout)
        self._clock = clock
        self.logger = logger
        self._id_factory = id_factory or (lambda: uuid.uuid4().hex[:8])
        self._current: Task | None = None
        self._history: list[Task] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    def start(self, text: str) -> Task:
        with self._lock:
            if self._current is not None and not self._current.state.finished:
                raise RuntimeError("предыдущая задача ещё выполняется")
            now = self._clock()
            task = Task(
                id=self._id_factory(),
                text=str(text),
                max_steps=self.max_steps,
                timeout=self.task_timeout,
                started_at=now,
                deadline=now + self.task_timeout,
                clock=self._clock,
            )
            self._current = task
            self._history.append(task)
        if self.logger is not None:
            self.logger.task_started(task.id, task.text)
        return task

    def finish(self, task: Task, state: TaskState) -> Task:
        task.state = state
        if self.logger is not None:
            self.logger.task_finished(task.id, state.value, task.steps_done)
        return task

    # ------------------------------------------------------------------
    @property
    def current(self) -> Task | None:
        return self._current

    @property
    def busy(self) -> bool:
        current = self._current
        return current is not None and not current.state.finished

    def cancel_current(self, reason: str = "отменено пользователем") -> bool:
        task = self._current
        if task is None or task.state.finished:
            return False
        task.cancel(reason)
        return True

    def history(self, limit: int | None = None) -> list[Task]:
        with self._lock:
            items = list(self._history)
        return items[-limit:] if limit else items

    def last_completed(self) -> Task | None:
        for task in reversed(self.history()):
            if task.state.finished:
                return task
        return None
