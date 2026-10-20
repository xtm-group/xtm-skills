"""Text reading and path guarding for shipped scripts.

`read_text` decodes a file, honouring a declared PO or XML encoding, and keeps
line numbers the same for `\\n` and `\\r\\n` endings. `guard_path` resolves a
repo-relative path, reads no file, and refuses paths that leave the repo.
Standard library only; no network access.
"""

from __future__ import annotations

import codecs
import os
import re
from pathlib import Path, PurePath
from typing import Optional, Tuple, Union

_BOM = codecs.BOM_UTF8
_PO_CHARSET = re.compile(rb"charset=([A-Za-z0-9_.:\-]+)", re.IGNORECASE)
_XML_ENCODING = re.compile(
    rb"""^\s*<\?xml[^>]*?\sencoding\s*=\s*["']([A-Za-z0-9_.:\-]+)["']""",
    re.IGNORECASE,
)
_HEADER_BYTES = 4096


class TextDecodeError(ValueError):
    """A file could not be decoded. Carries the file name and line, never content."""

    def __init__(self, file: str, line: int, encoding: str) -> None:
        super().__init__(f"cannot decode {file} as {encoding} at line {line}")
        self.file = file
        self.line = line
        self.encoding = encoding


class PathRefused(ValueError):
    """A path was refused. `code` is one of the codes below."""

    CODES = ("outside-repo", "inside-git", "symlinked-folder", "symlink-outside")

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _declared_name(data: bytes, declared: Optional[str]) -> Optional[str]:
    if declared is None:
        return None
    head = data[:_HEADER_BYTES]
    if declared == "po":
        match = _PO_CHARSET.search(head)
    elif declared == "xml":
        match = _XML_ENCODING.search(head)
    else:
        raise ValueError(f"unknown declared kind: {declared!r}")
    return match.group(1).decode("ascii") if match else None


def _usable_encoding(name: Optional[str]) -> str:
    """Return a known codec name, or utf-8 for a missing, placeholder or unknown one."""
    if not name or name.upper() == "CHARSET":
        return "utf-8"
    try:
        return codecs.lookup(name).name
    except LookupError:
        return "utf-8"


def read_text(
    path: Union[str, "os.PathLike[str]"], declared: Optional[str] = None
) -> Tuple[str, str]:
    """Return `(text, encoding)` for the file at `path`.

    A UTF-8 byte-order mark is dropped (encoding `utf-8-sig`) and wins over any
    declaration. Without one, `declared="po"` uses the PO header `charset=` and
    `declared="xml"` the XML declaration `encoding=`; a missing, `CHARSET` or
    unknown name reads as UTF-8. Line endings are kept as they are, so a line
    number is the same for `\\n` and `\\r\\n` files. A decoding error raises
    `TextDecodeError` with the file name and line.
    """
    file_path = Path(path)
    data = file_path.read_bytes()
    if data.startswith(_BOM):
        encoding = "utf-8-sig"
    else:
        encoding = _usable_encoding(_declared_name(data, declared))
    try:
        return data.decode(encoding), encoding
    except UnicodeDecodeError as exc:
        line = data.count(b"\n", 0, exc.start) + 1
        raise TextDecodeError(file_path.name, line, encoding) from None


def _is_git(part: str) -> bool:
    return part.casefold() == ".git"


def guard_path(
    repo: Union[str, "os.PathLike[str]"], candidate: Union[str, PurePath]
) -> Path:
    """Resolve a repo-relative `candidate` under `repo` without reading any file.

    Raises `PathRefused` for a path outside the repo (`outside-repo`), inside a
    `.git` folder, or a symlink into one (`inside-git`), through a symlinked
    folder (`symlinked-folder`), or a symlink pointing outside the repo
    (`symlink-outside`). A `\\` in a path with no `/` is read as a separator.
    A missing path is accepted.
    """
    root = Path(repo).resolve()
    text = str(candidate)
    if "\\" in text and "/" not in text:
        text = text.replace("\\", "/")
    joined = text if os.path.isabs(text) else os.path.join(str(root), text)
    normal = os.path.normpath(joined)
    try:
        relative = Path(normal).relative_to(root)
    except ValueError:
        raise PathRefused("outside-repo", "path is outside the repo") from None
    parts = relative.parts
    if any(_is_git(part) for part in parts):
        raise PathRefused("inside-git", "path is inside a .git folder")
    current = root
    for index, part in enumerate(parts):
        current = current / part
        if not current.is_symlink():
            continue
        if index < len(parts) - 1:
            raise PathRefused(
                "symlinked-folder", "path goes through a symlinked folder"
            )
        target = current.resolve()
        try:
            inside = target.relative_to(root)
        except ValueError:
            raise PathRefused(
                "symlink-outside", "symlink points outside the repo"
            ) from None
        if any(_is_git(p) for p in inside.parts):
            raise PathRefused("inside-git", "symlink points into a .git folder")
    return root / relative
