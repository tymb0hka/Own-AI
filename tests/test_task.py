"""Тесты менеджера задач: лимиты, отмена, таймаут."""

from __future__ import annotations

import unittest

from jarvis.core.task import TaskCancelled, TaskManager, TaskState


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class TaskManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.manager = TaskManager(max_steps=8, task_timeout=10, clock=self.clock)

    def test_start_and_finish(self) -> None:
        task = self.manager.start("тест")
        self.assertTrue(self.manager.busy)
        self.assertEqual(task.state, TaskState.NEW)
        self.manager.finish(task, TaskState.COMPLETED)
        self.assertFalse(self.manager.busy)
        self.assertTrue(task.state.finished)

    def test_second_task_rejected_while_running(self) -> None:
        self.manager.start("первая")
        with self.assertRaises(RuntimeError):
            self.manager.start("вторая")

    def test_cancel(self) -> None:
        task = self.manager.start("тест")
        self.assertTrue(self.manager.cancel_current("по просьбе"))
        self.assertTrue(task.cancelled)
        with self.assertRaises(TaskCancelled):
            task.check()

    def test_cancel_without_task(self) -> None:
        self.assertFalse(self.manager.cancel_current())

    def test_timeout(self) -> None:
        task = self.manager.start("тест")
        self.clock.now = 11
        with self.assertRaises(TaskCancelled):
            task.check()
        self.assertIn("время", task.cancel_reason)

    def test_step_budget(self) -> None:
        task = self.manager.start("тест")
        self.assertEqual(task.remaining_steps, 8)
        for _ in range(8):
            task.consume_step()
        self.assertEqual(task.remaining_steps, 0)
        task.consume_step()
        self.assertEqual(task.remaining_steps, 0)

    def test_history(self) -> None:
        first = self.manager.start("a")
        self.manager.finish(first, TaskState.COMPLETED)
        second = self.manager.start("b")
        self.manager.finish(second, TaskState.FAILED)
        self.assertEqual(len(self.manager.history()), 2)
        self.assertEqual(self.manager.history(1)[0].text, "b")
        self.assertEqual(self.manager.last_completed().text, "b")


if __name__ == "__main__":
    unittest.main()
