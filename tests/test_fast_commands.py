"""Тесты быстрого локального обработчика."""

from __future__ import annotations

import unittest

from jarvis.planning.fast_commands import FastCommandMatcher, normalize


class FastCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.matcher = FastCommandMatcher()

    def plan_for(self, text: str):
        return self.matcher.match(text)

    def assert_steps(self, text: str, expected: list[tuple[str, dict]]) -> None:
        plan = self.plan_for(text)
        self.assertIsNotNone(plan, f"правило не сработало: {text!r}")
        self.assertEqual([(step.tool, dict(step.arguments)) for step in plan.steps], expected)

    def test_normalize(self) -> None:
        self.assertEqual(normalize("  Который   ЧАС?  "), "который час")
        self.assertEqual(normalize("Ещё!"), "еще")

    def test_time(self) -> None:
        for text in ("Который час?", "сколько времени", "Какое сейчас время?", "текущее время"):
            with self.subTest(text=text):
                self.assert_steps(text, [("get_time", {})])

    def test_date(self) -> None:
        for text in ("Какое сегодня число?", "какая сегодня дата", "Какой сегодня день?"):
            with self.subTest(text=text):
                self.assert_steps(text, [("get_date", {})])

    def test_date_and_time(self) -> None:
        self.assert_steps("дата и время", [("get_date", {}), ("get_time", {})])

    def test_system_info(self) -> None:
        self.assert_steps("Покажи характеристики компьютера", [("get_system_info", {})])
        self.assert_steps("какой у меня компьютер", [("get_system_info", {})])

    def test_disk_usage(self) -> None:
        self.assert_steps("Проверь свободное место на дисках", [("get_disk_usage", {})])
        self.assert_steps("сколько места на дисках", [("get_disk_usage", {})])

    def test_capabilities(self) -> None:
        self.assert_steps("Что ты умеешь?", [("list_capabilities", {})])

    def test_open_applications(self) -> None:
        cases = {
            "Открой калькулятор": "open_calculator",
            "запусти блокнот": "open_notepad",
            "открой Paint": "open_paint",
            "Открой проводник": "open_explorer",
            "открой браузер": "open_browser",
        }
        for text, tool in cases.items():
            with self.subTest(text=text):
                self.assert_steps(text, [(tool, {})])

    def test_open_sites(self) -> None:
        cases = {
            "Открой YouTube": "youtube",
            "открой гугл": "google",
            "Открой Яндекс": "yandex",
            "открой википедию": "wikipedia",
            "ютуб": "youtube",
        }
        for text, site in cases.items():
            with self.subTest(text=text):
                self.assert_steps(text, [("open_website", {"site": site})])

    def test_cancel_shutdown(self) -> None:
        self.assert_steps("Отмени выключение", [("cancel_shutdown", {})])
        self.assert_steps("не выключай компьютер", [("cancel_shutdown", {})])

    def test_create_folder(self) -> None:
        plan = self.plan_for("Создай папку Отчёты")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.steps[0].tool, "create_folder")
        self.assertEqual(plan.steps[0].arguments["path"], "отчеты")

    def test_complex_task_not_captured(self) -> None:
        texts = (
            "Проверь характеристики компьютера, свободное место на дисках и сохрани отчёт",
            "Напиши стихотворение про зиму",
            "Запусти калькулятор и блокнот",
            "Сделай отчёт о системе",
            "",
            "   ",
        )
        for text in texts:
            with self.subTest(text=text):
                self.assertIsNone(self.plan_for(text), f"ошибочно перехвачено: {text!r}")

    def test_plan_origin_is_fast(self) -> None:
        plan = self.plan_for("Который час?")
        self.assertEqual(plan.origin, "fast")

    def test_extensible(self) -> None:
        from jarvis.planning.fast_commands import FastRule
        import re

        rule = FastRule(
            name="custom",
            patterns=(re.compile(r"привет"),),
            builder=lambda _m: self.plan_for("Который час?"),
        )
        matcher = FastCommandMatcher([rule])
        self.assertIsNotNone(matcher.match("привет"))
        self.assertEqual(matcher.describe(), ["custom"])


if __name__ == "__main__":
    unittest.main()
