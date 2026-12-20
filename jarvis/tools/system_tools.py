"""Инструменты чтения информации о системе.

Всё считается локально, без сетевых сервисов и сторонних пакетов.
Если значение получить нельзя, оно возвращается как ``None`` —
выдумывать характеристики запрещено.
"""

from __future__ import annotations

import locale
import os
import platform
import sys
from typing import Any

from .base import Tool, ToolContext, ToolFailure, ToolResult

WEEKDAYS_RU = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)
MONTHS_RU = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


def _gb(value: int | float | None) -> float | None:
    return None if value is None else round(float(value) / (1024 ** 3), 2)


def _now(context: ToolContext):
    return context.bridge.now()


# ----------------------------------------------------------------------
def _get_time(_args: dict[str, Any], context: ToolContext) -> ToolResult:
    moment = _now(context)
    offset = moment.astimezone().strftime("%z")
    tz_name = moment.astimezone().tzname() or "локальное время"
    text = moment.strftime("%H:%M:%S")
    return ToolResult.success(
        f"Сейчас {text} ({tz_name}).",
        time=text,
        hours=moment.hour,
        minutes=moment.minute,
        seconds=moment.second,
        timezone=f"UTC{offset[:3]}:{offset[3:]}" if offset else "UTC+00:00",
        iso=moment.isoformat(timespec="seconds"),
    )


def _get_date(_args: dict[str, Any], context: ToolContext) -> ToolResult:
    moment = _now(context)
    weekday = WEEKDAYS_RU[moment.weekday()]
    pretty = f"{moment.day} {MONTHS_RU[moment.month - 1]} {moment.year} года"
    return ToolResult.success(
        f"Сегодня {pretty}, {weekday}.",
        date=moment.strftime("%d.%m.%Y"),
        weekday=weekday,
        iso_date=moment.date().isoformat(),
        year=moment.year,
        month=moment.month,
        day=moment.day,
    )


def _get_system_info(_args: dict[str, Any], context: ToolContext) -> ToolResult:
    bridge = context.bridge
    total_memory, free_memory = bridge.memory_info()
    cpu = bridge.cpu_name()
    data = {
        "os": f"{platform.system()} {platform.release()}".strip(),
        "os_version": platform.version() or None,
        "machine": platform.machine() or None,
        "processor": cpu or platform.processor() or None,
        "cpu_cores": os.cpu_count(),
        "ram_total_gb": _gb(total_memory),
        "ram_free_gb": _gb(free_memory),
        "python": platform.python_version(),
        "hostname": platform.node() or None,
        "user": os.environ.get("USERNAME") or os.environ.get("USER") or None,
        "encoding": locale.getpreferredencoding(False),
    }
    parts = [f"ОС: {data['os']}"]
    if data["processor"]:
        parts.append(f"Процессор: {data['processor']}")
    if data["cpu_cores"]:
        parts.append(f"Ядер: {data['cpu_cores']}")
    if data["ram_total_gb"]:
        free = f", свободно {data['ram_free_gb']} ГБ" if data["ram_free_gb"] else ""
        parts.append(f"ОЗУ: {data['ram_total_gb']} ГБ{free}")
    parts.append(f"Python: {data['python']}")
    return ToolResult.success("; ".join(parts), **data)


def _get_disk_usage(_args: dict[str, Any], context: ToolContext) -> ToolResult:
    bridge = context.bridge
    drives = bridge.list_drives()
    if not drives:
        raise ToolFailure("не удалось определить список дисков")
    result = []
    skipped = []
    for mount in drives:
        try:
            total, _used, free = bridge.disk_usage(mount)
        except OSError as exc:
            skipped.append({"mount": mount, "error": str(exc)})
            continue
        if total <= 0:
            skipped.append({"mount": mount, "error": "нулевой объём"})
            continue
        used = total - free
        result.append(
            {
                "mount": mount,
                "total_gb": _gb(total),
                "used_gb": _gb(used),
                "free_gb": _gb(free),
                "free_percent": round(free / total * 100, 1),
            }
        )
    if not result:
        raise ToolFailure("не удалось прочитать данные ни по одному диску")
    parts = [f"{row['mount']}: свободно {row['free_gb']} ГБ из {row['total_gb']} ГБ" for row in result]
    return ToolResult.success(
        "; ".join(parts),
        drives=result,
        skipped=skipped,
        total_free_gb=round(sum(row["free_gb"] for row in result), 2),
    )


def _list_capabilities(_args: dict[str, Any], context: ToolContext) -> ToolResult:
    registry = getattr(context, "registry", None)
    if registry is None:
        raise ToolFailure("реестр инструментов недоступен")
    names = list(registry.names)
    grouped = registry.names_by_category()
    return ToolResult.success(
        "Доступно действий: " + str(len(names)),
        count=len(names),
        tools=names,
        categories=grouped,
    )


# ----------------------------------------------------------------------
def system_tools() -> list[Tool]:
    return [
        Tool(
            name="get_time",
            description="Текущее время на этом компьютере",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            returns="time, timezone, iso",
            handler=_get_time,
            plan_label="Получение текущего времени",
            category="info",
        ),
        Tool(
            name="get_date",
            description="Текущая дата и день недели",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            returns="date, weekday, iso_date",
            handler=_get_date,
            plan_label="Получение текущей даты",
            category="info",
        ),
        Tool(
            name="get_system_info",
            description="Характеристики компьютера: ОС, процессор, ядра, объём ОЗУ, Python",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            returns="os, processor, cpu_cores, ram_total_gb, ram_free_gb, python",
            handler=_get_system_info,
            plan_label="Получение характеристик ПК",
            category="info",
        ),
        Tool(
            name="get_disk_usage",
            description="Свободное и занятое место на дисках",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            returns="drives[{mount,total_gb,used_gb,free_gb,free_percent}], total_free_gb",
            handler=_get_disk_usage,
            plan_label="Проверка свободного места на дисках",
            category="info",
        ),
        Tool(
            name="list_capabilities",
            description="Список доступных действий и их категорий",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            returns="count, tools, categories",
            handler=_list_capabilities,
            plan_label="Получение списка возможностей",
            category="info",
        ),
    ]
