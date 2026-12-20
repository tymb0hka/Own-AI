"""Тесты проверки аргументов по JSON-схеме."""

from __future__ import annotations

import unittest

from jarvis.tools.validation import ArgumentError, validate_arguments

SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 10},
        "count": {"type": "integer", "minimum": 60, "maximum": 100},
        "ratio": {"type": "number"},
        "enabled": {"type": "boolean", "default": False},
        "site": {"type": "string", "enum": ["youtube", "google"]},
        "items": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
    },
    "required": ["name"],
    "additionalProperties": False,
}


class ValidationTests(unittest.TestCase):
    def test_defaults_applied(self) -> None:
        result = validate_arguments(SCHEMA, {"name": "x"})
        self.assertEqual(result, {"name": "x", "enabled": False})

    def test_type_coercion(self) -> None:
        result = validate_arguments(SCHEMA, {"name": "x", "count": "75", "ratio": "1,5", "enabled": "да"})
        self.assertEqual(result["count"], 75)
        self.assertEqual(result["ratio"], 1.5)
        self.assertTrue(result["enabled"])

    def test_missing_required(self) -> None:
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {})

    def test_unknown_argument(self) -> None:
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x", "hack": 1})

    def test_minimum_enforced(self) -> None:
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x", "count": 30})
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x", "count": 101})

    def test_string_length(self) -> None:
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": ""})
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x" * 20})

    def test_enum(self) -> None:
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x", "site": "evil.example.com"})

    def test_boolean_rejects_text(self) -> None:
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x", "enabled": "конечно"})

    def test_array_limits(self) -> None:
        self.assertEqual(validate_arguments(SCHEMA, {"name": "x", "items": ["a"]})["items"], ["a"])
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x", "items": ["a", "b", "c"]})
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, {"name": "x", "items": "строка"})

    def test_arguments_must_be_object(self) -> None:
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, ["name"])
        with self.assertRaises(ArgumentError):
            validate_arguments(SCHEMA, None if False else "строка")


if __name__ == "__main__":
    unittest.main()
