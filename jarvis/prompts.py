"""Инструкции и схемы для нейросети.

Три режима:
* ``dialog``  — обычный разговор (без system-сообщения, профиль модели
                не подменяется);
* ``planning`` — строгий JSON-план по схеме, с перечнем инструментов;
* ``report``   — короткий связный отчёт по результатам шагов.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Sequence

# ----------------------------------------------------------------------
# Схема плана (structured outputs Ollama)
# ----------------------------------------------------------------------
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "goal": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string"},
                    "arguments": {"type": "object"},
                    "purpose": {"type": "string"},
                },
                "required": ["tool", "arguments"],
            },
        },
        "clarification": {"type": "string"},
    },
    "required": ["goal", "steps"],
}

PLAN_INSTRUCTION = """Ты — планировщик локального агента JARVIS на Windows 11.
Твоя задача — по поручению пользователя составить КОРОТКИЙ план из вызовов РАЗРЕШЁННЫХ инструментов.
Отвечай ТОЛЬКО JSON-объектом по заданной схеме. Никакого текста вне JSON.

Правила:
1. Используй только инструменты из списка ниже. Придумывать инструменты запрещено.
2. Аргументы должны строго соответствовать схеме инструмента. Никакого кода, команд оболочки, PowerShell, cmd, python -c.
3. Не больше {max_steps} шагов. Не добавляй шаги «на всякий случай».
4. Если для шага нужен результат предыдущего шага, используй ссылку вида {{{{step_N.поле}}}} (N — номер шага, нумерация с 1). Пример: {{{{step_2.drives}}}}.
5. Если поручение неоднозначно или не хватает данных — верни "steps": [] и заполни "clarification" одним коротким вопросом пользователю.
6. Если поручение вообще не требует инструментов (болтовня, вопрос о тебе) — верни "steps": [] без "clarification".
7. Не спрашивай подтверждение в тексте: подтверждениями управляет система безопасности.
8. Значения аргументов — только простые (строки, числа, флаги). Никаких выражений и вычислений.
9. Пути к файлам — только относительные, внутри workspace.

Доступные инструменты:
{tools}
"""

REPAIR_INSTRUCTION = """Предыдущий ответ не соответствует требованиям.
Ошибка: {error}
Верни ИСПРАВЛЕННЫЙ план строго по схеме. Только JSON-объект, без пояснений и без markdown."""

REPORT_INSTRUCTION = """Ты — JARVIS. Составь краткий отчёт пользователю о выполненной задаче на русском языке.
Опиши по пунктам, что реально сделано, и укажи пути созданных файлов.
Не придумывай действия, которых нет в результатах. Не используй markdown-таблицы.
Максимум 5 строк. Если что-то не удалось — честно скажи об этом."""

DIALOG_REPLY_LIMIT = 600


def render_tool_catalog(tools: Iterable[Mapping[str, Any]]) -> str:
    """Компактное описание инструментов для промпта планирования."""

    lines: list[str] = []
    for tool in tools:
        params = tool.get("parameters", {}) or {}
        props = params.get("properties", {}) or {}
        required = params.get("required", []) or []
        parts = []
        for name, spec in props.items():
            if not isinstance(spec, Mapping):
                spec = {}
            kind = spec.get("type", "any")
            if "enum" in spec and isinstance(spec["enum"], Sequence):
                kind = "|".join(str(item) for item in spec["enum"])
            flag = "" if name in required else "?"
            parts.append(f"{name}{flag}:{kind}")
        signature = ", ".join(parts) if parts else "без аргументов"
        description = str(tool.get("description", "")).strip().splitlines()[0]
        lines.append(f"- {tool.get('name')}({signature}) — {description}")
    if not lines:
        return "(инструменты недоступны)"
    return "\n".join(lines)


def planning_messages(
    *,
    user_text: str,
    tools: Iterable[Mapping[str, Any]],
    history: Sequence[Any] = (),
    max_steps: int = 8,
) -> list[Any]:
    """Готовит сообщения для режима планирования."""

    from .models.base import ChatMessage  # локальный импорт, чтобы не плодить циклы

    system = PLAN_INSTRUCTION.format(
        max_steps=max_steps,
        tools=render_tool_catalog(tools),
    )
    messages: list[ChatMessage] = [ChatMessage.system(system)]
    for message in history:
        messages.append(ChatMessage(message.role, message.content))
    messages.append(ChatMessage.user(user_text))
    return messages


def report_messages(*, user_text: str, results: Sequence[Mapping[str, Any]]) -> list[Any]:
    from .models.base import ChatMessage

    compact = json.dumps(list(results), ensure_ascii=False, default=str)[:4000]
    return [
        ChatMessage.system(REPORT_INSTRUCTION),
        ChatMessage.user(f"Поручение: {user_text}\nРезультаты шагов (JSON): {compact}"),
    ]
