"""Тесты планировщика: JSON, проверки, исправление, недоступность модели."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.models.base import ModelBadResponse
from jarvis.planning.planner import Planner, PlanValidator, extract_json
from jarvis.planning.plan import Plan, PlanFormatError
from jarvis.tools import Workspace, build_registry
from tests.helpers import FakeProvider, RecordingBridge, make_config, make_app_files


class PlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root)
        self.bridge = RecordingBridge(app_files=make_app_files(self.root))
        self.registry = build_registry(
            self.config, Workspace(self.config.workspace), self.bridge
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_planner(self, replies, available: bool = True) -> Planner:
        self.provider = FakeProvider(replies, available=available)
        return Planner(self.provider, self.registry, max_steps=self.config.agent.max_steps)

    # ------------------------------------------------------------------
    def test_fast_path_skips_model(self) -> None:
        planner = self.make_planner([])
        outcome = planner.plan("Который час?")
        self.assertEqual(outcome.kind, "plan")
        self.assertEqual(outcome.source, "fast")
        self.assertEqual(self.provider.calls, [])

    def test_model_plan(self) -> None:
        payload = self.provider_payload(("get_system_info", {}), ("create_report", {"filename": "r.txt"}))
        planner = self.make_planner([payload])
        outcome = planner.plan("Собери характеристики и сохрани отчёт в файл")
        self.assertEqual(outcome.kind, "plan")
        self.assertEqual(outcome.source, "llm")
        self.assertEqual([step.tool for step in outcome.plan.steps], ["get_system_info", "create_report"])
        call = self.provider.calls[0]
        self.assertIsNotNone(call["kwargs"]["format_schema"])
        self.assertIn("get_system_info", call["messages"][0][1])
        self.assertIn("schedule_shutdown", call["messages"][0][1])

    def test_invalid_json_repaired(self) -> None:
        planner = self.make_planner(["это не json", self.provider_payload(("get_time", {}))])
        outcome = planner.plan("Скажи время особым образом, требующим модели")
        self.assertEqual(outcome.kind, "plan")
        self.assertEqual(len(self.provider.calls), 2)
        repair_messages = self.provider.calls[1]["messages"]
        self.assertTrue(any("не соответствует" in text for _role, text in repair_messages))

    def test_invalid_json_twice_fails(self) -> None:
        planner = self.make_planner(["мусор", "тоже мусор"])
        outcome = planner.plan("Сложное поручение без правил")
        self.assertEqual(outcome.kind, "error")
        self.assertEqual(len(self.provider.calls), 2, "должна быть ровно одна попытка исправления")

    def test_unknown_tool_rejected(self) -> None:
        bad = self.provider_payload(("run_shell", {"cmd": "format c:"}))
        planner = self.make_planner([bad, bad])
        outcome = planner.plan("Сделай что-нибудь сложное")
        self.assertEqual(outcome.kind, "error")
        self.assertTrue(any("run_shell" in detail for detail in outcome.details))

    def test_unknown_tool_then_fixed(self) -> None:
        bad = self.provider_payload(("run_shell", {}))
        good = self.provider_payload(("get_time", {}))
        planner = self.make_planner([bad, good])
        outcome = planner.plan("Сложное поручение")
        self.assertEqual(outcome.kind, "plan")

    def test_too_many_steps_rejected(self) -> None:
        payload = self.provider_payload(*[("get_time", {}) for _ in range(9)])
        planner = self.make_planner([payload, self.provider_payload(("get_time", {}))])
        outcome = planner.plan("Трудное поручение")
        self.assertEqual(outcome.kind, "plan")
        self.assertTrue(
            any("не более" in text for _role, text in self.provider.calls[1]["messages"]),
        )

    def test_invalid_arguments_repaired(self) -> None:
        bad = self.provider_payload(("schedule_shutdown", {"seconds": 5}))
        good = self.provider_payload(("schedule_shutdown", {"seconds": 300}))
        planner = self.make_planner([bad, good])
        outcome = planner.plan("Выключи компьютер через пять минут")
        self.assertEqual(outcome.kind, "plan")
        self.assertEqual(outcome.plan.steps[0].arguments["seconds"], 300)

    def test_unknown_argument_rejected(self) -> None:
        bad = self.provider_payload(("get_time", {"timezone": "UTC"}))
        planner = self.make_planner([bad, bad])
        outcome = planner.plan("Сложное поручение про время")
        self.assertEqual(outcome.kind, "error")

    def test_clarification(self) -> None:
        payload = '{"goal": "Отчёт", "steps": [], "clarification": "За какой период нужен отчёт?"}'
        planner = self.make_planner([payload])
        outcome = planner.plan("Сделай отчёт")
        self.assertEqual(outcome.kind, "clarify")
        self.assertIn("За какой период", outcome.message)

    def test_empty_plan_is_chat(self) -> None:
        planner = self.make_planner(['{"goal": "Разговор", "steps": []}'])
        outcome = planner.plan("Расскажи что-нибудь интересное")
        self.assertEqual(outcome.kind, "chat")

    def test_model_unavailable(self) -> None:
        planner = self.make_planner([], available=False)
        outcome = planner.plan("Сложное поручение")
        self.assertEqual(outcome.kind, "unavailable")
        self.assertIn("недоступна", outcome.message.lower())

    def test_model_error_is_reported(self) -> None:
        planner = self.make_planner([ModelBadResponse("битый ответ"), ModelBadResponse("битый ответ")])
        outcome = planner.plan("Сложное поручение")
        self.assertEqual(outcome.kind, "error")

    def test_forward_reference_rejected(self) -> None:
        payload = self.provider_payload(("create_report", {"filename": "a.txt", "content": "{{step_2.x}}"}))
        planner = self.make_planner([payload, payload])
        outcome = planner.plan("Странное поручение")
        self.assertEqual(outcome.kind, "error")

    def test_chat_reply_without_system_profile(self) -> None:
        planner = self.make_planner(["Привет! Я Джарвис."])
        reply = planner.chat_reply("Привет", history=[])
        self.assertEqual(reply, "Привет! Я Джарвис.")
        roles = [role for role, _ in self.provider.calls[0]["messages"]]
        self.assertNotIn("system", roles, "профиль модели для диалога не подменяется")

    def test_summarize_mode(self) -> None:
        planner = self.make_planner(["Отчёт готов."])
        text = planner.summarize("Задание", [{"step": 1, "ok": True}])
        self.assertEqual(text, "Отчёт готов.")
        roles = [role for role, _ in self.provider.calls[0]["messages"]]
        self.assertEqual(roles[0], "system")

    # ------------------------------------------------------------------
    def provider_payload(self, *steps: tuple[str, dict], goal: str = "Задача") -> str:
        import json

        return json.dumps(
            {"goal": goal, "steps": [{"tool": tool, "arguments": args} for tool, args in steps]},
            ensure_ascii=False,
        )


class PlanParsingTests(unittest.TestCase):
    def test_extract_json_from_fence(self) -> None:
        payload = extract_json('```json\n{"goal": "x", "steps": []}\n```')
        self.assertEqual(payload["goal"], "x")

    def test_extract_json_surrounded_by_text(self) -> None:
        payload = extract_json('Вот план: {"goal": "x", "steps": []} — готово')
        self.assertEqual(payload["goal"], "x")

    def test_extract_json_error(self) -> None:
        with self.assertRaises(PlanFormatError):
            extract_json("совсем не json")
        with self.assertRaises(PlanFormatError):
            extract_json("")

    def test_plan_from_payload(self) -> None:
        plan = Plan.from_payload(
            {"goal": "Цель", "steps": [{"tool": "get_time", "arguments": {}}]}, max_steps=8
        )
        self.assertEqual(plan.steps[0].number, 1)
        self.assertEqual(plan.steps[0].tool, "get_time")

    def test_plan_from_payload_errors(self) -> None:
        with self.assertRaises(PlanFormatError):
            Plan.from_payload([])
        with self.assertRaises(PlanFormatError):
            Plan.from_payload({"goal": "", "steps": []})
        with self.assertRaises(PlanFormatError):
            Plan.from_payload({"goal": "x", "steps": [{"arguments": {}}]})
        with self.assertRaises(PlanFormatError):
            Plan.from_payload({"goal": "x", "steps": [{"tool": "a", "arguments": []}]})

    def test_validator_rejects_unknown_tool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = make_config(root)
            registry = build_registry(
                config, Workspace(config.workspace), RecordingBridge(app_files=make_app_files(root))
            )
            validator = PlanValidator(registry)
            plan = Plan.from_payload({"goal": "x", "steps": [{"tool": "hack", "arguments": {}}]})
            result = validator.validate(plan)
            self.assertFalse(result.ok)
            self.assertIn("неизвестный инструмент", result.errors[0])


if __name__ == "__main__":
    unittest.main()
