"""Инструменты и инфраструктура их выполнения."""

from __future__ import annotations

from ..config import AppConfig
from ..platform_bridge import PlatformBridge
from ..power import ShutdownController
from .base import Tool, ToolContext, ToolFailure, ToolResult
from .executor import ToolExecution, ToolExecutor
from .registry import RegistryError, ToolRegistry
from .system_tools import system_tools
from .workspace import Workspace, WorkspaceError

__all__ = [
    "Tool",
    "ToolContext",
    "ToolExecution",
    "ToolExecutor",
    "ToolFailure",
    "ToolRegistry",
    "ToolResult",
    "RegistryError",
    "Workspace",
    "WorkspaceError",
    "build_registry",
    "build_context",
]


def build_registry(config: AppConfig, workspace: Workspace, bridge: PlatformBridge) -> ToolRegistry:
    """Собирает все инструменты версии 0.1."""

    from .app_tools import app_tools
    from .file_tools import file_tools
    from .power_tools import power_tools

    registry = ToolRegistry()
    registry.register_all(system_tools())
    registry.register_all(app_tools(config))
    registry.register_all(file_tools(workspace, max_file_bytes=config.workspace_cfg.max_file_bytes))
    registry.register_all(power_tools())
    return registry


def build_context(
    config: AppConfig,
    workspace: Workspace,
    bridge: PlatformBridge,
    *,
    started_at: float = 0.0,
    registry: ToolRegistry | None = None,
) -> ToolContext:
    context = ToolContext(
        config=config,
        bridge=bridge,
        workspace=workspace,
        shutdown=ShutdownController(bridge),
        started_at=started_at,
        registry=registry,
    )
    return context
