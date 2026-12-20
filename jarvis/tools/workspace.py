"""Изолированная рабочая область для файловых операций.

Все записи возможны только внутри каталога ``workspace`` проекта.
Проверка построена на ``Path.resolve()`` + ``is_relative_to``, поэтому
``..``, абсолютные пути, буквы дисков и симлинки наружу отклоняются.
Дополнительно блокируются недопустимые для Windows имена (устройства,
запрещённые символы) и альтернативные потоки NTFS.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
INVALID_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
MAX_RELATIVE_LENGTH = 220


class WorkspaceError(Exception):
    """Путь недопустим или выходит за пределы рабочей области."""


class Workspace:
    def __init__(self, root: Path | str) -> None:
        self.root = Path(root).resolve()

    # ------------------------------------------------------------------
    def ensure(self) -> Path:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise WorkspaceError(f"не удалось создать рабочую папку: {exc}") from exc
        return self.root

    # ------------------------------------------------------------------
    def resolve(self, relative: str, *, must_exist: bool = False) -> Path:
        """Преобразует относительный путь в абсолютный внутри workspace."""

        if not isinstance(relative, str):
            raise WorkspaceError("путь должен быть строкой")
        relative = relative.strip().strip('"').strip("'")
        if not relative:
            raise WorkspaceError("путь не указан")
        if len(relative) > MAX_RELATIVE_LENGTH:
            raise WorkspaceError("слишком длинный путь")
        if "\x00" in relative:
            raise WorkspaceError("недопустимый символ в пути")

        normalized = relative.replace("\\", "/")
        if normalized.startswith("/") or re.match(r"^[a-zA-Z]:", normalized):
            raise WorkspaceError("абсолютные пути запрещены: используйте путь внутри workspace")
        if normalized.startswith("~"):
            raise WorkspaceError("путь с домашним каталогом запрещён")

        for part in normalized.split("/"):
            if part in {"", "."}:
                continue
            if part == "..":
                raise WorkspaceError("выход за пределы workspace запрещён")
            if INVALID_CHARS.search(part):
                raise WorkspaceError(f"недопустимые символы в элементе пути: {part!r}")
            if part.rstrip(" .") != part:
                raise WorkspaceError("имена с точкой или пробелом на конце запрещены")
            stem = part.split(".")[0].strip().lower()
            if stem in RESERVED_NAMES:
                raise WorkspaceError(f"зарезервированное имя файла: {part}")

        candidate = (self.root / normalized).resolve()
        root = self.root
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            # resolve() уже развернул симлинки, поэтому сюда попадает и побег через ссылку
            raise WorkspaceError("путь выходит за пределы workspace") from exc

        if must_exist and not candidate.exists():
            raise WorkspaceError(f"файл не найден: {self.display(candidate)}")
        return candidate

    # ------------------------------------------------------------------
    def display(self, path: Path) -> str:
        """Путь для показа пользователю: ``workspace\\файл.txt``.

        Отсчитывается от каталога проекта (родителя workspace), чтобы
        пользователь сразу видел, где лежит файл.
        """

        resolved = Path(path).resolve()
        for base in (self.root.parent, self.root):
            try:
                relative = resolved.relative_to(base)
            except ValueError:
                continue
            return str(relative).replace("/", "\\")
        return str(resolved)

    def relative_to_workspace(self, path: Path) -> str:
        return self.display(path)

    # ------------------------------------------------------------------
    def write_text(
        self,
        relative: str,
        content: str,
        *,
        overwrite: bool = False,
        max_bytes: int = 200_000,
    ) -> Path:
        """Атомарно записывает текстовый файл внутри workspace."""

        if not isinstance(content, str):
            raise WorkspaceError("содержимое должно быть текстом")
        payload = content.encode("utf-8")
        if len(payload) > max_bytes:
            raise WorkspaceError(f"объём отчёта превышает {max_bytes} байт")

        path = self.resolve(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.parent.is_dir():
            raise WorkspaceError("целевая папка не является каталогом")
        if path.exists() and path.is_dir():
            raise WorkspaceError("по указанному пути находится папка")
        if path.exists() and not overwrite:
            raise WorkspaceError("файл уже существует, требуется подтверждение перезаписи")

        temp = path.with_name(path.name + ".tmp")
        try:
            temp.write_text(content, encoding="utf-8", newline="\n")
            os.replace(temp, path)
        except OSError as exc:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            raise WorkspaceError(f"не удалось записать файл: {exc}") from exc
        return path

    def make_directory(self, relative: str) -> Path:
        path = self.resolve(relative)
        try:
            if path.exists():
                if path.is_dir():
                    return path
                raise WorkspaceError("по указанному пути находится файл")
            path.mkdir(parents=True)
        except OSError as exc:
            raise WorkspaceError(f"не удалось создать папку: {exc}") from exc
        return path
