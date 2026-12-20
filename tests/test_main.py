"""Тесты точки входа и диагностики."""

from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import main as entry
from jarvis.config import ConfigError
from jarvis.models.base import ProviderStatus


class MainTests(unittest.TestCase):
    def test_version(self) -> None:
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(io.StringIO()):
            entry.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)

    def test_check_reports_unavailable_model(self) -> None:
        status = ProviderStatus(available=False, model="jarvis:latest", detail="нет связи")
        with mock.patch("jarvis.models.ollama.OllamaProvider.health", return_value=status):
            with redirect_stdout(io.StringIO()) as out:
                code = entry.main(["--check"])
        self.assertEqual(code, 2)
        text = out.getvalue()
        self.assertIn("недоступна", text)
        self.assertIn("Инструментов: 15", text)

    def test_check_with_available_model(self) -> None:
        status = ProviderStatus(available=True, model="jarvis:latest", models=("jarvis:latest",))
        with mock.patch("jarvis.models.ollama.OllamaProvider.health", return_value=status):
            with redirect_stdout(io.StringIO()) as out:
                code = entry.main(["--check"])
        self.assertEqual(code, 0)
        self.assertIn("доступна", out.getvalue())

    def test_config_error_exit_code(self) -> None:
        with mock.patch("jarvis.config.AppConfig.load", side_effect=ConfigError("плохой config")):
            with redirect_stdout(io.StringIO()):
                with mock.patch("sys.stderr", new=io.StringIO()) as err:
                    code = entry.main([])
        self.assertEqual(code, 1)
        self.assertIn("Ошибка конфигурации", err.getvalue())


if __name__ == "__main__":
    unittest.main()
