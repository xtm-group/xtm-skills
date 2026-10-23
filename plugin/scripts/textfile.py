"""Text reading and path guarding for shipped scripts.

`read_text` decodes a file, honouring a declared PO or XML encoding, and keeps
line numbers the same for `\\n` and `\\r\\n` endings. `read_and_parse` decodes and
parses in one step. `guard_path` resolves a repo-relative path, reads no file,
and refuses paths that leave the repo.
Standard library only; no network access.
"""

from __future__ import annotations

import codecs
import os
import re
from pathlib import Path, PurePath
from typing import Any, Callable, List, Optional, Tuple, Union

from locale_entries import Entry, ParseError

# UTF-32 first: its little-endian mark starts with the UTF-16 one
_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
# a lone surrogate is not a character: UTF-7 and the escape codecs can make one
_SURROGATE = re.compile("[\ud800-\udfff]")
_PO_JOIN = re.compile(rb'"[ \t]*\r?\n[ \t]*"')
_MOUNT_POINT_TAG = 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT: an NTFS junction
_PO_HEADER_START = re.compile(rb'^msgid[ \t]+""[ \t]*\r?\n', re.MULTILINE)
_PO_CHARSET = re.compile(
    rb'Content-Type:[^"\r\n]*?charset=([A-Za-z0-9_.:\-]+)', re.IGNORECASE
)
_BLANK_LINE = re.compile(rb"\r?\n[ \t]*\r?\n")
_XML_ENCODING = re.compile(
    rb"""^\s*<\?xml[^>]*?\sencoding\s*=\s*["']([A-Za-z0-9_.:\-]+)["']""",
    re.IGNORECASE,
)
_XML_DECL_BYTES = 4096


class TextDecodeError(ValueError):
    """A file could not be decoded. Carries the file name and line, never content."""

    def __init__(self, file: str, line: int, encoding: str) -> None:
        super().__init__(f"cannot decode {file} as {encoding} at line {line}")
        self.file = file
        self.line = line
        self.encoding = encoding


class PathRefused(ValueError):
    """A path was refused. `code` is one of the codes below."""

    CODES = (
        "outside-repo",
        "inside-git",
        "symlinked-folder",
        "symlink-outside",
        "env-file",
    )

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _declared_name(data: bytes, declared: Optional[str]) -> Optional[str]:
    if declared is None:
        return None
    if declared == "po":
        # only the Content-Type line of the first `msgid ""` entry counts, not a
        # comment or a translation that happens to say `charset=`
        start = _PO_HEADER_START.search(data)
        if start is None:
            return None
        rest = data[start.end() :]
        blank = _BLANK_LINE.search(rest)
        block = rest[: blank.start()] if blank else rest
        match = _PO_CHARSET.search(_PO_JOIN.sub(b"", block))
    elif declared == "xml":
        match = _XML_ENCODING.search(data[:_XML_DECL_BYTES])
    else:
        raise ValueError(f"unknown declared kind: {declared!r}")
    return match.group(1).decode("ascii") if match else None


def _usable_encoding(name: Optional[str]) -> str:
    """Return a known codec name, or utf-8 for a missing, placeholder or unknown one."""
    if not name or name.upper() == "CHARSET":
        return "utf-8"
    try:
        info = codecs.lookup(name)
    except LookupError:
        return "utf-8"
    # rot13, hex, bz2 and the like are codecs but not text encodings
    if not getattr(info, "_is_text_encoding", True):
        return "utf-8"
    return info.name


def declared_encoding(text: str, declared: str) -> str:
    """The codec named by the PO header or XML declaration inside decoded `text`."""
    data = text.encode("utf-8", "replace")
    return _usable_encoding(_declared_name(data, declared))


def read_text(
    path: Union[str, "os.PathLike[str]"], declared: Optional[str] = None
) -> Tuple[str, str]:
    """Return `(text, encoding)` for the file at `path`.

    A UTF-8, UTF-32 or UTF-16 byte-order mark is dropped and wins over any
    declaration. Without one, `declared="po"` uses the `charset=` of the PO
    header and `declared="xml"` the XML `encoding=`; a missing, `CHARSET` or
    unknown name reads as UTF-8. Line endings are kept. A decoding error, or a
    lone surrogate in the text, raises `TextDecodeError` with the file and line.
    """
    file_path = Path(path)
    data = file_path.read_bytes()
    marked = next((name for bom, name in _BOMS if data.startswith(bom)), None)
    encoding = marked or _usable_encoding(_declared_name(data, declared))
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError as exc:
        line = data.count(b"\n", 0, exc.start) + 1
        raise TextDecodeError(file_path.name, line, encoding) from None
    except (LookupError, UnicodeError):
        raise TextDecodeError(file_path.name, 1, encoding) from None
    surrogate = _SURROGATE.search(text)
    if surrogate is not None:
        line = text.count("\n", 0, surrogate.start()) + 1
        raise TextDecodeError(file_path.name, line, encoding)
    return text, encoding


def read_and_parse(
    path: Union[str, "os.PathLike[str]"],
    parse_text: Callable[[str], List[Entry]],
    declared: Optional[str] = None,
) -> List[Entry]:
    """Decode the file at `path` and parse it; a decoding error is a `ParseError`."""
    try:
        text, _ = read_text(path, declared)
    except TextDecodeError as exc:
        raise ParseError(f"the file is not valid {exc.encoding}", exc.line) from None
    return parse_text(text)


def _is_git(part: str) -> bool:
    # Windows drops trailing dots and spaces, so `.git.` is the `.git` folder
    return part.rstrip(". ").casefold() == ".git"


_MAX_HOPS = 40
_EXTENDED_PREFIX = "\\\\?\\"
_EXTENDED_UNC = "\\\\?\\UNC\\"


def _check_chain(link: str) -> None:
    """Raise `RuntimeError` when a symlink chain loops or is longer than `_MAX_HOPS`.

    Only detects a cycle or an over-long chain, the same way on every platform
    and Python version; the result says nothing about where the chain ends.
    """
    seen = set()
    current = link
    for _ in range(_MAX_HOPS):
        if not os.path.islink(current):
            return
        key = os.path.normcase(current)
        if key in seen:
            raise RuntimeError("symlink loop")
        seen.add(key)
        target = os.readlink(current)
        current = os.path.normpath(os.path.join(os.path.dirname(current), target))
    raise RuntimeError("symlink chain too long")


def _plain(path: str) -> str:
    """Drop a Windows extended-length prefix (`\\\\?\\C:\\x`, `\\\\?\\UNC\\h\\s`)."""
    if path.startswith(_EXTENDED_UNC):
        return "\\\\" + path[len(_EXTENDED_UNC) :]
    if path.startswith(_EXTENDED_PREFIX):
        return path[len(_EXTENDED_PREFIX) :]
    return path


def _parts_under(root: str, target: str, pathmod: Any = os.path) -> Optional[List[str]]:
    """Return the components of `target` below `root`, or None when not under it.

    Both arguments must come from the same `realpath` call style. They are
    compared with `normcase` and a whole-component prefix test; paths on
    different drives are not under the root. `pathmod` is `os.path` unless a
    test models another platform.
    """
    root = _plain(root)
    target = _plain(target)
    try:
        if pathmod.commonpath(
            [pathmod.normcase(root), pathmod.normcase(target)]
        ) != pathmod.normcase(root):
            return None
    except ValueError:
        return None
    rest = target[len(root) :]
    seps = {pathmod.sep, pathmod.altsep} - {None}
    parts = [""]
    for char in rest:
        if char in seps:
            parts.append("")
        else:
            parts[-1] += char
    return [part for part in parts if part]


def _is_junction(path: str) -> bool:
    """True for an NTFS junction, which `is_symlink` does not report before Python 3.12."""
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        return bool(isjunction(path))
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == _MOUNT_POINT_TAG
    except OSError:
        return False


def is_env_file(path: str) -> bool:
    """True for a path with any part starting with `.env`, in any case: never opened."""
    return any(part.casefold().startswith(".env") for part in path.split("/"))


def guard_path(
    repo: Union[str, "os.PathLike[str]"],
    candidate: Union[str, PurePath],
    written: bool = True,
) -> Path:
    """Resolve a repo-relative `candidate` under `repo` without reading any file.

    Raises `PathRefused` for a path outside the repo (`outside-repo`), inside a
    `.git` folder, or a symlink into one (`inside-git`), through a symlinked
    folder (`symlinked-folder`), or a symlink pointing outside the repo
    (`symlink-outside`). With `written=False` (a read) it also refuses a path with
    a part starting with `.env`, in any case, or a symlink to one (`env-file`).
    A junction counts as a symlink. A missing path is
    accepted. A symlink as the last part that points inside the repo is
    accepted, and the result is the link path, not its target.

    `written=True` is for a path a tool printed: a `\\` in a path with no `/` is
    read as a separator. Pass `written=False` for a name found on disk, where
    `\\` is part of the name.
    """
    root = Path(os.path.realpath(repo))
    text = str(candidate)
    if "\x00" in text:
        raise PathRefused("outside-repo", "path holds a NUL character")
    if written and "\\" in text and "/" not in text:
        text = text.replace("\\", "/")
    if os.path.isabs(text):
        # an absolute path under the repo as given, even when `repo` goes
        # through a symlink such as macOS `/tmp`, is rebased onto the real root
        below = _parts_under(os.path.abspath(repo), os.path.normpath(text))
        if below is not None:
            text = os.path.join(str(root), *below)
    if not os.path.isabs(text) and os.path.splitdrive(text)[0]:
        # a drive-relative path such as `C:x` resolves against another folder
        raise PathRefused("outside-repo", "path names a drive")
    joined = text if os.path.isabs(text) else os.path.join(str(root), text)
    normal = os.path.normpath(joined)
    try:
        relative = Path(normal).relative_to(root)
    except ValueError:
        raise PathRefused("outside-repo", "path is outside the repo") from None
    parts = relative.parts
    if any(_is_git(part) for part in parts):
        raise PathRefused("inside-git", "path is inside a .git folder")
    if any(":" in part for part in parts):
        raise PathRefused("outside-repo", "path part holds a colon")
    if not written and any(part.casefold().startswith(".env") for part in parts):
        raise PathRefused("env-file", "path is an .env file")
    current = root
    for index, part in enumerate(parts):
        current = current / part
        if not current.is_symlink() and not _is_junction(str(current)):
            continue
        if index < len(parts) - 1:
            raise PathRefused(
                "symlinked-folder", "path goes through a symlinked folder"
            )
        try:
            _check_chain(str(current))
            target = os.path.realpath(current)
        except (RuntimeError, OSError):
            raise PathRefused("symlink-outside", "symlink cannot be resolved") from None
        inside = _parts_under(str(root), target)
        if inside is None:
            raise PathRefused("symlink-outside", "symlink points outside the repo")
        if any(_is_git(p) for p in inside):
            raise PathRefused("inside-git", "symlink points into a .git folder")
        if not written and any(p.casefold().startswith(".env") for p in inside):
            raise PathRefused("env-file", "symlink points to an .env file")
    # Last check: what the operating system resolves, such as a junction or a
    # short name, must still be under the repo and outside `.git`.
    try:
        real = os.path.realpath(root / relative)
    except (OSError, RuntimeError):
        raise PathRefused("outside-repo", "path is outside the repo") from None
    real_parts = _parts_under(str(root), real)
    if real_parts is None:
        raise PathRefused("outside-repo", "path is outside the repo")
    if any(_is_git(part) for part in real_parts):
        raise PathRefused("inside-git", "path is inside a .git folder")
    return root / relative
