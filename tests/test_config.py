"""Тесты конфигурации."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jarvis.config import AppConfig, ConfigError
from tests.helpers import PROJECT_ROOT


class ConfigTests(unittest.TestCase):
    def test_project_config_loads(self) -> None:
        config = AppConfig.load(root=PROJECT_ROOT)
        self.assertEqual(config.model.model, "jarvis:latest")
        self.assertEqual(config.model.base_url, "http://127.0.0.1:11434")
        self.assertEqual(config.agent.max_steps, 8)
        self.assertEqual(config.agent.max_step_retries, 2)
        self.assertEqual(config.workspace, PROJECT_ROOT / "workspace")
        self.assertIn("youtube", config.sites)
        self.assertTrue(config.sites["wikipedia"].startswith("https://"))
        self.assertFalse(config.memory.persist)

    def test_missing_file_uses_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = AppConfig.load(root=Path(tmp))
            self.assertEqual(config.model.model, "jarvis:latest")
            self.assertEqual(config.agent.max_steps, 8)
            self.assertEqual(config.ui.user_name, "Дмитрий")

    def test_strict_file_missing_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                AppConfig.load(root=Path(tmp), config_path=Path(tmp) / "none.json", strict_file=True)

    def test_invalid_json_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text("{не json", encoding="utf-8")
            with self.assertRaises(ConfigError):
                AppConfig.load(root=root)

    def test_too_many_steps_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(
                json.dumps({"agent": {"max_steps": 50}}), encoding="utf-8"
            )
            with self.assertRaises(ConfigError):
                AppConfig.load(root=root)

    def test_bad_summary_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(
                json.dumps({"agent": {"summary_mode": "magic"}}), encoding="utf-8"
            )
            with self.assertRaises(ConfigError):
                AppConfig.load(root=root)

    def test_workspace_outside_project_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(
                json.dumps({"workspace": {"dirname": "../outside"}}), encoding="utf-8"
            )
            with self.assertRaises(ConfigError):
                AppConfig.load(root=root)

    def test_data_overrides_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.json").write_text(
                json.dumps({"ui": {"user_name": "Тест"}, "agent": {"max_steps": 3}}),
                encoding="utf-8",
            )
            config = AppConfig.load(root=root, data={"agent": {"max_step_retries": 1}})
            self.assertEqual(config.ui.user_name, "Тест")
            self.assertEqual(config.agent.max_steps, 3)
            self.assertEqual(config.agent.max_step_retries, 1)

    def test_log_file_is_inside_project(self) -> None:
        config = AppConfig.load(root=PROJECT_ROOT)
        self.assertTrue(str(config.log_file).startswith(str(PROJECT_ROOT)))


if __name__ == "__main__":
    unittest.main()
