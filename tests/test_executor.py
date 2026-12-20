"""Тесты исполнителя инструментов: разрешения, таймауты, ошибки."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from jarvis.permissions import PermissionLevel, PermissionManager, Policy
from jarvis.tools import Tool, ToolContext, ToolExecutor, ToolFailure, ToolRegistry, ToolResult, Workspace
from jarvis.tools import build_context
from tests.helpers import RecordingBridge, make_app_files, make_config

CUSTOM_POLICIES = {
    "get_time": Policy(PermissionLevel.ALLOW),
    "schedule_shutdown": Policy(PermissionLevel.CONFIRM, explicit_ack=True),
    "forbidden": Policy(PermissionLevel.DENY, reason="запрещено"),
    "slow": Policy(PermissionLevel.ALLOW),
    "broken": Policy(PermissionLevel.ALLOW),
    "flaky": Policy(PermissionLevel.ALLOW),
    "irreversible": Policy(PermissionLevel.ALLOW),
    "allowed": Policy(PermissionLevel.ALLOW),
    "unsafe": Policy(PermissionLevel.ALLOW),
}


def no_args(**extra) -> dict:
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    return schema


class ExecutorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root)
        self.workspace = Workspace(self.config.workspace)
        self.workspace.ensure()
        self.bridge = RecordingBridge(app_files=make_app_files(self.root))
        self.permissions = PermissionManager(
            CUSTOM_POLICIES, default_level=PermissionLevel.DENY, confirmation_ttl=30
        )
        self.registry = ToolRegistry()
        self.calls = 0
        from jarvis.tools.power_tools import power_tools

        self.registry.register_all(power_tools())
        self._register_custom_tools()
        self.executor = ToolExecutor(self.registry, self.permissions, default_timeout=2)
        self.context = build_context(self.config, self.workspace, self.bridge, registry=self.registry)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _register_custom_tools(self) -> None:
        def forbidden(args, ctx):
            self.calls += 1
            return ToolResult.success("не должно выполниться")

        def slow(args, ctx):
            time.sleep(0.5)
            return ToolResult.success("медленно")

        def broken(args, ctx):
            raise RuntimeError("поломка")

        def unsafe_result(args, ctx):
            raise ToolFailure("честная ошибка", code="failed")

        def allowed(args, ctx):
            self.calls += 1
            return ToolResult.success("ок", value=42)

        def irreversible(args, ctx):
            self.calls += 1
            raise ToolFailure("не удалось", code="failed")

        self.registry.register_all(
            [
                Tool("forbidden", "запрещённый", no_args(), "", forbidden, "Запрещено"),
                Tool("slow", "медленный", no_args(), "", slow, "Медленно"),
                Tool("broken", "падающий", no_args(), "", broken, "Падение"),
                Tool("unsafe", "ошибка", no_args(), "", unsafe_result, "Ошибка"),
                Tool("allowed", "разрешённый", no_args(), "", allowed, "Разрешено"),
                Tool("irreversible", "необратимый", no_args(), "", irreversible, "Необратимо", irreversible=True),
            ]
        )

    # ------------------------------------------------------------------
    def test_allow_executes(self) -> None:
        result = self.executor.execute("allowed", {}, self.context)
        self.assertTrue(result.ok)
        self.assertEqual(result.data["value"], 42)
        self.assertEqual(result.permission, "allow")

    def test_unknown_tool(self) -> None:
        result = self.executor.execute("nope", {}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "unknown_tool")
        self.assertIn("недоступен", result.message)

    def test_invalid_arguments(self) -> None:
        result = self.executor.execute("allowed", {"extra": 1}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_arguments")
        self.assertEqual(result.permission, "invalid")

    def test_deny_blocks_execution(self) -> None:
        result = self.executor.execute("forbidden", {}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "permission_denied")
        self.assertIn("запрещено", result.message)
        self.assertEqual(self.calls, 0)

    def test_tool_cannot_raise_its_own_permission(self) -> None:
        # инструмент просит allow, но политика DENY — побеждает политика
        tool = self.registry.require("forbidden")
        object.__setattr__(tool, "permission_override", lambda args: PermissionLevel.ALLOW)
        result = self.executor.execute("forbidden", {}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(self.calls, 0)

    def test_confirm_requires_grant(self) -> None:
        result = self.executor.execute("schedule_shutdown", {"seconds": 120}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "permission_denied")

    def test_confirm_consumes_single_grant(self) -> None:
        decision = self.permissions.evaluate("schedule_shutdown", {"seconds": 120})
        self.permissions.grant(decision.signature)
        first = self.executor.execute("schedule_shutdown", {"seconds": 120}, self.context)
        second = self.executor.execute("schedule_shutdown", {"seconds": 120}, self.context)
        self.assertTrue(first.ok, first.message)
        self.assertFalse(second.ok)
        self.assertEqual(len(self.bridge.commands), 1)

    def test_grant_for_other_parameters_not_usable(self) -> None:
        decision = self.permissions.evaluate("schedule_shutdown", {"seconds": 120})
        self.permissions.grant(decision.signature)
        result = self.executor.execute("schedule_shutdown", {"seconds": 600}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(self.bridge.commands, [])

    def test_timeout(self) -> None:
        result = self.executor.execute("slow", {}, self.context, timeout=0.05)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "timeout")
        self.assertTrue(result.retryable)

    def test_cancellation_before_execution(self) -> None:
        result = self.executor.execute("allowed", {}, self.context, cancel_check=lambda: True)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "cancelled")
        self.assertEqual(self.calls, 0)

    def test_handler_exception(self) -> None:
        result = self.executor.execute("broken", {}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "failed")
        self.assertIn("поломка", result.message)

    def test_tool_failure_message(self) -> None:
        result = self.executor.execute("unsafe", {}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "честная ошибка")
        self.assertTrue(result.retryable)

    def test_irreversible_flag_exposed(self) -> None:
        self.assertTrue(self.registry.require("irreversible").irreversible)
        self.assertFalse(self.registry.require("allowed").irreversible)


if __name__ == "__main__":
    unittest.main()
