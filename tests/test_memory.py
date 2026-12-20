"""Тесты управления контекстом диалога."""

from __future__ import annotations

import unittest

from jarvis.memory import MemoryManager, approx_tokens
from jarvis.models.base import ChatMessage


class MemoryTests(unittest.TestCase):
    def test_add_and_dialog_messages(self) -> None:
        memory = MemoryManager()
        memory.add_turn("привет", "здравствуйте")
        messages = memory.dialog_messages()
        self.assertEqual([m.role for m in messages], ["user", "assistant"])
        self.assertEqual(messages[0].content, "привет")

    def test_empty_text_ignored(self) -> None:
        memory = MemoryManager()
        memory.add_user("   ")
        memory.add_assistant("")
        self.assertEqual(memory.snapshot().messages, 0)

    def test_message_limit(self) -> None:
        memory = MemoryManager(max_messages=4)
        for index in range(10):
            memory.add_user(f"сообщение {index}")
        self.assertEqual(memory.snapshot().messages, 4)
        self.assertEqual(memory.dialog_messages()[-1].content, "сообщение 9")

    def test_char_limit(self) -> None:
        memory = MemoryManager(max_messages=50, max_chars=100, token_budget=0)
        for _ in range(10):
            memory.add_user("x" * 40)
        self.assertLessEqual(memory.snapshot().chars, 100)

    def test_token_budget(self) -> None:
        memory = MemoryManager(max_messages=50, max_chars=100000, token_budget=20)
        for _ in range(10):
            memory.add_user("y" * 30)
        self.assertLessEqual(memory.snapshot().tokens, 20)

    def test_system_messages_excluded_from_dialog(self) -> None:
        memory = MemoryManager()
        memory.extend([ChatMessage.system("профиль"), ChatMessage.user("вопрос")])
        roles = [message.role for message in memory.dialog_messages()]
        self.assertEqual(roles, ["user"])

    def test_limit_parameter(self) -> None:
        memory = MemoryManager()
        for index in range(6):
            memory.add_user(str(index))
        self.assertEqual(len(memory.dialog_messages(limit=2)), 2)

    def test_clear(self) -> None:
        memory = MemoryManager()
        memory.add_turn("a", "b")
        self.assertEqual(memory.clear(), 2)
        self.assertEqual(memory.snapshot().messages, 0)

    def test_approx_tokens(self) -> None:
        self.assertEqual(approx_tokens(""), 0)
        self.assertGreater(approx_tokens("а" * 30), 0)


if __name__ == "__main__":
    unittest.main()
