"""Провайдер Ollama (``POST /api/chat``).

Используется только стандартная библиотека: ``urllib.request``.
Поддерживаются структурированные ответы через параметр ``format``
(JSON-схема), которые понимает Ollama.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Mapping, Sequence

from .base import (
    ChatMessage,
    ModelBadResponse,
    ModelProvider,
    ModelReply,
    ModelUnavailable,
    ProviderStatus,
)


class OllamaProvider(ModelProvider):
    name = "ollama"

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "jarvis:latest",
        connect_timeout: float = 5.0,
        request_timeout: float = 120.0,
        temperature: float = 0.2,
        num_ctx: int = 4096,
        max_tokens: int = 900,
        keep_alive: str = "10m",
        health_cache_seconds: float = 15.0,
        clock=time.monotonic,
        urlopen=None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.connect_timeout = float(connect_timeout)
        self.request_timeout = float(request_timeout)
        self.temperature = float(temperature)
        self.num_ctx = int(num_ctx)
        self.max_tokens = int(max_tokens)
        self.keep_alive = keep_alive
        self.health_cache_seconds = float(health_cache_seconds)
        self._clock = clock
        self._urlopen = urlopen or urllib.request.urlopen
        self._health_cache: tuple[float, ProviderStatus] | None = None

    # ------------------------------------------------------------------
    def health(self, *, use_cache: bool = True) -> ProviderStatus:
        now = self._clock()
        if use_cache and self._health_cache is not None:
            cached_at, status = self._health_cache
            if now - cached_at < self.health_cache_seconds:
                return status

        status = self._probe()
        self._health_cache = (now, status)
        return status

    def _probe(self) -> ProviderStatus:
        try:
            payload = self._request_json("GET", "/api/tags", timeout=self.connect_timeout)
        except ModelUnavailable as exc:
            return ProviderStatus(available=False, model=self.model, detail=str(exc))
        except ModelBadResponse as exc:
            return ProviderStatus(available=False, model=self.model, detail=str(exc))

        models = payload.get("models")
        names: tuple[str, ...] = ()
        if isinstance(models, list):
            names = tuple(
                str(item.get("name", "")) for item in models if isinstance(item, Mapping) and item.get("name")
            )
        detail = ""
        if names and self.model not in names:
            detail = "модель не найдена среди загруженных"
        return ProviderStatus(available=True, model=self.model, detail=detail, models=names)

    # ------------------------------------------------------------------
    def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        format_schema: Mapping[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
    ) -> ModelReply:
        if not messages:
            raise ModelBadResponse("пустой список сообщений")

        options: dict[str, Any] = {
            "temperature": self.temperature if temperature is None else float(temperature),
            "num_predict": self.max_tokens if max_tokens is None else int(max_tokens),
            "num_ctx": self.num_ctx,
        }
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [message.to_dict() for message in messages],
            "stream": False,
            "options": options,
            "keep_alive": self.keep_alive,
        }
        if format_schema is not None:
            # Ollama принимает JSON-схему в поле format (structured outputs).
            body["format"] = dict(format_schema)

        started = time.monotonic()
        payload = self._request_json(
            "POST",
            "/api/chat",
            body=body,
            timeout=timeout if timeout is not None else self.request_timeout,
        )
        duration = time.monotonic() - started

        message = payload.get("message")
        if not isinstance(message, Mapping):
            raise ModelBadResponse("ответ Ollama не содержит поля message")
        content = message.get("content")
        if not isinstance(content, str):
            raise ModelBadResponse("ответ Ollama не содержит текста")
        done_reason = payload.get("done_reason")
        return ModelReply(
            content=content.strip(),
            model=str(payload.get("model", self.model)),
            done_reason=str(done_reason) if done_reason else None,
            raw=payload,
            duration=duration,
        )

    # ------------------------------------------------------------------
    def _request_json(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        timeout: float,
    ) -> Mapping[str, Any]:
        url = f"{self.base_url}{path}"
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._urlopen(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = _http_error_detail(exc)
            if path == "/api/chat":
                raise ModelBadResponse(f"Ollama вернула ошибку HTTP {exc.code}: {detail}") from exc
            raise ModelUnavailable(f"Ollama ответила HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            raise ModelUnavailable(f"Ollama недоступна по адресу {self.base_url}: {reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise ModelUnavailable(f"Нет соединения с Ollama: {exc}") from exc

        if not raw:
            raise ModelBadResponse("пустой ответ Ollama")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelBadResponse("Ollama вернула не-JSON ответ") from exc
        if not isinstance(payload, Mapping):
            raise ModelBadResponse("Ollama вернула неожиданную структуру ответа")
        if payload.get("error"):
            raise ModelBadResponse(f"Ollama: {payload['error']}")
        return payload

    def close(self) -> None:  # pragma: no cover
        return None


def _http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read()
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(payload, Mapping) and payload.get("error"):
            return str(payload["error"])[:300]
    except Exception:  # noqa: BLE001 - диагностика не должна падать
        pass
    return exc.reason or "без описания"
