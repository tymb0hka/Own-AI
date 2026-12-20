"""Конфигурация приложения.

Настройки читаются из ``config.json`` в корне проекта. Отсутствующий файл
не является ошибкой — используются значения по умолчанию. Любое значение
проверяется на тип и допустимый диапазон, чтобы ошибка в конфиге не
приводила к неожиданному поведению агента.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

MAX_STEPS_HARD_LIMIT = 8
MAX_RETRIES_HARD_LIMIT = 2
MIN_SHUTDOWN_DELAY = 60
MAX_SHUTDOWN_DELAY = 24 * 60 * 60


class ConfigError(Exception):
    """Некорректная конфигурация приложения."""


@dataclass(frozen=True)
class ModelConfig:
    provider: str = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "jarvis:latest"
    connect_timeout: float = 5.0
    request_timeout: float = 120.0
    temperature: float = 0.2
    context_tokens: int = 4096
    max_response_tokens: int = 900
    keep_alive: str = "10m"
    history_tokens: int = 1100
    health_cache_seconds: float = 15.0


@dataclass(frozen=True)
class AgentConfig:
    max_steps: int = MAX_STEPS_HARD_LIMIT
    max_step_retries: int = MAX_RETRIES_HARD_LIMIT
    max_replans: int = 1
    operation_timeout: float = 30.0
    task_timeout: float = 300.0
    confirmation_ttl: float = 120.0
    summary_mode: str = "local"  # "local" | "llm"
    max_report_chars: int = 20000


@dataclass(frozen=True)
class MemoryConfig:
    max_messages: int = 20
    max_chars: int = 6000
    persist: bool = False


@dataclass(frozen=True)
class LoggingConfig:
    level: str = "INFO"
    file: str = "logs/actions.jsonl"
    echo: bool = True


@dataclass(frozen=True)
class UIConfig:
    language: str = "ru"
    user_name: str = "Дмитрий"
    show_plan: bool = True


@dataclass(frozen=True)
class WorkspaceConfig:
    dirname: str = "workspace"
    max_file_bytes: int = 200_000


@dataclass(frozen=True)
class AppConfig:
    root: Path
    workspace: Path
    permissions_file: Path
    model: ModelConfig = field(default_factory=ModelConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    workspace_cfg: WorkspaceConfig = field(default_factory=WorkspaceConfig)
    sites: Mapping[str, str] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # Загрузка
    # ------------------------------------------------------------------
    @classmethod
    def load(
        cls,
        *,
        root: Path | str | None = None,
        config_path: Path | str | None = None,
        data: Mapping[str, Any] | None = None,
        strict_file: bool = False,
    ) -> "AppConfig":
        """Создаёт конфигурацию.

        ``data`` имеет приоритет над файлом. ``strict_file=True`` включает
        ошибку при отсутствии указанного файла (используется в тестах).
        """

        project_root = Path(root) if root is not None else default_root()
        project_root = project_root.resolve()

        raw: dict[str, Any] = {}
        path = Path(config_path) if config_path is not None else project_root / "config.json"
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigError(f"Не удалось прочитать {path.name}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise ConfigError("Корневой элемент config.json должен быть объектом")
            raw = loaded
        elif strict_file:
            raise ConfigError(f"Файл конфигурации не найден: {path}")

        if data:
            raw = _deep_merge(raw, dict(data))

        permissions_rel = _get_str(raw, "_files", "permissions", "permissions.json")
        workspace_rel = _get_str(raw, "workspace", "dirname", "workspace")

        model_cfg = ModelConfig(
            provider=_get_str(raw, "model", "provider", ModelConfig.provider),
            base_url=_get_str(raw, "model", "base_url", ModelConfig.base_url).rstrip("/"),
            model=_get_str(raw, "model", "model", ModelConfig.model),
            connect_timeout=_get_num(raw, "model", "connect_timeout", ModelConfig.connect_timeout, low=0.5, high=60),
            request_timeout=_get_num(raw, "model", "request_timeout", ModelConfig.request_timeout, low=5, high=900),
            temperature=_get_num(raw, "model", "temperature", ModelConfig.temperature, low=0.0, high=2.0),
            context_tokens=_get_int(raw, "model", "context_tokens", ModelConfig.context_tokens, low=512, high=131072),
            max_response_tokens=_get_int(
                raw, "model", "max_response_tokens", ModelConfig.max_response_tokens, low=64, high=8192
            ),
            keep_alive=_get_str(raw, "model", "keep_alive", ModelConfig.keep_alive),
            history_tokens=_get_int(raw, "model", "history_tokens", ModelConfig.history_tokens, low=0, high=32768),
            health_cache_seconds=_get_num(
                raw, "model", "health_cache_seconds", ModelConfig.health_cache_seconds, low=0, high=600
            ),
        )

        agent_cfg = AgentConfig(
            max_steps=min(
                MAX_STEPS_HARD_LIMIT,
                _get_int(raw, "agent", "max_steps", AgentConfig.max_steps, low=1, high=MAX_STEPS_HARD_LIMIT),
            ),
            max_step_retries=min(
                MAX_RETRIES_HARD_LIMIT,
                _get_int(
                    raw, "agent", "max_step_retries", AgentConfig.max_step_retries, low=0, high=MAX_RETRIES_HARD_LIMIT
                ),
            ),
            max_replans=_get_int(raw, "agent", "max_replans", AgentConfig.max_replans, low=0, high=3),
            operation_timeout=_get_num(
                raw, "agent", "operation_timeout", AgentConfig.operation_timeout, low=1, high=600
            ),
            task_timeout=_get_num(raw, "agent", "task_timeout", AgentConfig.task_timeout, low=5, high=3600),
            confirmation_ttl=_get_num(
                raw, "agent", "confirmation_ttl", AgentConfig.confirmation_ttl, low=1, high=3600
            ),
            summary_mode=_get_str(raw, "agent", "summary_mode", AgentConfig.summary_mode),
            max_report_chars=_get_int(
                raw, "agent", "max_report_chars", AgentConfig.max_report_chars, low=100, high=2_000_000
            ),
        )
        if agent_cfg.summary_mode not in {"local", "llm"}:
            raise ConfigError("agent.summary_mode должен быть 'local' или 'llm'")

        memory_cfg = MemoryConfig(
            max_messages=_get_int(raw, "memory", "max_messages", MemoryConfig.max_messages, low=2, high=500),
            max_chars=_get_int(raw, "memory", "max_chars", MemoryConfig.max_chars, low=200, high=1_000_000),
            persist=bool(raw.get("memory", {}).get("persist", MemoryConfig.persist)),
        )

        logging_cfg = LoggingConfig(
            level=_get_str(raw, "logging", "level", LoggingConfig.level).upper(),
            file=_get_str(raw, "logging", "file", LoggingConfig.file),
            echo=bool(raw.get("logging", {}).get("echo", LoggingConfig.echo)),
        )
        if logging_cfg.level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ConfigError("logging.level: допустимо DEBUG, INFO, WARNING, ERROR")

        ui_cfg = UIConfig(
            language=_get_str(raw, "ui", "language", UIConfig.language),
            user_name=_get_str(raw, "ui", "user_name", UIConfig.user_name),
            show_plan=bool(raw.get("ui", {}).get("show_plan", UIConfig.show_plan)),
        )

        ws_cfg = WorkspaceConfig(
            dirname=workspace_rel,
            max_file_bytes=_get_int(
                raw, "workspace", "max_file_bytes", WorkspaceConfig.max_file_bytes, low=1000, high=5_000_000
            ),
        )

        sites = _parse_sites(raw.get("sites"))

        workspace_path = _resolve_inside(project_root, workspace_rel, "workspace.dirname")
        permissions_path = _resolve_inside(project_root, permissions_rel, "_files.permissions")

        return cls(
            root=project_root,
            workspace=workspace_path,
            permissions_file=permissions_path,
            model=model_cfg,
            agent=agent_cfg,
            memory=memory_cfg,
            logging=logging_cfg,
            ui=ui_cfg,
            workspace_cfg=ws_cfg,
            sites=sites,
        )

    @property
    def log_file(self) -> Path:
        path = Path(self.logging.file)
        return path if path.is_absolute() else self.root / path


def default_root() -> Path:
    """Корень проекта — каталог, содержащий пакет ``jarvis``."""

    return Path(__file__).resolve().parent.parent


# ----------------------------------------------------------------------
# Вспомогательные функции
# ----------------------------------------------------------------------
def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _section(raw: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    section = raw.get(name, {})
    if section is None:
        return {}
    if not isinstance(section, Mapping):
        raise ConfigError(f"Секция '{name}' в config.json должна быть объектом")
    return section


def _get_str(raw: Mapping[str, Any], section: str, key: str, default: str) -> str:
    value = _section(raw, section).get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{section}.{key} должен быть непустой строкой")
    return value.strip()


def _get_num(
    raw: Mapping[str, Any], section: str, key: str, default: float, *, low: float, high: float
) -> float:
    value = _section(raw, section).get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{section}.{key} должен быть числом")
    value = float(value)
    if not low <= value <= high:
        raise ConfigError(f"{section}.{key} должно быть в диапазоне {low}..{high}")
    return value


def _get_int(raw: Mapping[str, Any], section: str, key: str, default: int, *, low: int, high: int) -> int:
    value = _section(raw, section).get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{section}.{key} должен быть целым числом")
    if not low <= value <= high:
        raise ConfigError(f"{section}.{key} должно быть в диапазоне {low}..{high}")
    return value


def _resolve_inside(root: Path, relative: str, field_name: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute():
        # Абсолютный путь допускается только внутри корня проекта.
        resolved = candidate.resolve()
    else:
        resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ConfigError(f"{field_name} должен находиться внутри проекта: {relative}") from exc
    return resolved


def _parse_sites(raw: Any) -> dict[str, str]:
    default = {
        "youtube": "https://www.youtube.com",
        "google": "https://www.google.com",
        "yandex": "https://yandex.ru",
        "wikipedia": "https://ru.wikipedia.org",
    }
    if raw is None:
        return default
    if not isinstance(raw, Mapping):
        raise ConfigError("Секция 'sites' должна быть объектом")
    sites: dict[str, str] = {}
    for name, url in raw.items():
        if not isinstance(name, str) or not name.strip():
            raise ConfigError("sites: имя сайта должно быть непустой строкой")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise ConfigError(f"sites.{name}: ожидается http(s)-адрес")
        sites[name.strip().lower()] = url.strip()
    return sites or default
