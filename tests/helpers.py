"""Общие подмены для тестов.

Здесь нет ни одного реального действия: приложения не запускаются,
сайты не открываются, ``shutdown`` не вызывается, Ollama не требуется.
"""

from __future__ import annotations

import json
import shutil
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence
from unittest import mock

from jarvis.action_log import ActionLogger
from jarvis.config import AppConfig
from jarvis.confirmations import ScriptedConfirmation
from jarvis.models.base import (
    ChatMessage,
    ModelError,
    ModelProvider,
    ModelReply,
    ModelUnavailable,
    ProviderStatus,
)
from jarvis.platform_bridge import CommandOutcome, PlatformBridge, ProcessOutcome
from jarvis.runtime import build_application

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXED_NOW = datetime(2026, 12, 20, 14, 30, 5)


# ----------------------------------------------------------------------
# Нейросеть
# ----------------------------------------------------------------------
class FakeProvider(ModelProvider):
    name = "fake"

    def __init__(
        self,
        replies: Iterable[Any] | None = None,
        *,
        available: bool = True,
        model: str = "jarvis:latest",
        detail: str = "",
    ) -> None:
        self.queue: deque[Any] = deque(replies or [])
        self.calls: list[dict[str, Any]] = []
        self.available = available
        self.model = model
        self.detail = detail

    def health(self) -> ProviderStatus:
        if not self.available:
            return ProviderStatus(available=False, model=self.model, detail=self.detail or "нет связи")
        return ProviderStatus(available=True, model=self.model, detail=self.detail)

    def chat(self, messages: Sequence[ChatMessage], **kwargs: Any) -> ModelReply:
        self.calls.append(
            {
                "messages": [(message.role, message.content) for message in messages],
                "kwargs": dict(kwargs),
            }
        )
        if not self.available:
            raise ModelUnavailable("Ollama недоступна")
        if not self.queue:
            raise AssertionError("FakeProvider: не подготовлен ответ на запрос")
        item = self.queue.popleft()
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item(messages, kwargs)
        if isinstance(item, (dict, list)):
            item = json.dumps(item, ensure_ascii=False)
        return ModelReply(content=str(item), model=self.model)

    # ------------------------------------------------------------------
    @property
    def planning_calls(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if call["kwargs"].get("format_schema")]

    def plan_payload(self, *steps: tuple[str, dict], goal: str = "Задача", clarification: str = "") -> str:
        payload: dict[str, Any] = {
            "goal": goal,
            "steps": [{"tool": tool, "arguments": args} for tool, args in steps],
        }
        if clarification:
            payload["clarification"] = clarification
        return json.dumps(payload, ensure_ascii=False)


# ----------------------------------------------------------------------
# Платформа
# ----------------------------------------------------------------------
class RecordingBridge(PlatformBridge):
    """Платформенный мост с записью вызовов вместо реальных действий."""

    def __init__(
        self,
        *,
        app_files: dict[str, Path] | None = None,
        platform_name: str = "nt",
        disk: tuple[int, int, int] = (500 * 1024 ** 3, 200 * 1024 ** 3, 300 * 1024 ** 3),
        now: datetime = FIXED_NOW,
        run_ok: bool = True,
        run_error: str = "",
        list_error_when: bool = False,
    ) -> None:
        self.launched: list[str] = []
        self.opened: list[str] = []
        self.browser_calls: int = 0
        self.commands: list[list[str]] = []
        self.app_files = dict(app_files or {})
        self._run_ok = run_ok
        self._run_error = run_error
        self._disk = disk
        self._fixed_now = now
        self._list_error_when = list_error_when
        super().__init__(
            platform_name=platform_name,
            app_paths=self.app_files,
            popen=self._fake_popen,
            run=self._fake_run,
            opener=self._fake_opener,
            browser_opener=self._fake_browser,
            disk_usage=lambda path: self._disk if not self._list_error_when else (_ for _ in ()).throw(
                PermissionError("нет доступа")
            ),
            list_drives=lambda: ["C:\\", "D:\\"] if platform_name == "nt" else ["/"],
            memory_info=lambda: (16 * 1024 ** 3, 7 * 1024 ** 3),
            cpu_name=lambda: "AMD Ryzen 5 5600X 6-Core Processor",
            now=lambda: self._fixed_now,
            environ={"SystemRoot": r"C:\Windows"},
        )

    def _fake_popen(self, args, **kwargs):
        self.launched.append(args)
        return mock.Mock(pid=4242)

    def _fake_run(self, args, **kwargs):
        self.commands.append(list(args))
        if not self._run_ok:
            return mock.Mock(
                returncode=1, stdout="", stderr=self._run_error or "отказано системой"
            )
        return mock.Mock(returncode=0, stdout="", stderr="")

    def _fake_opener(self, url):
        self.opened.append(url)
        return True

    def _fake_browser(self, url):
        self.browser_calls += 1
        return True


def make_app_files(tmp: Path) -> dict[str, Path]:
    """Реальные (пустые) файлы-заглушки вместо программ Windows."""

    apps = {}
    for key, name in (
        ("calculator", "calc.exe"),
        ("notepad", "notepad.exe"),
        ("paint", "mspaint.exe"),
        ("explorer", "explorer.exe"),
    ):
        path = tmp / "apps" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"MZ")
        apps[key] = path
    return apps


# ----------------------------------------------------------------------
# Проект и приложение
# ----------------------------------------------------------------------
def make_config(tmp: Path, **overrides: Any) -> AppConfig:
    """Конфигурация с настоящим permissions.json и временным workspace."""

    shutil.copy(PROJECT_ROOT / "permissions.json", tmp / "permissions.json")
    data: dict[str, Any] = {
        "logging": {"file": "logs/actions.jsonl", "echo": False},
        "agent": {"operation_timeout": 5.0, "task_timeout": 60.0},
    }
    for section, values in overrides.items():
        if isinstance(values, dict):
            data.setdefault(section, {})
            data[section] = {**data[section], **values}
        else:
            data[section] = values
    return AppConfig.load(root=tmp, data=data)


def make_permissions(tmp: Path, extra: dict[str, str] | None = None) -> "PermissionManager":
    """Политики из настоящего permissions.json (+ дополнительные для тестов)."""

    from jarvis.permissions import PermissionManager

    raw = json.loads((PROJECT_ROOT / "permissions.json").read_text(encoding="utf-8"))
    for name, level in (extra or {}).items():
        raw["policies"][name] = {"level": level}
    return PermissionManager.from_dict(raw, confirmation_ttl=30)


def make_app(
    tmp: Path,
    *,
    replies: Iterable[Any] | None = None,
    answers: list[bool] | None = None,
    available: bool = True,
    bridge: RecordingBridge | None = None,
    plans: list[dict] | None = None,
    steps: list[Any] | None = None,
    extra_policies: dict[str, str] | None = None,
    extra_tools: Iterable[Any] | None = None,
    overrides: dict[str, Any] | None = None,
):
    """Собирает приложение на подменах: без сети и без реальных действий."""

    from jarvis.tools import Workspace, build_registry

    config = make_config(tmp, **(overrides or {}))
    workspace = Workspace(config.workspace)
    workspace.ensure()
    provider = FakeProvider(replies, available=available)
    bridge = bridge or RecordingBridge(app_files=make_app_files(tmp))
    confirmation = ScriptedConfirmation(answers if answers is not None else [True] * 10)
    registry = build_registry(config, workspace, bridge)
    for tool in extra_tools or ():
        registry.register(tool)
    permissions = make_permissions(tmp, extra_policies)
    planned: list[Any] = []
    executed: list[Any] = []
    app = build_application(
        config,
        model=provider,
        bridge=bridge,
        confirmations=confirmation,
        logger=ActionLogger(None, echo=False),
        registry=registry,
        permissions=permissions,
        on_plan=planned.append if plans is not None else None,
        on_step=executed.append if steps is not None else None,
    )
    app.provider = provider  # type: ignore[attr-defined]
    app.confirmation = confirmation  # type: ignore[attr-defined]
    app.planned = planned  # type: ignore[attr-defined]
    app.executed = executed  # type: ignore[attr-defined]
    return app


class FeedIO:
    """Консоль с заранее заданными ответами."""

    def __init__(self, lines: Iterable[str]) -> None:
        self.lines = deque(lines)
        self.out: list[str] = []

    def read(self, prompt: str = "") -> str:
        if not self.lines:
            raise EOFError()
        return self.lines.popleft()

    def write(self, text: str = "") -> None:
        self.out.append(text)

    def joined(self) -> str:
        return "\n".join(self.out)
