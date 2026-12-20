"""Тесты инструментов v0.1 (все внешние действия подменены)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.permissions import PermissionManager
from jarvis.tools import ToolContext, ToolExecutor, Workspace, build_context, build_registry
from tests.helpers import (
    PROJECT_ROOT,
    RecordingBridge,
    make_app_files,
    make_config,
)


class ToolTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root)
        self.bridge = RecordingBridge(app_files=make_app_files(self.root))
        self.workspace = Workspace(self.config.workspace)
        self.workspace.ensure()
        self.registry = build_registry(self.config, self.workspace, self.bridge)
        self.permissions = PermissionManager.from_file(
            PROJECT_ROOT / "permissions.json", confirmation_ttl=30
        )
        self.executor = ToolExecutor(self.registry, self.permissions, default_timeout=5)
        self.context = build_context(self.config, self.workspace, self.bridge, registry=self.registry)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_tool(self, name: str, **arguments):
        return self.executor.execute(name, arguments, self.context)


class InfoToolTests(ToolTestCase):
    def test_time(self) -> None:
        result = self.run_tool("get_time")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["time"], "14:30:05")
        self.assertIn("14:30:05", result.message)

    def test_date(self) -> None:
        result = self.run_tool("get_date")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["iso_date"], "2026-12-20")
        self.assertEqual(result.data["date"], "20.12.2026")
        self.assertIn(result.data["weekday"], result.message)

    def test_system_info(self) -> None:
        result = self.run_tool("get_system_info")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["ram_total_gb"], 16.0)
        self.assertEqual(result.data["ram_free_gb"], 7.0)
        self.assertIn("AMD Ryzen", result.data["processor"])
        self.assertIn("AMD Ryzen", result.message)

    def test_disk_usage(self) -> None:
        result = self.run_tool("get_disk_usage")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(result.data["drives"]), 2)
        self.assertEqual(result.data["total_free_gb"], 600.0)
        self.assertEqual(result.data["drives"][0]["free_percent"], 60.0)
        self.assertIn("C:\\", result.message)

    def test_disk_usage_failure_is_honest(self) -> None:
        self.bridge._disk_usage = lambda path: (_ for _ in ()).throw(PermissionError("нет доступа"))
        result = self.run_tool("get_disk_usage")
        self.assertFalse(result.ok)
        self.assertIn("не удалось", result.message)

    def test_capabilities(self) -> None:
        result = self.run_tool("list_capabilities")
        self.assertTrue(result.ok)
        self.assertEqual(result.data["count"], 15)
        self.assertIn("get_time", result.data["tools"])
        self.assertIn("schedule_shutdown", result.data["tools"])
        self.assertIn("info", result.data["categories"])


class ApplicationToolTests(ToolTestCase):
    def test_launch_apps_with_trusted_path(self) -> None:
        cases = {
            "open_calculator": "calculator",
            "open_notepad": "notepad",
            "open_paint": "paint",
            "open_explorer": "explorer",
        }
        for tool, key in cases.items():
            with self.subTest(tool=tool):
                result = self.run_tool(tool)
                self.assertTrue(result.ok, result.message)
                self.assertEqual(self.bridge.launched[-1], [str(self.bridge.app_files[key])])

    def test_missing_program_reports_failure(self) -> None:
        self.bridge.app_files["calculator"].unlink()
        result = self.run_tool("open_calculator")
        self.assertFalse(result.ok)
        self.assertIn("не найдена", result.message)
        self.assertEqual(self.bridge.launched, [])

    def test_non_windows_platform_is_reported(self) -> None:
        bridge = RecordingBridge(app_files=make_app_files(self.root), platform_name="posix")
        context = build_context(self.config, self.workspace, bridge, registry=self.registry)
        result = self.executor.execute("open_notepad", {}, context)
        self.assertFalse(result.ok)
        self.assertIn("не поддерживается", result.message)
        self.assertEqual(bridge.launched, [])

    def test_open_website(self) -> None:
        result = self.run_tool("open_website", site="youtube")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.bridge.opened, ["https://www.youtube.com"])

    def test_unknown_site_rejected(self) -> None:
        result = self.run_tool("open_website", site="evil.example.com")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_arguments")
        self.assertEqual(self.bridge.opened, [])

    def test_site_handler_rejects_unknown_name(self) -> None:
        tool = self.registry.require("open_website")
        with self.assertRaises(Exception):
            tool.handler({"site": "duckduckgo"}, self.context)
        self.assertEqual(self.bridge.opened, [])

    def test_open_browser(self) -> None:
        result = self.run_tool("open_browser")
        self.assertTrue(result.ok)
        self.assertEqual(self.bridge.browser_calls, 1)

    def test_missing_browser_is_not_reported_as_success(self) -> None:
        self.bridge._opener = lambda url: False
        self.bridge._browser_opener = lambda url: False
        site = self.run_tool("open_website", site="google")
        browser = self.run_tool("open_browser")
        self.assertFalse(site.ok)
        self.assertFalse(browser.ok)
        self.assertIn("не найден", site.message)
        self.assertIn("не найден", browser.message)


class FileToolTests(ToolTestCase):
    def test_create_report(self) -> None:
        result = self.run_tool("create_report", filename="system_report.txt", content="Привет")
        self.assertTrue(result.ok, result.message)
        path = self.workspace.root / "system_report.txt"
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_text(encoding="utf-8"), "Привет")
        self.assertEqual(result.data["path"], "workspace\\system_report.txt")
        self.assertIn("workspace\\system_report.txt", result.message)
        self.assertEqual(result.data["size_bytes"], len("Привет".encode("utf-8")))

    def test_empty_content_rejected(self) -> None:
        result = self.run_tool("create_report", filename="empty.txt", content="   ")
        self.assertFalse(result.ok)
        self.assertFalse((self.workspace.root / "empty.txt").exists())

    def test_path_escape_rejected(self) -> None:
        for name in ("../escape.txt", "C:\\Windows\\evil.txt", "/etc/passwd"):
            with self.subTest(name=name):
                result = self.run_tool("create_report", filename=name, content="x")
                self.assertFalse(result.ok)
                self.assertFalse(Path(self.root.parent / "escape.txt").exists())

    def test_existing_file_requires_confirmation(self) -> None:
        self.workspace.write_text("report.txt", "старый")
        result = self.run_tool("create_report", filename="report.txt", content="новый", overwrite=True)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "permission_denied")
        self.assertEqual((self.workspace.root / "report.txt").read_text(encoding="utf-8"), "старый")

    def test_existing_file_overwrite_after_confirmation(self) -> None:
        self.workspace.write_text("report.txt", "старый")
        tool = self.registry.require("create_report")
        arguments = {"filename": "report.txt", "content": "новый", "overwrite": True}
        decision = self.permissions.evaluate(
            "create_report", arguments, requested=tool.requested_permission(arguments)
        )
        self.assertEqual(decision.level.value, "confirm")
        self.permissions.grant(decision.signature)
        result = self.run_tool("create_report", filename="report.txt", content="новый", overwrite=True)
        self.assertTrue(result.ok, result.message)
        self.assertEqual((self.workspace.root / "report.txt").read_text(encoding="utf-8"), "новый")

    def test_no_overwrite_without_flag(self) -> None:
        self.workspace.write_text("report.txt", "старый")
        tool = self.registry.require("create_report")
        arguments = {"filename": "report.txt", "content": "новый"}
        self.assertIsNone(tool.requested_permission(arguments))
        result = self.run_tool("create_report", **arguments)
        self.assertFalse(result.ok)
        self.assertIn("существует", result.message)
        self.assertEqual((self.workspace.root / "report.txt").read_text(encoding="utf-8"), "старый")

    def test_create_folder(self) -> None:
        result = self.run_tool("create_folder", path="отчёты")
        self.assertTrue(result.ok, result.message)
        self.assertTrue((self.workspace.root / "отчёты").is_dir())
        self.assertIn("workspace\\", result.message)

    def test_create_folder_escape_rejected(self) -> None:
        result = self.run_tool("create_folder", path="../outside")
        self.assertFalse(result.ok)
        self.assertFalse((self.root.parent / "outside").exists())


if __name__ == "__main__":
    unittest.main()
