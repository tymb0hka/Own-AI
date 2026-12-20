"""Реестр инструментов."""

from __future__ import annotations

from typing import Iterable, Iterator, Mapping

from .base import Tool


class RegistryError(Exception):
    """Ошибка регистрации инструмента."""


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    # ------------------------------------------------------------------
    def register(self, tool: Tool) -> Tool:
        if not isinstance(tool, Tool):
            raise RegistryError("можно регистрировать только объекты Tool")
        name = tool.name.strip()
        if not name or not name.replace("_", "").isalnum() or not name[0].isalpha():
            raise RegistryError(f"недопустимое имя инструмента: {tool.name!r}")
        if name in self._tools:
            raise RegistryError(f"инструмент уже зарегистрирован: {name}")
        self._tools[name] = tool
        return tool

    def register_all(self, tools: Iterable[Tool]) -> "ToolRegistry":
        for tool in tools:
            self.register(tool)
        return self

    # ------------------------------------------------------------------
    def get(self, name: str) -> Tool | None:
        return self._tools.get(name) if isinstance(name, str) else None

    def require(self, name: str) -> Tool:
        tool = self.get(name)
        if tool is None:
            raise RegistryError(f"неизвестный инструмент: {name}")
        return tool

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def __iter__(self) -> Iterator[Tool]:
        return iter(self._tools.values())

    # ------------------------------------------------------------------
    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def names_by_category(self) -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = {}
        for tool in self._tools.values():
            grouped.setdefault(tool.category, []).append(tool.name)
        return {key: sorted(value) for key, value in sorted(grouped.items())}

    def specs(self) -> list[dict]:
        return [tool.spec() for tool in self._tools.values()]

    def catalog(self) -> list[Mapping[str, object]]:
        return [tool.shell() for tool in self._tools.values()]

    def unknown(self, names: Iterable[str]) -> list[str]:
        return [name for name in names if name not in self._tools]
