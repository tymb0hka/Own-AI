"""Журнал действий агента.

Пишет JSON Lines в ``logs/actions.jsonl`` и (по желанию) дублирует события
в консоль. Журнал не должен ломать работу приложения: ошибки записи
подавляются и выводятся однократно как предупреждение.
"""

from __future__ import annotations

import json
import sys
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, TextIO

REDACT_KEYS = {"content", "text", "prompt", "message", "response", "arguments"}
MAX_LOGGED_STRING = 400


@dataclass
class LogRecord:
    event: str
    timestamp: str
    fields: dict[str, Any]

    def to_json(self) -> str:
        return json.dumps(
            {"ts": self.timestamp, "event": self.event, **self.fields}, ensure_ascii=False, default=str
        )


class ActionLogger:
    """Потокобезопасный журнал действий."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        echo: bool = True,
        stream: TextIO | None = None,
        keep: int = 50,
        clock=None,
    ) -> None:
        self.path = Path(path) if path is not None else None
        self.echo = echo
        self._stream = stream
        self._lock = threading.Lock()
        self._buffer: deque[LogRecord] = deque(maxlen=max(1, keep))
        self._file_error_reported = False
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:  # каталог журнала недоступен
                self._report_file_error(exc)

    # ------------------------------------------------------------------
    def event(self, event: str, /, **fields: Any) -> LogRecord:
        timestamp = self._clock().isoformat(timespec="seconds")
        record = LogRecord(event=event, timestamp=timestamp, fields=_sanitize(fields))
        with self._lock:
            self._buffer.append(record)
            self._write(record)
            if self.echo:
                self._echo(record)
        return record

    # удобные обёртки ---------------------------------------------------
    def task_started(self, task_id: str, text: str) -> None:
        self.event("task.started", task_id=task_id, text=_clip(text))

    def task_finished(self, task_id: str, state: str, steps_done: int) -> None:
        self.event("task.finished", task_id=task_id, state=state, steps_done=steps_done)

    def tool_result(
        self, tool: str, ok: bool, duration: float, *, error: str | None = None, args: Any = None
    ) -> None:
        self.event(
            "tool.result",
            tool=tool,
            ok=ok,
            duration=round(duration, 3),
            error=error,
            arguments=_clip(repr(args)) if args is not None else None,
        )

    def permission(self, tool: str, level: str, granted: bool | None, signature: str) -> None:
        self.event(
            "permission", tool=tool, level=level, granted=granted, signature=signature[:16]
        )

    def model_call(self, mode: str, ok: bool, duration: float, detail: str | None = None) -> None:
        self.event("model.call", mode=mode, ok=ok, duration=round(duration, 3), detail=detail)

    def security(self, code: str, **fields: Any) -> None:
        self.event("security", code=code, **fields)

    # ------------------------------------------------------------------
    def recent(self, limit: int = 20) -> list[LogRecord]:
        with self._lock:
            return list(self._buffer)[-limit:]

    def close(self) -> None:
        return None

    # ------------------------------------------------------------------
    def _write(self, record: LogRecord) -> None:
        if self.path is None:
            return
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(record.to_json() + "\n")
        except OSError as exc:
            self._report_file_error(exc)

    def _echo(self, record: LogRecord) -> None:
        if self._stream is None:
            return
        try:
            self._stream.write(f"[{record.event}] {record.to_json()}\n")
            self._stream.flush()
        except (OSError, ValueError):
            pass

    def _report_file_error(self, exc: OSError) -> None:
        if not self._file_error_reported:
            self._file_error_reported = True
            print(f"Предупреждение: журнал действий недоступен ({exc}).", file=sys.stderr)


def _sanitize(fields: Iterable[Any] | dict[str, Any]) -> dict[str, Any]:
    items = fields.items() if isinstance(fields, dict) else fields
    result: dict[str, Any] = {}
    for key, value in items:
        if isinstance(value, str):
            result[key] = _clip(value) if key in REDACT_KEYS else value[:MAX_LOGGED_STRING * 2]
        elif isinstance(value, (int, float, bool)) or value is None:
            result[key] = value
        else:
            result[key] = _clip(repr(value))
    return result


def _clip(text: str, limit: int = MAX_LOGGED_STRING) -> str:
    text = text.replace("\n", " ⏎ ")
    return text if len(text) <= limit else text[: limit - 1] + "…"
