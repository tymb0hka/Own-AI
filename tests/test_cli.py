"""Тесты консольного интерфейса (без реальных действий)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis.cli import ConsoleIO, JarvisCLI
from tests.helpers import FakeProvider, RecordingBridge, make_app_files, make_config
from tests.test_agent import plan_payload


class FeedIO:
    def __init__(self, lines) -> None:
        self.lines = list(lines)
        self.out: list[str] = []
        self.prompts: list[str] = []

    def read(self, prompt: str = "") -> str:
        self.prompts.append(prompt)
        if not self.lines:
            raise EOFError()
        return self.lines.pop(0)

    def write(self, text: str = "") -> None:
        self.out.append(text)

    def joined(self) -> str:
        return "\n".join(self.out)


class CLITestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = make_config(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_cli(self, lines, *, replies=None, available=True, check_health=False):
        self.io = FeedIO(lines)
        self.provider = FakeProvider(replies, available=available)
        self.bridge = RecordingBridge(app_files=make_app_files(self.root))
        cli = JarvisCLI(
            self.config,
            io=ConsoleIO(read=self.io.read, write=self.io.write),
            model=self.provider,
            bridge=self.bridge,
            check_health=check_health,
        )
        return cli


class BannerTests(CLITestCase):
    def test_banner_and_greeting(self) -> None:
        cli = self.make_cli(["/exit"], check_health=True)
        self.assertEqual(cli.run(), 0)
        text = self.io.joined()
        self.assertIn("J.A.R.V.I.S. v0.1.0", text)
        self.assertIn("Локальная нейросеть: подключена", text)
        self.assertIn("Модель: jarvis:latest", text)
        self.assertIn("Доступные инструменты: 15", text)
        self.assertIn("Статус: готов к работе", text)
        self.assertIn("Здравствуйте, Дмитрий", text)
        self.assertIn("До встречи", text)

    def test_banner_without_model(self) -> None:
        cli = self.make_cli(["/exit"], available=False, check_health=True)
        cli.run()
        text = self.io.joined()
        self.assertIn("Локальная нейросеть: недоступна", text)
        self.assertIn("ограниченный режим", text)

    def test_eof_exits(self) -> None:
        cli = self.make_cli([])
        self.assertEqual(cli.run(), 0)
        self.assertIn("Завершение работы", self.io.joined())


class CommandTests(CLITestCase):
    def test_help(self) -> None:
        cli = self.make_cli(["/help", "/exit"])
        cli.run()
        text = self.io.joined()
        for command in ("/help", "/tools", "/status", "/permissions", "/clear", "/exit"):
            self.assertIn(command, text)

    def test_tools(self) -> None:
        cli = self.make_cli(["/tools", "/exit"])
        cli.run()
        text = self.io.joined()
        self.assertIn("get_time", text)
        self.assertIn("schedule_shutdown", text)
        self.assertIn("[files]", text)

    def test_status(self) -> None:
        cli = self.make_cli(["/status", "/exit"])
        cli.run()
        text = self.io.joined()
        self.assertIn("Ollama: доступна", text)
        self.assertIn("Рабочая папка", text)
        self.assertIn("Лимиты: 8 действий", text)

    def test_permissions(self) -> None:
        cli = self.make_cli(["/permissions", "/exit"])
        cli.run()
        text = self.io.joined()
        self.assertIn("schedule_shutdown", text)
        self.assertIn("ПОДТВЕРЖДЕНИЕ", text)
        self.assertIn("отдельное подтверждение", text)

    def test_clear(self) -> None:
        cli = self.make_cli(["Который час?", "/clear", "/exit"])
        cli.run()
        self.assertIn("История диалога очищена (сообщений удалено: 2)", self.io.joined())

    def test_unknown_command(self) -> None:
        cli = self.make_cli(["/unknown", "/exit"])
        cli.run()
        self.assertIn("Неизвестная команда", self.io.joined())


class AgentInteractionTests(CLITestCase):
    def test_simple_command_output(self) -> None:
        cli = self.make_cli(["Который час?", "/exit"])
        cli.run()
        text = self.io.joined()
        self.assertIn("Получение текущего времени", text)
        self.assertIn("14:30:05", text)
        self.assertEqual(self.provider.calls, [])

    def test_plan_display_and_report(self) -> None:
        payload = plan_payload(
            ("get_system_info", {}),
            ("get_disk_usage", {}),
            ("create_report", {"filename": "system_report.txt"}),
            goal="Получить информацию о компьютере",
        )
        cli = self.make_cli(
            ["Проверь характеристики ПК и диски, сохрани отчёт", "/exit"], replies=[payload]
        )
        cli.run()
        text = self.io.joined()
        self.assertIn("Составляю план", text)
        self.assertIn("[1/3] Получение характеристик ПК", text)
        self.assertIn("[3/3] Создание текстового отчёта system_report.txt", text)
        self.assertIn("workspace\\system_report.txt", text)
        self.assertTrue((self.config.workspace / "system_report.txt").is_file())

    def test_confirmation_shown_and_accepted(self) -> None:
        workspace = self.config.workspace
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "report.txt").write_text("старое", encoding="utf-8")
        payload = plan_payload(
            ("create_report", {"filename": "report.txt", "content": "новое", "overwrite": True})
        )
        cli = self.make_cli(["Обнови отчёт", "да", "/exit"], replies=[payload])
        cli.run()
        text = self.io.joined()
        self.assertIn("Требуется подтверждение", text)
        self.assertIn("Подтвердить? (да/нет)", "".join(self.io.prompts))
        self.assertEqual((workspace / "report.txt").read_text(encoding="utf-8"), "новое")

    def test_confirmation_declined(self) -> None:
        workspace = self.config.workspace
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "report.txt").write_text("старое", encoding="utf-8")
        payload = plan_payload(
            ("create_report", {"filename": "report.txt", "content": "новое", "overwrite": True})
        )
        cli = self.make_cli(["Обнови отчёт", "нет", "/exit"], replies=[payload])
        cli.run()
        self.assertIn("отклонено пользователем", self.io.joined())
        self.assertEqual((workspace / "report.txt").read_text(encoding="utf-8"), "старое")

    def test_shutdown_warning_and_command(self) -> None:
        payload = plan_payload(("schedule_shutdown", {"seconds": 300}))
        cli = self.make_cli(["Выключи компьютер через 5 минут", "да", "/exit"], replies=[payload])
        cli.run()
        text = self.io.joined()
        self.assertIn("Внимание:", text)
        self.assertIn("да", text)
        self.assertEqual(self.bridge.commands, [["shutdown", "/s", "/t", "300"]])
        self.assertNotIn("/f", self.bridge.commands[0])

    def test_model_unavailable_keeps_local_commands(self) -> None:
        cli = self.make_cli(["Открой блокнот", "/exit"], available=False)
        cli.run()
        self.assertIn("Запуск блокнота", self.io.joined())
        self.assertEqual(len(self.bridge.launched), 1)

    def test_interrupt_during_input_keeps_session(self) -> None:
        class InterruptingIO(FeedIO):
            def read(self, prompt: str = "") -> str:
                self.prompts.append(prompt)
                if len(self.prompts) == 1:
                    raise KeyboardInterrupt
                if not self.lines:
                    raise EOFError()
                return self.lines.pop(0)

        io = InterruptingIO(["/exit"])
        cli = JarvisCLI(
            self.config,
            io=ConsoleIO(read=io.read, write=io.write),
            model=FakeProvider([]),
            bridge=RecordingBridge(app_files=make_app_files(self.root)),
            check_health=False,
        )
        self.assertEqual(cli.run(), 0)
        self.assertIn("Диалог не прерван", "\n".join(io.out))

    def test_interrupt_during_task(self) -> None:
        cli = self.make_cli(["Сложное поручение", "/exit"])
        with mock.patch.object(cli.app.agent, "handle", side_effect=KeyboardInterrupt):
            cli.run()
        self.assertIn("выполнение прервано", self.io.joined())


if __name__ == "__main__":
    unittest.main()
