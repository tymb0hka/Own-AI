"""Тесты таймера выключения — без реального выключения компьютера."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.power import ShutdownController, ShutdownError
from jarvis.tools import Workspace, build_context, build_registry
from tests.helpers import PROJECT_ROOT, RecordingBridge, make_app_files, make_config


class ShutdownControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root)
        self.bridge = RecordingBridge(app_files=make_app_files(self.root))
        self.controller = ShutdownController(self.bridge)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_minimum_delay(self) -> None:
        with self.assertRaises(ShutdownError):
            self.controller.schedule(30)
        with self.assertRaises(ShutdownError):
            self.controller.schedule(59)
        self.assertEqual(self.bridge.commands, [])

    def test_maximum_delay(self) -> None:
        with self.assertRaises(ShutdownError):
            self.controller.schedule(24 * 60 * 60 + 1)

    def test_schedule_command_has_no_force_flag(self) -> None:
        outcome = self.controller.schedule(300)
        self.assertTrue(outcome.ok)
        self.assertEqual(self.bridge.commands, [["shutdown", "/s", "/t", "300"]])
        self.assertNotIn("/f", self.bridge.commands[0])
        self.assertTrue(self.controller.scheduled)

    def test_cancel(self) -> None:
        self.controller.schedule(600)
        outcome = self.controller.cancel()
        self.assertTrue(outcome.ok)
        self.assertEqual(self.bridge.commands[-1], ["shutdown", "/a"])
        self.assertFalse(self.controller.scheduled)

    def test_system_error_is_not_success(self) -> None:
        bridge = RecordingBridge(app_files=make_app_files(self.root), run_ok=False, run_error="нет прав")
        controller = ShutdownController(bridge)
        with self.assertRaises(ShutdownError):
            controller.schedule(120)
        self.assertFalse(controller.scheduled)

    def test_absolute_shutdown_path_is_used(self) -> None:
        system_root = self.root / "FakeWindows"
        exe = system_root / "System32" / "shutdown.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        bridge = RecordingBridge(app_files=make_app_files(self.root), platform_name="nt")
        bridge._environ = {"SystemRoot": str(system_root)}
        controller = ShutdownController(bridge)
        controller.schedule(120)
        self.assertEqual(controller.program, str(exe))
        self.assertEqual(bridge.commands[0], [str(exe), "/s", "/t", "120"])
        self.assertNotIn("/f", bridge.commands[0])

    def test_non_windows_platform(self) -> None:
        bridge = RecordingBridge(app_files=make_app_files(self.root), platform_name="posix")
        controller = ShutdownController(bridge)
        with self.assertRaises(ShutdownError):
            controller.schedule(120)
        self.assertEqual(bridge.commands, [])


class ShutdownToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root)
        self.bridge = RecordingBridge(app_files=make_app_files(self.root))
        self.workspace = Workspace(self.config.workspace)
        self.workspace.ensure()
        self.registry = build_registry(self.config, self.workspace, self.bridge)
        from jarvis.permissions import PermissionManager
        from jarvis.tools import ToolExecutor

        self.permissions = PermissionManager.from_file(
            PROJECT_ROOT / "permissions.json", confirmation_ttl=30
        )
        self.executor = ToolExecutor(self.registry, self.permissions, default_timeout=5)
        self.context = build_context(self.config, self.workspace, self.bridge, registry=self.registry)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tool_respects_minimum(self) -> None:
        result = self.executor.execute("schedule_shutdown", {"seconds": 10}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_arguments")
        self.assertEqual(self.bridge.commands, [])

    def test_tool_requires_confirmation(self) -> None:
        result = self.executor.execute("schedule_shutdown", {"seconds": 120}, self.context)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "permission_denied")
        self.assertEqual(self.bridge.commands, [])

    def test_tool_after_confirmation(self) -> None:
        decision = self.permissions.evaluate("schedule_shutdown", {"seconds": 120})
        self.assertTrue(decision.explicit_ack)
        self.permissions.grant(decision.signature)
        result = self.executor.execute("schedule_shutdown", {"seconds": 120, }, self.context)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.bridge.commands, [["shutdown", "/s", "/t", "120"]])
        self.assertIn("120", result.message)

    def test_cancel_is_allowed(self) -> None:
        result = self.executor.execute("cancel_shutdown", {}, self.context)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.bridge.commands, [["shutdown", "/a"]])


if __name__ == "__main__":
    unittest.main()
