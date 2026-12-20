"""Сборка приложения: единственное место, где компоненты соединяются.

Ядро не создаёт зависимости само — их передают сюда. Поэтому в тестах
достаточно подменить провайдера, платформенный мост или канал
подтверждений, не меняя логику агента.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .action_log import ActionLogger
from .config import AppConfig
from .confirmations import ConfirmationChannel, DenyAllConfirmation
from .core.agent import AgentCore
from .core.task import TaskManager
from .memory import MemoryManager
from .models.base import ModelProvider, ProviderStatus
from .models.ollama import OllamaProvider
from .permissions import PermissionLevel, PermissionManager, PermissionsConfigError
from .planning.planner import Planner
from .platform_bridge import PlatformBridge
from .tools import ToolContext, ToolExecutor, Workspace, build_context, build_registry
from .tools.registry import ToolRegistry

# Встроенные политики — резерв, если permissions.json отсутствует.
# Основной источник правды — файл; здесь только безопасные значения.
DEFAULT_POLICY_LEVELS: dict[str, str] = {
    "get_time": "allow",
    "get_date": "allow",
    "get_system_info": "allow",
    "get_disk_usage": "allow",
    "list_capabilities": "allow",
    "open_calculator": "allow",
    "open_notepad": "allow",
    "open_paint": "allow",
    "open_explorer": "allow",
    "open_browser": "allow",
    "open_website": "allow",
    "create_report": "allow",
    "create_folder": "allow",
    "schedule_shutdown": "confirm",
    "cancel_shutdown": "allow",
}


@dataclass
class Application:
    config: AppConfig
    logger: ActionLogger
    model: ModelProvider
    permissions: PermissionManager
    workspace: Workspace
    bridge: PlatformBridge
    registry: ToolRegistry
    executor: ToolExecutor
    planner: Planner
    memory: MemoryManager
    tasks: TaskManager
    confirmations: ConfirmationChannel
    context: ToolContext
    agent: AgentCore

    def status(self) -> ProviderStatus:
        try:
            return self.model.health()
        except Exception as exc:  # noqa: BLE001 - статус не должен падать
            return ProviderStatus(available=False, model=self.config.model.model, detail=str(exc))


def load_permissions(config: AppConfig, *, logger: ActionLogger | None = None) -> PermissionManager:
    path = config.permissions_file
    try:
        manager = PermissionManager.from_file(
            path,
            default_level=PermissionLevel.DENY,
            confirmation_ttl=config.agent.confirmation_ttl,
            logger=logger,
        )
    except PermissionsConfigError as exc:
        if logger is not None:
            logger.event("permissions.fallback", reason=str(exc))
        from .permissions import Policy

        manager = PermissionManager(
            {
                name: Policy(level=PermissionLevel.parse(level))
                for name, level in DEFAULT_POLICY_LEVELS.items()
            },
            default_level=PermissionLevel.DENY,
            confirmation_ttl=config.agent.confirmation_ttl,
            logger=logger,
        )
    return manager


def build_application(
    config: AppConfig | None = None,
    *,
    model: ModelProvider | None = None,
    bridge: PlatformBridge | None = None,
    confirmations: ConfirmationChannel | None = None,
    logger: ActionLogger | None = None,
    registry: ToolRegistry | None = None,
    permissions: PermissionManager | None = None,
    on_plan: Callable[[Any], None] | None = None,
    on_step: Callable[[Any], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Application:
    config = config or AppConfig.load()
    logger = (
        logger
        if logger is not None
        else ActionLogger(config.log_file, echo=config.logging.echo, stream=sys.stderr)
    )

    model = model or OllamaProvider(
        base_url=config.model.base_url,
        model=config.model.model,
        connect_timeout=config.model.connect_timeout,
        request_timeout=config.model.request_timeout,
        temperature=config.model.temperature,
        num_ctx=config.model.context_tokens,
        max_tokens=config.model.max_response_tokens,
        keep_alive=config.model.keep_alive,
        health_cache_seconds=config.model.health_cache_seconds,
    )

    bridge = bridge or PlatformBridge()
    workspace = Workspace(config.workspace)
    permissions = permissions or load_permissions(config, logger=logger)

    tool_registry = registry or build_registry(config, workspace, bridge)
    _warn_missing_policies(tool_registry, permissions, logger)

    context = build_context(config, workspace, bridge, registry=tool_registry)
    executor = ToolExecutor(
        tool_registry,
        permissions,
        default_timeout=config.agent.operation_timeout,
        logger=logger,
    )
    planner = Planner(
        model,
        tool_registry,
        max_steps=config.agent.max_steps,
        logger=logger,
        max_response_tokens=config.model.max_response_tokens,
    )
    memory = MemoryManager(
        max_messages=config.memory.max_messages,
        max_chars=config.memory.max_chars,
        token_budget=config.model.history_tokens,
    )
    tasks = TaskManager(
        max_steps=config.agent.max_steps,
        task_timeout=config.agent.task_timeout,
        logger=logger,
    )
    confirmations = confirmations or DenyAllConfirmation()

    agent = AgentCore(
        config=config,
        registry=tool_registry,
        executor=executor,
        permissions=permissions,
        planner=planner,
        memory=memory,
        confirmations=confirmations,
        tasks=tasks,
        logger=logger,
        tool_context=context,
        on_plan=on_plan,
        on_step=on_step,
        clock=clock,
    )

    return Application(
        config=config,
        logger=logger,
        model=model,
        permissions=permissions,
        workspace=workspace,
        bridge=bridge,
        registry=tool_registry,
        executor=executor,
        planner=planner,
        memory=memory,
        tasks=tasks,
        confirmations=confirmations,
        context=context,
        agent=agent,
    )


def _warn_missing_policies(registry: ToolRegistry, permissions: PermissionManager, logger: ActionLogger) -> None:
    """Инструменты без явной политики остаются запрещёнными — фиксируем это."""

    explicit = {row["tool"] for row in permissions.snapshot()}
    missing = [name for name in registry.names if name not in explicit]
    if missing:
        logger.event("permissions.missing", tools=missing)


def workspace_root(config: AppConfig) -> Path:
    return Path(config.workspace)
