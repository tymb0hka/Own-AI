"""Тесты системы разрешений и подтверждений."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvis.permissions import (
    PermissionLevel,
    PermissionManager,
    PermissionsConfigError,
    Policy,
)
from tests.helpers import PROJECT_ROOT


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def make_manager(**kwargs) -> PermissionManager:
    policies = {
        "get_time": Policy(PermissionLevel.ALLOW),
        "schedule_shutdown": Policy(
            PermissionLevel.CONFIRM, reason="выключение", risk="потеря данных", explicit_ack=True
        ),
        "danger": Policy(PermissionLevel.DENY, reason="запрещено навсегда"),
    }
    return PermissionManager(policies, default_level=PermissionLevel.DENY, clock=FakeClock(), **kwargs)


class PermissionsFileTests(unittest.TestCase):
    def test_project_file_is_valid(self) -> None:
        manager = PermissionManager.from_file(PROJECT_ROOT / "permissions.json")
        self.assertEqual(manager.policy_for("get_time").level, PermissionLevel.ALLOW)
        shutdown = manager.policy_for("schedule_shutdown")
        self.assertEqual(shutdown.level, PermissionLevel.CONFIRM)
        self.assertTrue(shutdown.explicit_ack)
        self.assertTrue(shutdown.risk)

    def test_missing_file_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(PermissionsConfigError):
                PermissionManager.from_file(Path(tmp) / "none.json")

    def test_bad_level_raises(self) -> None:
        with self.assertRaises(PermissionsConfigError):
            PermissionManager.from_dict({"policies": {"x": {"level": "maybe"}}})

    def test_all_project_tools_have_policy(self) -> None:
        from jarvis.config import AppConfig
        from jarvis.tools import Workspace, build_registry
        from tests.helpers import RecordingBridge

        config = AppConfig.load(root=PROJECT_ROOT)
        registry = build_registry(
            config, Workspace(config.workspace), RecordingBridge(platform_name="nt")
        )
        manager = PermissionManager.from_file(PROJECT_ROOT / "permissions.json")
        explicit = {row["tool"] for row in manager.snapshot()}
        missing = [name for name in registry.names if name not in explicit]
        self.assertEqual(missing, [], f"нет политики для: {missing}")


class PermissionDecisionTests(unittest.TestCase):
    def test_allow_confirm_deny(self) -> None:
        manager = make_manager()
        self.assertTrue(manager.evaluate("get_time", {}).allowed)
        self.assertTrue(manager.evaluate("schedule_shutdown", {"seconds": 120}).needs_confirmation)
        self.assertTrue(manager.evaluate("danger", {}).denied)

    def test_unknown_tool_denied_by_default(self) -> None:
        decision = make_manager().evaluate("run_shell", {"cmd": "del /s"})
        self.assertEqual(decision.level, PermissionLevel.DENY)

    def test_tool_cannot_weaken_policy(self) -> None:
        manager = make_manager()
        decision = manager.evaluate("danger", {}, requested=PermissionLevel.ALLOW)
        self.assertEqual(decision.level, PermissionLevel.DENY)
        confirm = manager.evaluate("get_time", {}, requested=PermissionLevel.ALLOW)
        self.assertEqual(confirm.level, PermissionLevel.ALLOW)
        stricter = manager.evaluate("get_time", {}, requested=PermissionLevel.CONFIRM)
        self.assertEqual(stricter.level, PermissionLevel.CONFIRM)

    def test_explicit_ack_flag(self) -> None:
        manager = make_manager()
        self.assertTrue(manager.evaluate("schedule_shutdown", {"seconds": 60}).explicit_ack)
        self.assertFalse(manager.evaluate("get_time", {}).explicit_ack)

    def test_signature_depends_on_parameters(self) -> None:
        manager = make_manager()
        first = manager.evaluate("schedule_shutdown", {"seconds": 60}).signature
        second = manager.evaluate("schedule_shutdown", {"seconds": 120}).signature
        third = manager.evaluate("schedule_shutdown", {"seconds": 60}).signature
        self.assertNotEqual(first, second)
        self.assertEqual(first, third)
        # порядок ключей не влияет на подпись
        self.assertEqual(
            PermissionManager.signature("t", {"a": 1, "b": 2}),
            PermissionManager.signature("t", {"b": 2, "a": 1}),
        )

    def test_no_runtime_policy_mutation_api(self) -> None:
        manager = make_manager()
        for name in ("set_policy", "update_policy", "add_policy", "allow", "grant_all", "set_default"):
            self.assertFalse(hasattr(manager, name), f"обнаружен метод изменения политик: {name}")
        self.assertTrue(manager._policies["danger"].level is PermissionLevel.DENY)


class GrantTests(unittest.TestCase):
    def test_grant_is_single_use(self) -> None:
        manager = make_manager()
        signature = manager.evaluate("schedule_shutdown", {"seconds": 90}).signature
        manager.grant(signature)
        self.assertTrue(manager.consume(signature))
        self.assertFalse(manager.consume(signature))

    def test_grant_bound_to_parameters(self) -> None:
        manager = make_manager()
        signature = manager.evaluate("schedule_shutdown", {"seconds": 90}).signature
        manager.grant(signature)
        other = manager.evaluate("schedule_shutdown", {"seconds": 91}).signature
        self.assertFalse(manager.consume(other))
        self.assertTrue(manager.consume(signature))

    def test_grant_expires(self) -> None:
        clock = FakeClock()
        manager = PermissionManager(
            {"schedule_shutdown": Policy(PermissionLevel.CONFIRM)},
            confirmation_ttl=10,
            clock=clock,
        )
        signature = manager.signature("schedule_shutdown", {"seconds": 60})
        manager.grant(signature)
        clock.now += 11
        self.assertFalse(manager.consume(signature))

    def test_revoke_all(self) -> None:
        manager = make_manager()
        signature = manager.signature("schedule_shutdown", {"seconds": 60})
        manager.grant(signature)
        manager.revoke_all()
        self.assertFalse(manager.consume(signature))

    def test_invalid_signature_rejected(self) -> None:
        manager = make_manager()
        with self.assertRaises(Exception):
            manager.grant("short")

    def test_snapshot(self) -> None:
        rows = {row["tool"]: row for row in make_manager().snapshot()}
        self.assertEqual(rows["get_time"]["level"], "allow")
        self.assertEqual(rows["danger"]["level"], "deny")
        self.assertEqual(rows["*"]["level"], "deny")


if __name__ == "__main__":
    unittest.main()
