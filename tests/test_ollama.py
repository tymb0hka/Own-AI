"""Тесты провайдера Ollama (сеть полностью подменена)."""

from __future__ import annotations

import io
import json
import unittest
import urllib.error
from collections import deque
from pathlib import Path

from jarvis.models.base import ChatMessage, ModelBadResponse, ModelUnavailable
from jarvis.models.ollama import OllamaProvider


class FakeResponse:
    def __init__(self, payload) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload, ensure_ascii=False).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> bool:
        return False


class FakeUrlOpen:
    def __init__(self, *responses) -> None:
        self.responses = deque(responses)
        self.requests: list[dict] = []

    def __call__(self, request, timeout=None):
        self.requests.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "body": json.loads(request.data.decode("utf-8")) if request.data else None,
                "headers": dict(request.headers),
                "timeout": timeout,
            }
        )
        item = self.responses.popleft()
        if isinstance(item, BaseException):
            raise item
        return FakeResponse(item)


def make_provider(*responses) -> tuple[OllamaProvider, FakeUrlOpen]:
    opener = FakeUrlOpen(*responses)
    provider = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        model="jarvis:latest",
        num_ctx=4096,
        max_tokens=900,
        health_cache_seconds=0,
        urlopen=opener,
    )
    return provider, opener


class HealthTests(unittest.TestCase):
    def test_health_ok(self) -> None:
        provider, opener = make_provider({"models": [{"name": "jarvis:latest"}, {"name": "qwen3-vl:2b"}]})
        status = provider.health()
        self.assertTrue(status.available)
        self.assertEqual(status.models, ("jarvis:latest", "qwen3-vl:2b"))
        self.assertEqual(opener.requests[0]["url"], "http://127.0.0.1:11434/api/tags")

    def test_health_missing_model(self) -> None:
        provider, _ = make_provider({"models": [{"name": "other:latest"}]})
        status = provider.health()
        self.assertTrue(status.available)
        self.assertIn("не найдена", status.detail)

    def test_health_unavailable(self) -> None:
        provider, _ = make_provider(urllib.error.URLError("Connection refused"))
        status = provider.health()
        self.assertFalse(status.available)
        self.assertIn("недоступна", status.detail)

    def test_health_cached(self) -> None:
        provider, opener = make_provider({"models": []})
        provider.health_cache_seconds = 100
        provider.health()
        provider.health()
        self.assertEqual(len(opener.requests), 1)


class ChatTests(unittest.TestCase):
    def test_chat_payload(self) -> None:
        provider, opener = make_provider(
            {"message": {"role": "assistant", "content": '{"goal": "x", "steps": []}'},
             "done_reason": "stop", "model": "jarvis:latest"}
        )
        schema = {"type": "object", "properties": {"goal": {"type": "string"}}}
        reply = provider.chat(
            [ChatMessage.system("инструкция"), ChatMessage.user("задача")],
            format_schema=schema,
            temperature=0.1,
            max_tokens=500,
        )
        self.assertEqual(reply.content, '{"goal": "x", "steps": []}')
        request = opener.requests[0]
        self.assertEqual(request["url"], "http://127.0.0.1:11434/api/chat")
        self.assertEqual(request["method"], "POST")
        self.assertFalse(request["body"]["stream"])
        self.assertEqual(request["body"]["model"], "jarvis:latest")
        self.assertEqual(request["body"]["format"], schema)
        self.assertEqual(request["body"]["options"]["temperature"], 0.1)
        self.assertEqual(request["body"]["options"]["num_predict"], 500)
        self.assertEqual(request["body"]["options"]["num_ctx"], 4096)
        self.assertEqual(len(request["body"]["messages"]), 2)

    def test_chat_without_schema_has_no_format(self) -> None:
        provider, opener = make_provider({"message": {"content": "привет"}})
        provider.chat([ChatMessage.user("привет")])
        self.assertNotIn("format", opener.requests[0]["body"])

    def test_chat_unavailable(self) -> None:
        provider, _ = make_provider(urllib.error.URLError("refused"))
        with self.assertRaises(ModelUnavailable):
            provider.chat([ChatMessage.user("x")])

    def test_chat_http_error(self) -> None:
        error = urllib.error.HTTPError(
            "http://127.0.0.1:11434/api/chat",
            500,
            "server error",
            hdrs=None,
            fp=io.BytesIO(b'{"error": "model not found"}'),
        )
        provider, _ = make_provider(error)
        with self.assertRaises(ModelBadResponse) as ctx:
            provider.chat([ChatMessage.user("x")])
        self.assertIn("model not found", str(ctx.exception))

    def test_chat_bad_json(self) -> None:
        provider, _ = make_provider({"message": {"content": "ok"}, "error": "boom"})
        with self.assertRaises(ModelBadResponse):
            provider.chat([ChatMessage.user("x")])

    def test_chat_without_message(self) -> None:
        provider, _ = make_provider({"response": "нет поля message"})
        with self.assertRaises(ModelBadResponse):
            provider.chat([ChatMessage.user("x")])

    def test_empty_messages_rejected(self) -> None:
        provider, _ = make_provider()
        with self.assertRaises(ModelBadResponse):
            provider.chat([])


if __name__ == "__main__":
    unittest.main()
