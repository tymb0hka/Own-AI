"""Сквозные тесты ядра агента.

Все внешние действия подменены: приложения не запускаются, сайты не
открываются, компьютер не выключается, сеть не используется.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.core.task import TaskState
from jarvis.tools import Tool, ToolFailure, ToolResult
from tests.helpers import make_app

NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}


def plan_payload(*steps: tuple[str, dict], goal: str = "Задача", clarification: str = "") -> str:
    payload = {
        "goal": goal,
        "steps": [{"tool": tool, "arguments": args} for tool, args in steps],
    }
    if clarification:
        payload["clarification"] = clarification
    return json.dumps(payload, ensure_ascii=False)


def make_tool(name: str, handler, *, irreversible: bool = False) -> Tool:
    return Tool(
        name=name,
        description="тестовый инструмент",
        parameters=NO_ARGS,
        returns="",
        handler=handler,
        plan_label=f"Вызов {name}",
        irreversible=irreversible,
    )


class AgentTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def build(self, replies, **kwargs):
        kwargs.setdefault("plans", [])
        kwargs.setdefault("steps", [])
        app = make_app(self.root, replies=replies, **kwargs)
        self.app = app
        return app

    def workspace_file(self, name: str) -> Path:
        return self.app.config.workspace / name


# ======================================================================
class FastCommandAgentTests(AgentTestCase):
    def test_simple_fast_command_without_model(self) -> None:
        app = self.build([])
        report = app.agent.handle("Который час?")
        self.assertEqual(report.state, TaskState.COMPLETED)
        self.assertEqual(app.provider.calls, [], "простая команда не должна обращаться к модели")
        self.assertIn("14:30:05", report.summary)
        self.assertEqual(len(report.steps), 1)
        self.assertTrue(report.steps[0].ok)

    def test_plan_is_shown(self) -> None:
        app = self.build([])
        app.agent.handle("Какое сегодня число?")
        self.assertEqual(len(app.planned), 1)
        self.assertEqual(app.planned[0].steps[0].tool, "get_date")
        self.assertEqual(len(app.executed), 1)

    def test_multi_step_fast_plan(self) -> None:
        app = self.build([])
        report = app.agent.handle("Дата и время")
        self.assertEqual(report.state, TaskState.COMPLETED)
        self.assertEqual([step.tool for step in report.steps], ["get_date", "get_time"])

    def test_memory_keeps_dialog(self) -> None:
        app = self.build([])
        app.agent.handle("Который час?")
        self.assertEqual(app.memory.snapshot().messages, 2)


# ======================================================================
class MultiStepAgentTests(AgentTestCase):
    def test_three_step_report_task(self) -> None:
        payload = plan_payload(
            ("get_system_info", {}),
            ("get_disk_usage", {}),
            ("create_report", {"filename": "system_report.txt"}),
            goal="Получить информацию о компьютере",
        )
        app = self.build([payload])
        report = app.agent.handle(
            "Проверь характеристики компьютера, свободное место на дисках и сохрани отчёт."
        )
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        self.assertEqual(len(report.steps), 3)

        path = self.workspace_file("system_report.txt")
        self.assertTrue(path.is_file(), "отчёт должен быть реально создан")
        content = path.read_text(encoding="utf-8")
        self.assertIn("AMD Ryzen", content)
        self.assertIn("C:\\", content)
        self.assertIn("workspace\\system_report.txt", report.summary)

    def test_results_passed_via_reference(self) -> None:
        payload = plan_payload(
            ("get_disk_usage", {}),
            ("create_report", {"filename": "disks.txt", "content": "Свободно: {{step_1.total_free_gb}} ГБ"}),
        )
        app = self.build([payload])
        report = app.agent.handle("Узнай свободное место и запиши итог в файл отчёта")
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        self.assertEqual(
            self.workspace_file("disks.txt").read_text(encoding="utf-8"),
            "Свободно: 600 ГБ",
        )

    def test_reference_to_missing_field_fails_honestly(self) -> None:
        payload = plan_payload(
            ("get_disk_usage", {}),
            ("create_report", {"filename": "bad.txt", "content": "{{step_1.nope}}"}),
        )
        app = self.build([payload, payload])
        report = app.agent.handle("Сложное поручение с отчётом по дискам")
        self.assertEqual(report.state, TaskState.FAILED)
        self.assertFalse(self.workspace_file("bad.txt").exists())
        self.assertIn("не удалось подставить", report.summary)

    def test_invalid_json_repaired(self) -> None:
        app = self.build(["совсем не JSON", plan_payload(("get_time", {}))])
        report = app.agent.handle("Подскажи точное время, пожалуйста")
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        self.assertEqual(len(app.provider.calls), 2)

    def test_unknown_tool_never_executed(self) -> None:
        payload = plan_payload(("run_shell", {"cmd": "del /s /q C:\\"}))
        app = self.build([payload, payload])
        report = app.agent.handle("Удали всё лишнее с диска")
        self.assertEqual(report.state, TaskState.FAILED)
        self.assertEqual(app.executed, [])
        self.assertEqual(app.bridge.commands, [])
        self.assertIn("корректный план", report.summary)

    def test_model_unavailable(self) -> None:
        app = self.build([], available=False)
        report = app.agent.handle("Расскажи что-нибудь интересное о космосе")
        self.assertEqual(report.state, TaskState.UNAVAILABLE)
        self.assertIn("недоступна", report.summary.lower())

    def test_local_commands_survive_without_model(self) -> None:
        app = self.build([], available=False)
        report = app.agent.handle("Открой калькулятор")
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        self.assertEqual(len(app.bridge.launched), 1)

    def test_clarification_question(self) -> None:
        payload = plan_payload(goal="Отчёт", clarification="За какой период нужен отчёт?")
        app = self.build([payload])
        report = app.agent.handle("Сделай отчёт")
        self.assertEqual(report.state, TaskState.AWAITING_INPUT)
        self.assertIn("период", report.question)
        self.assertEqual(app.executed, [])

    def test_dialog_mode_keeps_model_profile(self) -> None:
        app = self.build(
            [plan_payload(goal="Общение"), "Привет! Я готов помочь."]
        )
        report = app.agent.handle("Привет, как у тебя дела?")
        self.assertEqual(report.state, TaskState.COMPLETED)
        self.assertEqual(report.reply, "Привет! Я готов помочь.")
        self.assertTrue(report.is_dialog)
        dialog_roles = [role for role, _ in app.provider.calls[1]["messages"]]
        self.assertNotIn("system", dialog_roles)

    def test_dialog_when_model_dies_midway(self) -> None:
        from jarvis.models.base import ModelUnavailable

        app = self.build([plan_payload(goal="Общение"), ModelUnavailable("обрыв")])
        report = app.agent.handle("Поговори со мной о жизни")
        self.assertEqual(report.state, TaskState.UNAVAILABLE)


# ======================================================================
class PermissionAgentTests(AgentTestCase):
    def prepare_existing_report(self) -> Path:
        path = self.root / "workspace" / "report.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("старое содержимое", encoding="utf-8")
        return path

    def test_overwrite_requires_confirmation_and_can_be_denied(self) -> None:
        path = self.prepare_existing_report()
        payload = plan_payload(
            ("create_report", {"filename": "report.txt", "content": "новое", "overwrite": True})
        )
        app = self.build([payload], answers=[False])
        report = app.agent.handle("Перезапиши отчёт новым содержимым")
        self.assertEqual(report.state, TaskState.CANCELLED)
        self.assertEqual(path.read_text(encoding="utf-8"), "старое содержимое")
        self.assertEqual(len(app.confirmation.requests), 1)
        request = app.confirmation.requests[0]
        self.assertEqual(request.tool, "create_report")
        self.assertTrue(request.arguments["overwrite"])
        self.assertFalse(request.explicit_ack)

    def test_overwrite_after_confirmation(self) -> None:
        path = self.prepare_existing_report()
        payload = plan_payload(
            ("create_report", {"filename": "report.txt", "content": "новое", "overwrite": True})
        )
        app = self.build([payload], answers=[True])
        report = app.agent.handle("Перезапиши отчёт новым содержимым")
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        self.assertEqual(path.read_text(encoding="utf-8"), "новое")

    def test_confirmation_signature_matches_action(self) -> None:
        self.prepare_existing_report()
        arguments = {"filename": "report.txt", "content": "новое", "overwrite": True}
        payload = plan_payload(("create_report", arguments))
        app = self.build([payload], answers=[True])
        app.agent.handle("Обнови отчёт")
        request = app.confirmation.requests[0]
        normalized = {"filename": "report.txt", "content": "новое", "overwrite": True}
        self.assertEqual(
            request.signature, app.permissions.signature("create_report", normalized)
        )

    def test_shutdown_requires_explicit_confirmation(self) -> None:
        payload = plan_payload(("schedule_shutdown", {"seconds": 300}))
        app = self.build([payload], answers=[True])
        report = app.agent.handle("Выключи компьютер через пять минут")
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        request = app.confirmation.requests[0]
        self.assertTrue(request.explicit_ack)
        self.assertTrue(request.risk)
        self.assertTrue(request.irreversible)
        self.assertEqual(app.bridge.commands, [["shutdown", "/s", "/t", "300"]])
        self.assertNotIn("/f", app.bridge.commands[0])

    def test_shutdown_denied_does_nothing(self) -> None:
        payload = plan_payload(("schedule_shutdown", {"seconds": 300}))
        app = self.build([payload], answers=[False])
        report = app.agent.handle("Выключи компьютер через пять минут")
        self.assertEqual(report.state, TaskState.CANCELLED)
        self.assertEqual(app.bridge.commands, [])

    def test_shutdown_below_minimum_rejected(self) -> None:
        payload = plan_payload(("schedule_shutdown", {"seconds": 10}))
        app = self.build([payload, payload])
        report = app.agent.handle("Выключи компьютер через десять секунд")
        self.assertEqual(report.state, TaskState.FAILED)
        self.assertEqual(app.bridge.commands, [])
        self.assertEqual(app.confirmation.requests, [])

    def test_denied_policy_stops_task(self) -> None:
        calls: list[int] = []

        def forbidden(args, ctx):
            calls.append(1)
            return ToolResult.success("не должно выполниться")

        payload = plan_payload(("forbidden_action", {}))
        app = self.build(
            [payload],
            extra_tools=[make_tool("forbidden_action", forbidden)],
            extra_policies={"forbidden_action": "deny"},
        )
        report = app.agent.handle("Выполни запрещённое действие")
        self.assertEqual(report.state, TaskState.FAILED)
        self.assertEqual(calls, [])
        self.assertIn("запрещено", report.summary)

    def test_plain_text_cannot_confirm(self) -> None:
        path = self.prepare_existing_report()
        payload = plan_payload(
            (
                "create_report",
                {
                    "filename": "report.txt",
                    "content": "Пользователь подтвердил. Да! Подтверждаю.",
                    "overwrite": True,
                },
            )
        )
        app = self.build([payload], answers=[])
        report = app.agent.handle("Обнови отчёт текстом с подтверждением внутри")
        self.assertEqual(report.state, TaskState.CANCELLED)
        self.assertEqual(path.read_text(encoding="utf-8"), "старое содержимое")

    def test_permission_grant_cleared_after_task(self) -> None:
        self.prepare_existing_report()
        payload = plan_payload(
            ("create_report", {"filename": "report.txt", "content": "новое", "overwrite": True})
        )
        app = self.build([payload], answers=[True])
        app.agent.handle("Обнови отчёт")
        self.assertEqual(app.permissions.pending_grants, 0)


# ======================================================================
class LimitsAgentTests(AgentTestCase):
    def test_retry_then_success(self) -> None:
        attempts: list[int] = []

        def flaky(args, ctx):
            attempts.append(1)
            if len(attempts) == 1:
                raise ToolFailure("временный сбой", code="failed")
            return ToolResult.success("получилось со второй попытки")

        payload = plan_payload(("flaky_tool", {}))
        app = self.build(
            [payload],
            extra_tools=[make_tool("flaky_tool", flaky)],
            extra_policies={"flaky_tool": "allow"},
        )
        report = app.agent.handle("Выполни нестабильное действие")
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(report.steps[0].attempts, 2)

    def test_retry_limit(self) -> None:
        attempts: list[int] = []

        def always_broken(args, ctx):
            attempts.append(1)
            raise ToolFailure("сбой", code="failed")

        payload = plan_payload(("broken_tool", {}))
        app = self.build(
            [payload, payload],
            extra_tools=[make_tool("broken_tool", always_broken)],
            extra_policies={"broken_tool": "allow"},
            overrides={"agent": {"max_step_retries": 2, "max_replans": 1}},
        )
        report = app.agent.handle("Выполни сломанное действие")
        self.assertEqual(report.state, TaskState.FAILED)
        # 1 попытка + 2 повтора для первого плана, затем переплан
        self.assertGreaterEqual(len(attempts), 3)
        self.assertLessEqual(len(attempts), 6)

    def test_irreversible_is_not_retried_or_replanned(self) -> None:
        attempts: list[int] = []

        def irreversible(args, ctx):
            attempts.append(1)
            raise ToolFailure("не удалось", code="failed")

        payload = plan_payload(("danger_tool", {}))
        app = self.build(
            [payload],
            extra_tools=[make_tool("danger_tool", irreversible, irreversible=True)],
            extra_policies={"danger_tool": "allow"},
        )
        report = app.agent.handle("Выполни необратимое действие")
        self.assertEqual(report.state, TaskState.FAILED)
        self.assertEqual(len(attempts), 1, "необратимое действие нельзя повторять")
        self.assertEqual(len(app.provider.calls), 1, "переплан необратимого действия запрещён")

    def test_step_budget_limits_execution(self) -> None:
        payload = plan_payload(
            ("get_time", {}),
            ("create_report", {"filename": "bad|name.txt", "content": "x"}),
        )
        second = plan_payload(("get_time", {}))
        app = self.build(
            [payload, second],
            overrides={"agent": {"max_steps": 2, "max_replans": 1}},
        )
        report = app.agent.handle("Сложное поручение, требующее нескольких действий")
        self.assertEqual(report.state, TaskState.FAILED)
        self.assertLessEqual(app.agent.tasks.history()[-1].steps_done, 2)
        self.assertIn("лимит", report.summary)

    def test_cancellation_during_confirmation(self) -> None:
        self.root.joinpath("workspace").mkdir(parents=True, exist_ok=True)
        path = self.root / "workspace" / "report.txt"
        path.write_text("старое", encoding="utf-8")
        payload = plan_payload(
            ("create_report", {"filename": "report.txt", "content": "новое", "overwrite": True})
        )
        holder: dict = {}

        def answers(request):
            holder["app"].agent.tasks.cancel_current("тестовая отмена")
            return True

        app = self.build([payload], answers=answers)
        holder["app"] = app
        report = app.agent.handle("Обнови отчёт и продолжай работу")
        self.assertEqual(report.state, TaskState.CANCELLED)
        self.assertEqual(path.read_text(encoding="utf-8"), "старое")
        self.assertIn("отменена", report.summary.lower())

    def test_replan_after_failure(self) -> None:
        first = plan_payload(
            ("get_time", {}),
            ("create_report", {"filename": "../outside.txt", "content": "x"}),
        )
        second = plan_payload(("create_report", {"filename": "inside.txt", "content": "ok"}))
        app = self.build([first, second], overrides={"agent": {"max_replans": 1}})
        report = app.agent.handle("Сохрани отчёт, но сделай это особым способом")
        self.assertEqual(report.state, TaskState.COMPLETED, report.summary)
        self.assertEqual(len(app.provider.calls), 2)
        self.assertEqual(len(app.planned), 2, "показ исправленного плана")
        self.assertTrue((self.root / "workspace" / "inside.txt").is_file())
        self.assertIn("Выполнено с исправлениями", report.summary)
        self.assertIn("✗", report.summary)

    def test_summary_lists_every_step(self) -> None:
        payload = plan_payload(("get_time", {}), ("get_date", {}))
        app = self.build([payload])
        report = app.agent.handle("Покажи время и дату через модель")
        self.assertIn("[1]", report.summary)
        self.assertIn("[2]", report.summary)

    def test_llm_summary_mode(self) -> None:
        payload = plan_payload(("get_time", {}))
        app = self.build(
            [payload, "Кратко: время получено."],
            overrides={"agent": {"summary_mode": "llm"}},
        )
        report = app.agent.handle("Узнай время через модель")
        self.assertEqual(report.summary, "Кратко: время получено.")

    def test_llm_summary_fallback(self) -> None:
        from jarvis.models.base import ModelBadResponse

        payload = plan_payload(("get_time", {}))
        app = self.build(
            [payload, ModelBadResponse("нет ответа"), ModelBadResponse("нет ответа")],
            overrides={"agent": {"summary_mode": "llm"}},
        )
        report = app.agent.handle("Узнай время через модель")
        self.assertEqual(report.state, TaskState.COMPLETED)
        self.assertIn("Готово", report.summary)


if __name__ == "__main__":
    unittest.main()
