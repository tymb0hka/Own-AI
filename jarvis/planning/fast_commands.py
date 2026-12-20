"""Быстрый локальный обработчик простых команд.

Таблица правил вместо цепочки if/elif: новое правило — новая запись
``FastRule``. Правила срабатывают только на полное совпадение с фразой,
поэтому составные поручения («характеристики, диски и отчёт») уходят
к нейросети, а не режутся на части.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

from .plan import Plan, PlanStep

_OPEN_VERBS = r"(?:открой|открыть|запусти|запустить|включи|включить)"


def normalize(text: str) -> str:
    if not isinstance(text, str):
        return ""
    text = text.strip().lower().replace("ё", "е")
    text = re.sub(r"[.!?]+$", "", text)
    text = re.sub(r"\s+", " ", text)
    return text


def _plan(goal: str, *calls: tuple[str, dict]) -> Plan:
    steps = tuple(
        PlanStep(number=index, tool=tool, arguments=arguments)
        for index, (tool, arguments) in enumerate(calls, start=1)
    )
    return Plan(goal=goal, steps=steps, origin="fast")


@dataclass(frozen=True)
class FastRule:
    name: str
    patterns: Sequence[re.Pattern[str]]
    builder: Callable[[re.Match[str]], Plan]
    priority: int = 0

    def match(self, text: str) -> Plan | None:
        for pattern in self.patterns:
            found = pattern.fullmatch(text)
            if found:
                return self.builder(found)
        return None


def _rules() -> list[FastRule]:
    verb_prefix = rf"^(?:{_OPEN_VERBS})"

    def compile_all(*patterns: str) -> tuple[re.Pattern[str], ...]:
        return tuple(re.compile(pattern) for pattern in patterns)

    return [
        FastRule(
            name="time",
            patterns=compile_all(
                r"(?:который час|сколько времени|сколько сейчас времени)",
                r"(?:какое|текущее|точное)\s+(?:сейчас\s+)?время",
                r"время",
            ),
            builder=lambda _m: _plan("Текущее время", ("get_time", {})),
            priority=10,
        ),
        FastRule(
            name="date",
            patterns=compile_all(
                r"(?:какое|какая)\s+(?:сегодня|сейчас)\s+(?:число|дата)",
                r"(?:какая|текущая|сегодняшняя)\s+дата",
                r"дата",
                r"какой сегодня день",
            ),
            builder=lambda _m: _plan("Текущая дата", ("get_date", {})),
            priority=10,
        ),
        FastRule(
            name="date_and_time",
            patterns=compile_all(
                r"(?:дата|число)\s+и\s+(?:время|час)",
                r"(?:время|час)\s+и\s+(?:дата|число)",
            ),
            builder=lambda _m: _plan("Дата и время", ("get_date", {}), ("get_time", {})),
            priority=20,
        ),
        FastRule(
            name="system_info",
            patterns=compile_all(
                rf"(?:{verb_prefix}\s+|покажи\s+|выведи\s+|расскажи\s+)?"
                r"(?:характеристики|параметры|информацию|данные)\s+(?:компьютера|пк|системы)",
                r"(?:что за|какой)\s+(?:у меня\s+)?(?:компьютер|пк)",
                r"характеристики компьютера",
            ),
            builder=lambda _m: _plan("Характеристики компьютера", ("get_system_info", {})),
            priority=10,
        ),
        FastRule(
            name="disk_usage",
            patterns=compile_all(
                r"(?:проверь\s+)?свободное место(?:\s+на\s+дисках)?",
                r"сколько\s+(?:свободного\s+)?места(?:\s+на\s+дисках)?",
                r"(?:место|места)\s+на\s+дисках",
            ),
            builder=lambda _m: _plan("Свободное место на дисках", ("get_disk_usage", {})),
            priority=10,
        ),
        FastRule(
            name="capabilities",
            patterns=compile_all(
                r"что ты умеешь",
                r"(?:список|какие)\s+(?:возможностей|команд|действий|умений)",
                r"(?:покажи|твои)\s+возможности",
            ),
            builder=lambda _m: _plan("Список возможностей", ("list_capabilities", {})),
            priority=10,
        ),
        FastRule(
            name="open_application",
            patterns=(
                re.compile(rf"{verb_prefix}\s+(?:калькулятор|калькулятор windows)"),
                re.compile(rf"{verb_prefix}\s+(?:блокнот|notepad)"),
                re.compile(rf"{verb_prefix}\s+(?:paint|пейнт|паинт|графический редактор)"),
                re.compile(rf"{verb_prefix}\s+(?:проводник|explorer|мой компьютер)"),
                re.compile(rf"{verb_prefix}\s+(?:браузер|browser)"),
            ),
            builder=_builder_open_app,
            priority=30,
        ),
        FastRule(
            name="open_website",
            patterns=(
                re.compile(
                    rf"{verb_prefix}\s+(?:сайт\s+|страницу\s+|вкладку\s+)?"
                    r"(youtube|ютуб|google|гугл|яндекс|yandex|википедию|википедия|wikipedia)"
                ),
                re.compile(
                    r"(youtube|ютуб|google|гугл|яндекс|yandex|википедию|википедия|wikipedia)"
                ),
            ),
            builder=_builder_open_site,
            priority=20,
        ),
        FastRule(
            name="cancel_shutdown",
            patterns=compile_all(
                r"(?:отмени|отменить|убери|стоп)\s+(?:таймер\s+)?выключени[ея]",
                r"не\s+выключай\s+компьютер",
            ),
            builder=lambda _m: _plan("Отмена выключения", ("cancel_shutdown", {})),
            priority=40,
        ),
        FastRule(
            name="create_folder",
            patterns=(
                re.compile(r"(?:создай|создать|сделай)\s+(?:папку|каталог)\s+(?P<path>[^,;]+)"),
            ),
            builder=lambda m: _plan(
                f"Создание папки {m.group('path').strip()}",
                ("create_folder", {"path": m.group("path").strip()}),
            ),
            priority=5,
        ),
    ]


_SITE_ALIASES = {
    "youtube": "youtube",
    "ютуб": "youtube",
    "google": "google",
    "гугл": "google",
    "яндекс": "yandex",
    "yandex": "yandex",
    "википедию": "wikipedia",
    "википедия": "wikipedia",
    "wikipedia": "wikipedia",
}


def _builder_open_app(match: re.Match[str]) -> Plan:
    text = match.group(0)
    if "калькулятор" in text:
        return _plan("Запуск калькулятора", ("open_calculator", {}))
    if "блокнот" in text or "notepad" in text:
        return _plan("Запуск блокнота", ("open_notepad", {}))
    if "paint" in text or "пейнт" in text or "паинт" in text or "графический" in text:
        return _plan("Запуск Paint", ("open_paint", {}))
    if "проводник" in text or "explorer" in text or "мой компьютер" in text:
        return _plan("Запуск Проводника", ("open_explorer", {}))
    return _plan("Запуск браузера", ("open_browser", {}))


def _builder_open_site(match: re.Match[str]) -> Plan:
    alias = match.group(1)
    site = _SITE_ALIASES.get(alias, alias)
    return _plan(f"Открытие сайта {site}", ("open_website", {"site": site}))


class FastCommandMatcher:
    """Таблица быстрых правил с подменяемым набором (для расширения)."""

    def __init__(self, rules: Iterable[FastRule] | None = None) -> None:
        self._rules: list[FastRule] = sorted(
            list(rules if rules is not None else _rules()),
            key=lambda rule: rule.priority,
            reverse=True,
        )

    @property
    def rules(self) -> tuple[FastRule, ...]:
        return tuple(self._rules)

    def match(self, text: str) -> Plan | None:
        normalized = normalize(text)
        if not normalized:
            return None
        for rule in self._rules:
            plan = rule.match(normalized)
            if plan is not None:
                return plan
        return None

    def describe(self) -> list[str]:
        return [rule.name for rule in self._rules]
