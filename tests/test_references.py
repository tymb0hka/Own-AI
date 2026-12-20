"""Тесты передачи результатов между шагами."""

from __future__ import annotations

import unittest

from jarvis.planning.references import (
    ReferenceError_,
    find_references,
    resolve_arguments,
    validate_plan_references,
)

RESULTS = {
    1: {
        "drives": [
            {"mount": "C:\\", "free_gb": 120.5},
            {"mount": "D:\\", "free_gb": 250.0},
        ],
        "total_free_gb": 370.5,
        "message": "C:\\: свободно 120.5 ГБ",
    }
}


class ReferenceTests(unittest.TestCase):
    def test_full_typed_reference(self) -> None:
        value = resolve_arguments({"count": "{{step_1.total_free_gb}}"}, RESULTS)
        self.assertEqual(value["count"], 370.5)
        self.assertIsInstance(value["count"], float)

    def test_nested_list_index(self) -> None:
        value = resolve_arguments("{{step_1.drives.0.mount}}", RESULTS)
        self.assertEqual(value, "C:\\")

    def test_text_interpolation(self) -> None:
        value = resolve_arguments("Свободно: {{ step_1.total_free_gb }} ГБ", RESULTS)
        self.assertEqual(value, "Свободно: 370.5 ГБ")

    def test_nested_structures(self) -> None:
        args = {"items": ["{{step_1.total_free_gb}}", {"deep": "x {{step_1.drives.1.mount}}"}]}
        value = resolve_arguments(args, RESULTS)
        self.assertEqual(value["items"][0], 370.5)
        self.assertEqual(value["items"][1]["deep"], "x D:\\")

    def test_missing_field(self) -> None:
        with self.assertRaises(ReferenceError_):
            resolve_arguments("{{step_1.unknown}}", RESULTS)

    def test_missing_step(self) -> None:
        with self.assertRaises(ReferenceError_):
            resolve_arguments("{{step_2.total_free_gb}}", RESULTS)

    def test_bad_index(self) -> None:
        with self.assertRaises(ReferenceError_):
            resolve_arguments("{{step_1.drives.9.mount}}", RESULTS)
        with self.assertRaises(ReferenceError_):
            resolve_arguments("{{step_1.drives.x.mount}}", RESULTS)

    def test_find_references(self) -> None:
        found = find_references({"a": "{{step_1.x}} и {{step_2.y.z}}", "b": ["{{step_3.q}}"]})
        self.assertEqual(found, [(1, ".x"), (2, ".y.z"), (3, ".q")])

    def test_forward_reference_rejected(self) -> None:
        errors = validate_plan_references(
            [
                {"arguments": {"x": "{{step_2.value}}"}},
                {"arguments": {"y": "{{step_1.value}}"}},
            ]
        )
        self.assertTrue(any("шаг 1" in error for error in errors))
        self.assertFalse(any("шаг 2" in error for error in errors))

    def test_self_reference_rejected(self) -> None:
        errors = validate_plan_references([{"arguments": {"x": "{{step_1.value}}"} }])
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
