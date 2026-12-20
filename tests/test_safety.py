"""Гарантия того, что тесты не трогают реальную систему.

Здесь намеренно ломаются ``subprocess`` и ``webbrowser``: если бы
приложение попыталось действительно запустить программу, открыть сайт или
выключить компьютер, тест упал бы.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
import webbrowser
from pathlib import Path
from unittest import mock

from jarvis.cli import ConsoleIO, JarvisCLI
from jarvis.platform_bridge import PlatformBridge
from tests.helpers import FakeProvider, RecordingBridge, make_app_files, make_config
from tests.test_agent import plan_payload
from tests.test_cli import FeedIO


class SafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def guard(self):
        return (
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError("реальный Popen")),
            mock.patch.object(subprocess, "run", side_effect=AssertionError("реальный subprocess.run")),
            mock.patch.object(webbrowser, "open", side_effect=AssertionError("реальный браузер")),
            mock.patch.object(webbrowser, "open_new", side_effect=AssertionError("реальный браузер")),
        )

    def test_full_session_uses_no_real_system_calls(self) -> None:
        payload = plan_payload(
            ("open_calculator", {}),
            ("open_website", {"site": "youtube"}),
            ("get_disk_usage", {}),
            ("create_report", {"filename": "report.txt", "content": "Свободно {{step_3.total_free_gb}} ГБ"}),
        )
        replies = [payload]

        io = FeedIO(
            [
                "Открой калькулятор и сайт, проверь диски и сохрани отчёт",
                "/exit",
            ]
        )
        guards = self.guard()
        for guard in guards:
            guard.start()
        try:
            cli = JarvisCLI(
                self.config,
                io=ConsoleIO(read=io.read, write=io.write),
                model=FakeProvider(replies),
                bridge=RecordingBridge(app_files=make_app_files(self.root)),
                check_health=False,
            )
            self.assertEqual(cli.run(), 0)
        finally:
            for guard in guards:
                guard.stop()

        text = "\n".join(io.out)
        self.assertIn("workspace\\report.txt", text)
        report = self.config.workspace / "report.txt"
        self.assertEqual(report.read_text(encoding="utf-8"), "Свободно 600 ГБ")

    def test_default_bridge_on_non_windows_does_nothing(self) -> None:
        bridge = PlatformBridge(platform_name="posix")
        outcome = bridge.launch_app("calculator")
        self.assertFalse(outcome.ok)
        self.assertIn("не поддерживается", outcome.detail)
        self.assertTrue((self.root / "workspace").parent.exists())


if __name__ == "__main__":
    unittest.main()
