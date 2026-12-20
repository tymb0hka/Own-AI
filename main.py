"""Точка входа JARVIS v0.1.

Запуск:
    .venv\\Scripts\\python.exe main.py
    .venv\\Scripts\\python.exe main.py --check
"""

from __future__ import annotations

import argparse
import sys

from jarvis import __version__
from jarvis.cli import JarvisCLI, print_diagnostics
from jarvis.config import AppConfig, ConfigError
from jarvis.permissions import PermissionsConfigError


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="J.A.R.V.I.S. — локальный ИИ-агент для Windows 11",
    )
    parser.add_argument("--check", action="store_true", help="проверить окружение и выйти")
    parser.add_argument("--version", action="version", version=f"JARVIS {__version__}")
    parser.add_argument(
        "--no-health-check",
        action="store_true",
        help="не проверять Ollama при запуске (быстрее)",
    )
    return parser.parse_args(argv)


def configure_stdio() -> None:
    """UTF-8 для консоли и перенаправленного вывода.

    В Windows консоль Python обычно уже работает в UTF-8 (PEP 528), но при
    перенаправлении вывода кодировка может быть cp866/cp1251. Явное
    переключение избавляет от UnicodeEncodeError на русском тексте.
    """

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    configure_stdio()
    args = parse_args(argv)
    try:
        config = AppConfig.load()
    except ConfigError as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 1

    if args.check:
        try:
            return print_diagnostics(config)
        except (ConfigError, PermissionsConfigError) as exc:
            print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
            return 1

    try:
        cli = JarvisCLI(config, check_health=not args.no_health_check)
    except (ConfigError, PermissionsConfigError) as exc:
        print(f"Ошибка конфигурации: {exc}", file=sys.stderr)
        return 1

    try:
        return cli.run()
    except KeyboardInterrupt:
        print("\nЗавершение работы по Ctrl+C.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
