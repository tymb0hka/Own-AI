"""Платформенный мост.

Все действия, выходящие за пределы процесса (запуск программ, открытие
сайтов, системные команды, чтение характеристик), собраны здесь. Это
позволяет в тестах подменить любую реальную операцию, не трогая код
инструментов, и не разбрасывать ``subprocess`` по всему проекту.

Никакого ``shell=True``, никаких произвольных команд: только программы
из доверенного списка и заранее известные аргументы.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


class PlatformError(Exception):
    """Операция платформы завершилась неудачей."""


@dataclass
class CommandOutcome:
    ok: bool
    returncode: int | None
    stdout: str = ""
    stderr: str = ""


@dataclass
class ProcessOutcome:
    ok: bool
    detail: str = ""


APP_KEYS = ("calculator", "notepad", "paint", "explorer")


def windows_app_paths(environ: Mapping[str, str] | None = None) -> dict[str, Path]:
    """Доверенные пути к стандартным программам Windows."""

    env = dict(environ if environ is not None else os.environ)
    system_root = Path(env.get("SystemRoot", r"C:\Windows"))
    system32 = system_root / "System32"
    return {
        "calculator": system32 / "calc.exe",
        "notepad": system32 / "notepad.exe",
        "paint": system32 / "mspaint.exe",
        "explorer": system_root / "explorer.exe",
    }


class PlatformBridge:
    """Реализация по умолчанию — настоящая система."""

    def __init__(
        self,
        *,
        platform_name: str | None = None,
        app_paths: Mapping[str, Path] | None = None,
        popen: Callable[..., Any] | None = None,
        run: Callable[..., Any] | None = None,
        opener: Callable[[str], Any] | None = None,
        browser_opener: Callable[[str], Any] | None = None,
        disk_usage: Callable[[str], Any] | None = None,
        list_drives: Callable[[], Sequence[str]] | None = None,
        memory_info: Callable[[], tuple[int | None, int | None]] | None = None,
        cpu_name: Callable[[], str | None] | None = None,
        now: Callable[[], datetime] | None = None,
        environ: Mapping[str, str] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.platform_name = platform_name or _default_platform()
        self._environ = environ if environ is not None else os.environ
        self._popen = popen or subprocess.Popen
        self._run = run or subprocess.run
        self._opener = opener or webbrowser.open
        self._browser_opener = browser_opener or (lambda url: webbrowser.open_new(url))
        self._disk_usage = disk_usage or shutil.disk_usage
        self._list_drives = list_drives or (lambda: list_drives_for(self.platform_name))
        self._memory_info = memory_info or _memory_info
        self._cpu_name = cpu_name or _cpu_name
        self._now = now or datetime.now
        self._sleep = sleep or __import__("time").sleep
        self.app_paths = dict(app_paths) if app_paths is not None else (
            windows_app_paths(self._environ) if self.platform_name == "nt" else {}
        )

    # ------------------------------------------------------------------
    @property
    def is_windows(self) -> bool:
        return self.platform_name == "nt"

    @property
    def environ(self) -> Mapping[str, str]:
        return self._environ

    def now(self) -> datetime:
        return self._now()

    def sleep(self, seconds: float) -> None:
        self._sleep(seconds)

    # ------------------------------------------------------------------
    def app_path(self, key: str) -> Path | None:
        path = self.app_paths.get(key)
        return Path(path) if path is not None else None

    def launch_app(self, key: str) -> ProcessOutcome:
        """Запускает стандартную программу без аргументов и без shell."""

        if not self.is_windows:
            return ProcessOutcome(False, "запуск приложений Windows не поддерживается на этой платформе")
        path = self.app_path(key)
        if path is None:
            return ProcessOutcome(False, f"неизвестная программа: {key}")
        if not path.is_file():
            return ProcessOutcome(False, f"программа не найдена: {path}")
        try:
            self._popen([str(path)], close_fds=True, shell=False)
        except (OSError, ValueError) as exc:
            return ProcessOutcome(False, f"не удалось запустить {path.name}: {exc}")
        return ProcessOutcome(True, str(path))

    def open_url(self, url: str) -> ProcessOutcome:
        if not isinstance(url, str) or not url:
            return ProcessOutcome(False, "пустой адрес")
        try:
            opened = self._opener(url)
        except Exception as exc:  # noqa: BLE001 - любая ошибка ОС/браузера
            return ProcessOutcome(False, f"не удалось открыть адрес: {exc}")
        # webbrowser возвращает False, если браузер не найден: это не успех.
        if opened is False:
            return ProcessOutcome(False, "браузер по умолчанию не найден")
        return ProcessOutcome(True, url)

    def open_browser(self) -> ProcessOutcome:
        try:
            opened = self._browser_opener("about:blank")
        except Exception as exc:  # noqa: BLE001
            return ProcessOutcome(False, f"не удалось открыть браузер: {exc}")
        if opened is False:
            return ProcessOutcome(False, "браузер по умолчанию не найден")
        return ProcessOutcome(True, "about:blank")

    # ------------------------------------------------------------------
    def run_command(self, args: Sequence[str], *, timeout: float = 15.0) -> CommandOutcome:
        """Запускает процесс с фиксированным списком аргументов (без shell)."""

        if not isinstance(args, (list, tuple)) or not args:
            raise PlatformError("команда должна быть непустым списком аргументов")
        for arg in args:
            if not isinstance(arg, str):
                raise PlatformError("аргументы команды должны быть строками")
        try:
            completed = self._run(
                list(args),
                capture_output=True,
                text=True,
                timeout=timeout,
                shell=False,
                check=False,
            )
        except FileNotFoundError as exc:
            raise PlatformError("системная программа не найдена") from exc
        except subprocess.TimeoutExpired as exc:
            raise PlatformError("системная команда не ответила вовремя") from exc
        except OSError as exc:
            raise PlatformError(f"не удалось выполнить команду: {exc}") from exc
        return CommandOutcome(
            ok=getattr(completed, "returncode", 1) == 0,
            returncode=getattr(completed, "returncode", None),
            stdout=(getattr(completed, "stdout", "") or "").strip(),
            stderr=(getattr(completed, "stderr", "") or "").strip(),
        )

    # ------------------------------------------------------------------
    def disk_usage(self, path: str) -> tuple[int, int, int]:
        return tuple(self._disk_usage(path))  # type: ignore[return-value]

    def list_drives(self) -> list[str]:
        return list(self._list_drives())

    def memory_info(self) -> tuple[int | None, int | None]:
        return self._memory_info()

    def cpu_name(self) -> str | None:
        return self._cpu_name()

    # ------------------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "platform": self.platform_name,
            "python": sys.version.split()[0],
            "apps": {key: str(path) for key, path in self.app_paths.items()},
        }


def _default_platform() -> str:
    return "nt" if os.name == "nt" else os.name


def list_drives_for(platform_name: str) -> list[str]:
    """Список корневых точек: буквы дисков на Windows, "/" на POSIX."""

    if platform_name == "nt":
        try:
            import ctypes

            bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        except Exception:  # noqa: BLE001 - ctypes может отсутствовать
            return []
        drives = []
        for index in range(26):
            if bitmask & (1 << index):
                drives.append(f"{chr(ord('A') + index)}:\\")
        return drives
    return ["/"]


def _memory_info() -> tuple[int | None, int | None]:
    """(всего, свободно) оперативной памяти в байтах, без сторонних пакетов."""

    if os.name == "nt":
        try:
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys), int(status.ullAvailPhys)
        except Exception:  # noqa: BLE001
            return None, None
        return None, None

    try:
        values: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                if key in {"MemTotal", "MemAvailable"}:
                    values[key] = int(rest.strip().split()[0]) * 1024
        if "MemTotal" in values:
            return values.get("MemTotal"), values.get("MemAvailable")
    except (OSError, ValueError, IndexError):
        return None, None
    return None, None


def _cpu_name() -> str | None:
    if os.name == "nt":
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            )
            try:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
            finally:
                winreg.CloseKey(key)
            return str(value).strip() or None
        except Exception:  # noqa: BLE001 - реестр может быть недоступен
            return None
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip() or None
    except OSError:
        return None
    return None
