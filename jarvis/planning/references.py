"""Контролируемые ссылки на результаты предыдущих шагов.

Синтаксис: ``{{step_N.путь}}`` — например ``{{step_2.drives}}`` или
``{{step_2.drives.0.free_gb}}``. Если вся строка аргумента является одной
ссылкой, подставляется типизированное значение (число, список, объект).
Если ссылка внутри текста — значение приводится к строке.

Ссылаться можно только на уже выполненные шаги с меньшим номером.
Выражения, вызовы функций, обращение к файлам и любые другие конструкции
не поддерживаются — это не язык шаблонов, а строгое подмножество.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence

REFERENCE_PATTERN = re.compile(r"\{\{\s*step_(\d+)((?:\.\w+)*)\s*\}\}")
FULL_REFERENCE = re.compile(r"^\{\{\s*step_(\d+)((?:\.\w+)*)\s*\}\}$")


class ReferenceError_(Exception):
    """Ссылка на результат шага некорректна."""


def find_references(value: Any) -> list[tuple[int, str]]:
    """Возвращает список ``(номер шага, путь)`` из строкового аргумента."""

    found: list[tuple[int, str]] = []
    if isinstance(value, str):
        for match in REFERENCE_PATTERN.finditer(value):
            found.append((int(match.group(1)), match.group(2)))
    elif isinstance(value, Mapping):
        for item in value.values():
            found.extend(find_references(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(find_references(item))
    return found


def validate_plan_references(steps: Sequence[Mapping[str, Any]]) -> list[str]:
    """Проверяет, что ссылки указывают на предыдущие шаги плана."""

    errors: list[str] = []
    for index, step in enumerate(steps, start=1):
        for target, path in find_references(step.get("arguments", {})):
            if target < 1 or target >= index:
                errors.append(
                    f"шаг {index}: ссылка {{{{step_{target}{path}}}}} должна указывать на предыдущий шаг (1..{index - 1})"
                )
    return errors


def resolve_arguments(
    arguments: Any,
    results: Mapping[int, Mapping[str, Any]],
) -> Any:
    """Подставляет значения из результатов предыдущих шагов."""

    if isinstance(arguments, str):
        return _resolve_string(arguments, results)
    if isinstance(arguments, Mapping):
        return {key: resolve_arguments(value, results) for key, value in arguments.items()}
    if isinstance(arguments, (list, tuple)):
        return [resolve_arguments(item, results) for item in arguments]
    return arguments


def _resolve_string(text: str, results: Mapping[int, Mapping[str, Any]]) -> Any:
    full = FULL_REFERENCE.match(text.strip())
    if full:
        return _lookup(int(full.group(1)), full.group(2), results)

    def replace(match: re.Match[str]) -> str:
        value = _lookup(int(match.group(1)), match.group(2), results)
        return stringify(value)

    return REFERENCE_PATTERN.sub(replace, text)


def _lookup(step: int, path: str, results: Mapping[int, Mapping[str, Any]]) -> Any:
    if step not in results:
        raise ReferenceError_(f"результат шага {step} ещё недоступен")
    current: Any = results[step]
    if not path:
        return current
    for part in path.lstrip(".").split("."):
        if isinstance(current, Mapping):
            if part not in current:
                raise ReferenceError_(f"в результате шага {step} нет поля «{part}»")
            current = current[part]
        elif isinstance(current, (list, tuple)):
            if not part.isdigit():
                raise ReferenceError_(f"шаг {step}: «{part}» не является индексом списка")
            index = int(part)
            if index >= len(current):
                raise ReferenceError_(f"шаг {step}: индекс {index} вне списка")
            current = current[index]
        else:
            raise ReferenceError_(f"шаг {step}: поле «{part}» недоступно")
    return current


def stringify(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, default=str)
