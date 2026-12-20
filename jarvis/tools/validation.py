"""Проверка аргументов инструментов по упрощённой JSON-схеме.

Поддерживается подмножество JSON Schema, достаточное для описания
инструментов агента: type, properties, required, additionalProperties,
enum, minimum/maximum, minLength/maxLength, pattern, items, default.
Сторонних зависимостей нет.

Схема — единственный источник правды об аргументах: лишние поля
отбрасываются или запрещаются, значения приводятся к нужному типу,
диапазоны проверяются до выполнения действия.
"""

from __future__ import annotations

import re
from typing import Any, Mapping


class ArgumentError(Exception):
    """Аргументы не соответствуют схеме инструмента."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}


def validate_arguments(schema: Mapping[str, Any] | None, arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    """Проверяет аргументы и возвращает нормализованную копию."""

    schema = schema or {"type": "object", "properties": {}}
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        raise ArgumentError("аргументы должны быть объектом JSON")
    return _validate_object(schema, arguments, path="")


def _validate_object(schema: Mapping[str, Any], value: Mapping[str, Any], *, path: str) -> dict[str, Any]:
    properties: Mapping[str, Any] = schema.get("properties") or {}
    required: list[str] = list(schema.get("required") or [])
    extra_policy = schema.get("additionalProperties", False)

    missing = [name for name in required if name not in value]
    if missing:
        raise ArgumentError(
            "не указаны обязательные аргументы: " + ", ".join(_label(path, name) for name in missing),
            field=_label(path, missing[0]),
        )

    result: dict[str, Any] = {}
    for name, raw in value.items():
        if name not in properties:
            if extra_policy is False:
                raise ArgumentError(f"неизвестный аргумент: {_label(path, name)}", field=_label(path, name))
            result[name] = raw
            continue
        result[name] = _validate_value(properties[name] or {}, raw, path=_label(path, name))

    for name, spec in properties.items():
        if name not in result and isinstance(spec, Mapping) and "default" in spec:
            result[name] = _validate_value(spec, spec["default"], path=_label(path, name))
    return result


def _validate_value(spec: Mapping[str, Any], value: Any, *, path: str) -> Any:
    expected = spec.get("type")
    if expected is None:
        return value

    if expected == "object":
        if not isinstance(value, Mapping):
            raise ArgumentError(f"{path}: ожидается объект", field=path)
        return _validate_object(spec, value, path=path)

    if expected == "array":
        if not isinstance(value, (list, tuple)):
            raise ArgumentError(f"{path}: ожидается массив", field=path)
        items_schema = spec.get("items")
        values = list(value)
        if isinstance(items_schema, Mapping):
            values = [_validate_value(items_schema, item, path=f"{path}[{i}]") for i, item in enumerate(values)]
        max_items = spec.get("maxItems")
        if isinstance(max_items, int) and len(values) > max_items:
            raise ArgumentError(f"{path}: не больше {max_items} элементов", field=path)
        return values

    if expected == "integer":
        value = _coerce_int(value, path)
    elif expected == "number":
        value = _coerce_number(value, path)
    elif expected == "boolean":
        if isinstance(value, bool):
            pass
        elif isinstance(value, str) and value.strip().lower() in {"true", "false", "да", "нет", "1", "0"}:
            value = value.strip().lower() in {"true", "да", "1"}
        elif isinstance(value, int) and value in (0, 1):
            value = bool(value)
        else:
            raise ArgumentError(f"{path}: ожидается true/false", field=path)
    elif expected == "string":
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ArgumentError(f"{path}: ожидается строка", field=path)
        value = str(value).strip()

    if expected == "string":
        min_length = spec.get("minLength")
        max_length = spec.get("maxLength")
        if isinstance(min_length, int) and len(value) < min_length:
            raise ArgumentError(f"{path}: короче минимальной длины {min_length}", field=path)
        if isinstance(max_length, int) and len(value) > max_length:
            raise ArgumentError(f"{path}: длиннее максимальной длины {max_length}", field=path)
        pattern = spec.get("pattern")
        if isinstance(pattern, str) and not re.fullmatch(pattern, value):
            raise ArgumentError(f"{path}: недопустимый формат значения", field=path)

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = spec.get("minimum")
        maximum = spec.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            raise ArgumentError(f"{path}: меньше допустимого ({minimum})", field=path)
        if isinstance(maximum, (int, float)) and value > maximum:
            raise ArgumentError(f"{path}: больше допустимого ({maximum})", field=path)

    enum = spec.get("enum")
    if isinstance(enum, (list, tuple)) and value not in enum:
        allowed = ", ".join(str(item) for item in enum)
        raise ArgumentError(f"{path}: допустимые значения — {allowed}", field=path)

    return value


def _coerce_int(value: Any, path: str) -> int:
    if isinstance(value, bool):
        raise ArgumentError(f"{path}: ожидается целое число", field=path)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?\d+", text):
            return int(text)
        if re.fullmatch(r"[+-]?\d+\.0+", text):
            return int(float(text))
    raise ArgumentError(f"{path}: ожидается целое число", field=path)


def _coerce_number(value: Any, path: str) -> float:
    if isinstance(value, bool):
        raise ArgumentError(f"{path}: ожидается число", field=path)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().replace(",", "."))
        except ValueError as exc:
            raise ArgumentError(f"{path}: ожидается число", field=path) from exc
    raise ArgumentError(f"{path}: ожидается число", field=path)


def _label(path: str, name: str) -> str:
    return f"{path}.{name}" if path else name
