"""Тесты ограничений файловой системы."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from jarvis.tools.workspace import Workspace, WorkspaceError


class WorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "workspace"
        self.workspace = Workspace(self.root)
        self.workspace.ensure()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_simple_path_inside(self) -> None:
        path = self.workspace.resolve("report.txt")
        self.assertEqual(path.parent, self.root.resolve())

    def test_nested_path_created(self) -> None:
        written = self.workspace.write_text("docs/report.txt", "текст")
        self.assertTrue(written.is_file())
        self.assertEqual(written.read_text(encoding="utf-8"), "текст")

    def test_parent_escape_rejected(self) -> None:
        for bad in ("../secret.txt", "..\\secret.txt", "docs/../../secret.txt", "C:\\Windows\\x.txt",
                    "/etc/passwd", "~/secret.txt", "a\x00b.txt"):
            with self.subTest(path=bad):
                with self.assertRaises(WorkspaceError):
                    self.workspace.resolve(bad)

    def test_reserved_names_rejected(self) -> None:
        for bad in ("con.txt", "NUL", "com1.log", "lpt9.txt"):
            with self.subTest(path=bad):
                with self.assertRaises(WorkspaceError):
                    self.workspace.resolve(bad)

    def test_invalid_characters_rejected(self) -> None:
        for bad in ('bad|name.txt', 'bad?.txt', 'bad*.txt', 'bad<name.txt', 'trailing. ', 'a:b.txt'):
            with self.subTest(path=bad):
                with self.assertRaises(WorkspaceError):
                    self.workspace.resolve(bad)

    def test_empty_and_long_paths_rejected(self) -> None:
        with self.assertRaises(WorkspaceError):
            self.workspace.resolve("")
        with self.assertRaises(WorkspaceError):
            self.workspace.resolve("   ")
        with self.assertRaises(WorkspaceError):
            self.workspace.resolve("a" * 300)

    def test_cannot_overwrite_without_flag(self) -> None:
        self.workspace.write_text("report.txt", "первый")
        with self.assertRaises(WorkspaceError):
            self.workspace.write_text("report.txt", "второй", overwrite=False)
        self.workspace.write_text("report.txt", "второй", overwrite=True)
        self.assertEqual((self.root / "report.txt").read_text(encoding="utf-8"), "второй")

    def test_symlink_escape_rejected(self) -> None:
        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        link = self.root / "link"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("симлинки недоступны в этой системе")
        with self.assertRaises(WorkspaceError):
            self.workspace.resolve("link/secret.txt")

    def test_folder_creation(self) -> None:
        path = self.workspace.make_directory("отчёты/2026")
        self.assertTrue(path.is_dir())
        self.assertEqual(self.workspace.make_directory("отчёты/2026"), path)

    def test_directory_is_not_a_file_target(self) -> None:
        self.workspace.make_directory("folder")
        with self.assertRaises(WorkspaceError):
            self.workspace.write_text("folder", "текст")

    def test_file_size_limit(self) -> None:
        with self.assertRaises(WorkspaceError):
            self.workspace.write_text("big.txt", "x" * 1000, max_bytes=100)

    def test_display_path(self) -> None:
        path = self.workspace.write_text("report.txt", "ok")
        self.assertEqual(self.workspace.display(path), "workspace\\report.txt")


if __name__ == "__main__":
    unittest.main()
