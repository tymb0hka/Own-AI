"""Файловые инструменты. Запись только внутри ``workspace``."""

from __future__ import annotations

from typing import Any, Mapping

from ..permissions import PermissionLevel
from .base import Tool, ToolContext, ToolFailure, ToolResult
from .workspace import WorkspaceError


def _make_report_permission(workspace) -> Any:
    """Перезапись существующего файла требует отдельного подтверждения."""
    def override(args: Mapping[str, Any]) -> PermissionLevel | None:
        filename = args.get("filename")
        if not isinstance(filename, str) or not filename.strip():
            return None
        try:
            path = workspace.resolve(filename)
        except WorkspaceError:
            return None
        # Подтверждение нужно именно для перезаписи существующего файла.
        if path.exists() and bool(args.get("overwrite")):
            return PermissionLevel.CONFIRM
        return None

    return override


def _create_report_factory(workspace, max_bytes: int):
    def handler(args: dict[str, Any], context: ToolContext) -> ToolResult:
        filename = str(args["filename"])
        content = str(args.get("content", "") or "")
        overwrite = bool(args.get("overwrite", False))
        if not content.strip():
            raise ToolFailure("текст отчёта пуст — нечего сохранять")
        try:
            path = workspace.write_text(filename, content, overwrite=overwrite, max_bytes=max_bytes)
        except WorkspaceError as exc:
            raise ToolFailure(f"не удалось создать отчёт: {exc}") from exc
        display = workspace.display(path)
        size = len(content.encode("utf-8"))
        return ToolResult.success(
            f"Отчёт создан. Расположение: {display}",
            path=display,
            absolute_path=str(path),
            size_bytes=size,
            overwritten=overwrite,
            lines=content.count("\n") + 1,
        )

    return handler


def _create_folder_factory(workspace):
    def handler(args: dict[str, Any], context: ToolContext) -> ToolResult:
        name = str(args["path"])
        try:
            path = workspace.make_directory(name)
        except WorkspaceError as exc:
            raise ToolFailure(f"не удалось создать папку: {exc}") from exc
        display = workspace.display(path)
        return ToolResult.success(f"Папка готова: {display}", path=display, absolute_path=str(path))

    return handler


def file_tools(workspace, *, max_file_bytes: int = 200_000) -> list[Tool]:
    return [
        Tool(
            name="create_report",
            description="Создать текстовый отчёт в папке workspace",
            parameters={
                "type": "object",
                "properties": {
                    "filename": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 180,
                        "pattern": r"[^\r\n\t]+",
                        "description": "Путь относительно workspace, например system_report.txt",
                    },
                    "content": {
                        "type": "string",
                        "maxLength": 20000,
                        "description": "Текст отчёта. Можно использовать {{step_N.поле}}",
                    },
                    "overwrite": {
                        "type": "boolean",
                        "default": False,
                        "description": "Перезаписать существующий файл (после подтверждения)",
                    },
                },
                "required": ["filename"],
                "additionalProperties": False,
            },
            returns="path, size_bytes, lines",
            handler=_create_report_factory(workspace, max_file_bytes),
            plan_label="Создание текстового отчёта {filename}",
            permission_override=_make_report_permission(workspace),
            category="files",
        ),
        Tool(
            name="create_folder",
            description="Создать папку внутри workspace",
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 180,
                        "description": "Путь папки относительно workspace",
                    }
                },
                "required": ["path"],
                "additionalProperties": False,
            },
            returns="path, absolute_path",
            handler=_create_folder_factory(workspace),
            plan_label="Создание папки {path}",
            category="files",
        ),
    ]
