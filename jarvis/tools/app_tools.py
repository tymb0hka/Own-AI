"""Запуск стандартных программ и открытие сайтов.

Путь к программе берётся только из доверенного словаря ``PlatformBridge``.
Аргументы командной строки не используются, оболочка не вызывается.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from ..config import AppConfig
from .base import Tool, ToolContext, ToolFailure, ToolResult

APP_TITLES = {
    "calculator": ("Запуск калькулятора", "Калькулятор"),
    "notepad": ("Запуск блокнота", "Блокнот"),
    "paint": ("Запуск Paint", "Paint"),
    "explorer": ("Запуск Проводника", "Проводник"),
}


def _make_app_launcher(key: str) -> Any:
    plan_label, title = APP_TITLES[key]

    def handler(_args: dict[str, Any], context: ToolContext) -> ToolResult:
        outcome = context.bridge.launch_app(key)
        if not outcome.ok:
            raise ToolFailure(f"не удалось запустить «{title}»: {outcome.detail}")
        return ToolResult.success(f"{title} запущен.", program=title, path=outcome.detail)

    return handler, plan_label, title


def _open_browser(_args: dict[str, Any], context: ToolContext) -> ToolResult:
    outcome = context.bridge.open_browser()
    if not outcome.ok:
        raise ToolFailure(f"не удалось открыть браузер: {outcome.detail}")
    return ToolResult.success("Браузер открыт.", target=outcome.detail)


def _open_website_factory(config: AppConfig):
    allowed = {name.lower(): url for name, url in config.sites.items()}

    def handler(args: dict[str, Any], context: ToolContext) -> ToolResult:
        site = str(args["site"]).strip().lower()
        url = allowed.get(site)
        if url is None:
            raise ToolFailure(
                "сайт не входит в список разрешённых: " + ", ".join(sorted(allowed))
            )
        # Повторная проверка адреса — защита от некорректного конфига.
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ToolFailure("некорректный адрес сайта в конфигурации")
        if parsed.username or parsed.password:
            raise ToolFailure("адреса с учётными данными запрещены")
        outcome = context.bridge.open_url(url)
        if not outcome.ok:
            raise ToolFailure(f"не удалось открыть {site}: {outcome.detail}")
        return ToolResult.success(f"Открыт сайт {site}: {url}", site=site, url=url)

    return handler


def app_tools(config: AppConfig) -> list[Tool]:
    tools: list[Tool] = []
    for key in ("calculator", "notepad", "paint", "explorer"):
        handler, plan_label, title = _make_app_launcher(key)
        tools.append(
            Tool(
                name=f"open_{key}",
                description=f"Запуск программы «{title}»",
                parameters={"type": "object", "properties": {}, "additionalProperties": False},
                returns="program, path",
                handler=handler,
                plan_label=plan_label,
                category="apps",
            )
        )

    tools.append(
        Tool(
            name="open_browser",
            description="Открыть браузер по умолчанию",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            returns="target",
            handler=_open_browser,
            plan_label="Запуск браузера",
            category="apps",
        )
    )

    sites = sorted({name.lower() for name in config.sites})
    tools.append(
        Tool(
            name="open_website",
            description="Открыть заранее разрешённый сайт: " + ", ".join(sites),
            parameters={
                "type": "object",
                "properties": {
                    "site": {
                        "type": "string",
                        "enum": sites,
                        "description": "Имя сайта из разрешённого списка",
                    }
                },
                "required": ["site"],
                "additionalProperties": False,
            },
            returns="site, url",
            handler=_open_website_factory(config),
            plan_label="Открытие сайта {site}",
            category="apps",
        )
    )
    return tools
