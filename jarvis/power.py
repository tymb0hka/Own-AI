"""Управление таймером выключения компьютера.

Только две проверенные системные функции:
* ``shutdown /s /t <секунды>`` — планирование выключения;
* ``shutdown /a``            — отмена запланированного выключения.

Принудительное закрытие приложений (``/f``) не используется никогда.
Аргументы формируются кодом, а не моделью: задержка проверяется по
диапазону, посторонние строки в команду не попадают.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .config import MAX_SHUTDOWN_DELAY, MIN_SHUTDOWN_DELAY
from .platform_bridge import PlatformBridge, PlatformError

SHUTDOWN_PROGRAM = "shutdown"


class ShutdownError(Exception):
    """Выключение невозможно или отклонено."""


@dataclass(frozen=True)
class ShutdownOutcome:
    ok: bool
    message: str
    seconds: int | None = None
    command: tuple[str, ...] = ()


class ShutdownController:
    def __init__(
        self,
        bridge: PlatformBridge,
        *,
        min_delay: int = MIN_SHUTDOWN_DELAY,
        max_delay: int = MAX_SHUTDOWN_DELAY,
        program: str | None = None,
    ) -> None:
        self.bridge = bridge
        self.min_delay = int(min_delay)
        self.max_delay = int(max_delay)
        self.program = program or resolve_shutdown_program(bridge)
        self.last_scheduled_seconds: int | None = None

    # ------------------------------------------------------------------
    def schedule(self, seconds: int) -> ShutdownOutcome:
        seconds = _validate_delay(seconds, self.min_delay, self.max_delay)
        if not self.bridge.is_windows:
            raise ShutdownError("таймер выключения доступен только в Windows")
        command = [self.program, "/s", "/t", str(seconds)]
        try:
            outcome = self.bridge.run_command(command, timeout=20.0)
        except PlatformError as exc:
            raise ShutdownError(str(exc)) from exc
        if not outcome.ok:
            detail = outcome.stderr or outcome.stdout or f"код {outcome.returncode}"
            raise ShutdownError(f"Windows отклонила планирование выключения: {detail}")
        self.last_scheduled_seconds = seconds
        minutes = seconds // 60
        return ShutdownOutcome(
            ok=True,
            message=f"Выключение запланировано через {seconds} с ({minutes} мин). Отмена: shutdown /a.",
            seconds=seconds,
            command=tuple(command),
        )

    # ------------------------------------------------------------------
    def cancel(self) -> ShutdownOutcome:
        if not self.bridge.is_windows:
            raise ShutdownError("отмена таймера выключения доступна только в Windows")
        command = [self.program, "/a"]
        try:
            outcome = self.bridge.run_command(command, timeout=20.0)
        except PlatformError as exc:
            raise ShutdownError(str(exc)) from exc
        if not outcome.ok:
            detail = outcome.stderr or outcome.stdout or f"код {outcome.returncode}"
            raise ShutdownError(f"отменить выключение не удалось: {detail}")
        self.last_scheduled_seconds = None
        return ShutdownOutcome(ok=True, message="Запланированное выключение отменено.", command=tuple(command))

    @property
    def scheduled(self) -> bool:
        return self.last_scheduled_seconds is not None


def resolve_shutdown_program(bridge: PlatformBridge) -> str:
    """Абсолютный путь к shutdown.exe на Windows, иначе имя программы.

    Абсолютный путь исключает подмену через PATH. На других платформах
    возвращается имя — вызов всё равно отклоняется до запуска процесса.
    """

    if bridge.is_windows:
        root = Path(bridge.environ.get("SystemRoot", r"C:\Windows"))
        candidate = root / "System32" / "shutdown.exe"
        if candidate.is_file():
            return str(candidate)
    return SHUTDOWN_PROGRAM


def _validate_delay(seconds: int, minimum: int, maximum: int) -> int:
    if isinstance(seconds, bool) or not isinstance(seconds, int):
        raise ShutdownError("задержка должна быть целым числом секунд")
    if seconds < minimum:
        raise ShutdownError(f"минимальная задержка выключения — {minimum} секунд")
    if seconds > maximum:
        raise ShutdownError(f"максимальная задержка выключения — {maximum} секунд (24 часа)")
    return seconds


def build_command_for_test(seconds: int) -> Sequence[str]:  # pragma: no cover - утилита
    return (SHUTDOWN_PROGRAM, "/s", "/t", str(seconds))
