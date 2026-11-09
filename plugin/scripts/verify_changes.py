"""Check a unified diff before the edit, and verify the files after it.

`check` runs the rules of `RULES`, in that order, on the diff and the files as
they are, and returns a digest: a hash of the request and of each file's bytes
before it. `verify --digest <digest>` reverse-applies the diff to the files as
they are now and recomputes the digest, so it proves that the files equal the
checked diff. Run again on unchanged files, `check` gives the same digest: before
the edit, and after an undo. The diff is applied in memory with each file's own
line ending, byte-order mark and final newline, so none of them can change.

As a command, `verify_changes.py check` or `verify_changes.py verify --digest D`
reads a JSON request on stdin (`diff`, `files`, `locale_files`, `entries`,
`items`, `only`). Each item, `{file, line, end_line}`, names old lines the diff
may rewrite: they are exempt from the `lines` rule, up to the end of the run of
removed lines that holds `line`. No rule fails on an item; a malformed item, or
one whose path holds `\\`, is the error `items`. Paths are repo-relative, from
the current folder. `only`, a list of `note` and `limit`, lets a listed locale
file only gain those fields, or have a valid one replaced, string by string; any
other change fails and names its key. Neither command writes a file or keeps
state, and no failure holds a line's text.
Standard library only; no network access.
"""

from __future__ import annotations

import bisect
import codecs
import hashlib
import heapq
import html
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    NamedTuple,
    Optional,
    Pattern,
    Sequence,
    Set,
    Tuple,
    Union,
)

sys.path[:0] = [str(Path(__file__).resolve().parent)]

import android_parser  # noqa: E402
import icu_parser  # noqa: E402
import json_parser  # noqa: E402
import placeholders  # noqa: E402
import po_parser  # noqa: E402
import xliff_parser  # noqa: E402
import yaml_parser  # noqa: E402
from locale_entries import CATEGORIES, Entry, ParseError  # noqa: E402
from script_result import fail, ok, run  # noqa: E402
from textfile import PathRefused, guard_path  # noqa: E402

RULES = (
    "diff",
    "files",
    "stale",
    "encoding",
    "lines",
    "parses",
    "entries",
    "no-new-text",
    "placeholders",
    "items",
)
APPLIED = "applied"
FIX = "fix"
KEEP = "keep"
KINDS = ("note", "limit")

MAX_FAILURES = 20
MAX_PER_FILE = 20
MAX_DETAIL = 100
DIGEST_CHARS = 16

# each format's parser; Android files are read as source files, so strings
# marked `translatable="false"` are entries too
PARSERS: Dict[str, Callable[[str], List[Entry]]] = {
    json_parser.KEYVALUE: lambda text: json_parser.parse_text(
        text, json_parser.KEYVALUE
    ),
    json_parser.STRUCTURED: lambda text: json_parser.parse_text(
        text, json_parser.STRUCTURED
    ),
    yaml_parser.RAILS: lambda text: yaml_parser.parse_text(text, yaml_parser.RAILS),
    yaml_parser.GENERIC: lambda text: yaml_parser.parse_text(text, yaml_parser.GENERIC),
    po_parser.FORMAT: po_parser.parse_text,
    android_parser.FORMAT: lambda text: android_parser.parse_text(text, source=True),
    xliff_parser.FORMAT: xliff_parser.parse_text,
}


class Fields(NamedTuple):
    """Where a format keeps a string's note and limit: the part of a line that
    holds one (None: the format has no such field), what else a line may gain with
    them, and whether a note comes before its string's line (else on or after it)."""

    note: Optional[Pattern[str]]
    limit: Optional[Pattern[str]]
    extra: Optional[Pattern[str]]
    before: bool


_COMMENT_LINE = Fields(re.compile(r"^\s*#.*"), None, None, True)
# a format not here has neither field; XLIFF 2.0 has no limit, and its notes sit
# in a `notes` element
FIELDS = {
    json_parser.STRUCTURED: Fields(
        re.compile(r'(?:,\s*)?"developer_comment"\s*:\s*(?:"(?:[^"\\]|\\.)*"|null)'),
        re.compile(
            r'(?:,\s*)?"character_limit"\s*:\s*(?:"(?:[^"\\]|\\.)*"|-?\d+|null)'
        ),
        re.compile(","),
        False,
    ),
    po_parser.FORMAT: Fields(re.compile(r"^#\..*"), None, None, True),
    android_parser.FORMAT: Fields(re.compile(r"<!--.*?-->"), None, None, True),
    yaml_parser.RAILS: _COMMENT_LINE,
    yaml_parser.GENERIC: _COMMENT_LINE,
    xliff_parser.FORMAT: Fields(
        re.compile(r"<note(?=[\s/>])[^>]*/>|<note(?=[\s/>])[^>]*>[^<]*</note>"),
        re.compile(
            r'\smaxwidth="[^"]*"(?:\s+size-unit="[^"]*")?'
            r'|\ssize-unit="[^"]*"\s+maxwidth="[^"]*"'
        ),
        re.compile(r"</?notes>"),
        False,
    ),
}
NO_FIELDS = Fields(None, None, None, False)
_ByKey = Dict[Tuple[Optional[str], str], Entry]  # a file's entries by `_key`
# an Android `string-array` item or a segment of an XLIFF 2.0 unit
_ITEM_KEY = re.compile(r"(.*)\[\d+\]", re.S)

# what a file of each format that didn't parse loses besides its tokens, so
# only its words compare
_STRUCTURE = {
    json_parser.KEYVALUE: "{}[]:,",
    json_parser.STRUCTURED: "{}[]:,",
    yaml_parser.RAILS: ":-|>",
    yaml_parser.GENERIC: ":-|>",
    android_parser.FORMAT: "<>/=",
    xliff_parser.FORMAT: "<>/=",
}
_REQUEST_FIELDS = ("diff", "files", "locale_files", "entries", "items", "only")
_LOCALE_FIELDS = ("path", "format", "syntax")
_ITEM_FIELDS = ("file", "line", "end_line")

_ESCAPE = re.compile(r"\\(?:u[0-9A-Fa-f]{4}|.)|&(?:#\d+|#[xX][0-9A-Fa-f]+|\w+);", re.S)
_NOT_WORD = re.compile(r"[\s{}'\"`‘’“”«»„]")
_SIMPLE_ARGUMENT = re.compile(r"\{\s*[^\s{},]+\s*\}")
# an unclosed opener and the name after it, and a closing tag with no `>`:
# closing either is a fix, not new text
_OPENERS = ("{", "{{", "%{", "%(")
# `.` and `-` only inside a name, so `{name.` → `{name}.` keeps its full stop
_OPENER_NAME = re.compile(r"(?:\w+(?:[.-]\w+)*)?")
_CUT_CLOSING_TAG = re.compile(r"<\\?/[A-Za-z][\w:.-]*(?![\w:.\->])")
# identifiers, quoted strings and single punctuation marks
_CODE_TOKEN = re.compile(
    r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\w+|[^\w\s]"
)
_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
# git lines that change a file in a way a text diff can't show
_REFUSED = (
    ("deleted file mode", "deletes a file"),
    ("old mode", "changes a file mode"),
    ("new mode", "changes a file mode"),
    ("new file mode", "creates a file with a mode"),
    ("rename ", "renames a file"),
    ("copy ", "copies a file"),
    ("similarity index", "renames a file"),
    ("dissimilarity index", "rewrites a file"),
    ("Binary files", "changes a binary file"),
    ("GIT binary patch", "changes a binary file"),
)
_GIT_HEADERS = ("diff --git ", "index ")

Failure = Dict[str, Any]
Result = Dict[str, Any]
# a file and the first and last of its old lines, 1-based
Item = Tuple[str, int, int]


class BadRequest(ValueError):
    """The request on stdin is not valid; `field` names the part that isn't."""

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


@dataclass
class LocaleFile:
    format: str
    syntax: str


@dataclass
class Request:
    diff: str
    files: Optional[List[str]]
    locale_files: Dict[str, LocaleFile]
    entries: str
    items: List[Item] = field(default_factory=list)
    only: Optional[List[str]] = None


@dataclass
class Hunk:
    """One `@@` block; `start` is the 0-based index of its first old line."""

    start: int
    lines: List[Tuple[str, str]] = field(default_factory=list)
    no_newline: bool = False
    old_no_newline: bool = False

    def mark_no_newline(self) -> None:
        """A `\\ No newline` line ends the last line's side, or both for context."""
        tag = self.lines[-1][0]
        self.old_no_newline |= tag != "+"
        self.no_newline |= tag != "-"

    @property
    def old(self) -> List[str]:
        return [text for tag, text in self.lines if tag != "+"]

    @property
    def new(self) -> List[str]:
        return [text for tag, text in self.lines if tag != "-"]


@dataclass
class FileDiff:
    path: str
    created: bool
    hunks: List[Hunk] = field(default_factory=list)


@dataclass
class TextFile:
    """A UTF-8 file as lines without their endings, with what keeps its bytes."""

    lines: List[str]
    bom: bool = False
    ending: str = "\n"
    final_newline: bool = True

    def text(self) -> str:
        body = self.ending.join(self.lines)
        return body + self.ending if self.lines and self.final_newline else body

    def data(self) -> bytes:
        return (codecs.BOM_UTF8 if self.bom else b"") + self.text().encode("utf-8")


def _failure(
    rule: str, file: Optional[str], line: Optional[int], detail: str
) -> Failure:
    return {
        "rule": rule,
        "file": file,
        "line": line,
        "detail": detail[:MAX_DETAIL],
    }


def _clean_path(path: str) -> str:
    while path.startswith("./"):
        path = path[2:]
    return path


# -- the request ---------------------------------------------------------------


def _encodable(text: str) -> bool:
    """False for text holding a lone surrogate, which JSON allows and UTF-8 doesn't."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def parse_request(raw: Any) -> Request:
    """The request, checked; raises `BadRequest` naming the first bad field."""
    if not isinstance(raw, dict):
        raise BadRequest("request")
    for name in raw:
        if name not in _REQUEST_FIELDS:
            raise BadRequest(str(name))
    diff = raw.get("diff")
    if not isinstance(diff, str) or not _encodable(diff):
        raise BadRequest("diff")
    files = raw.get("files")
    if files is not None:
        if not isinstance(files, list) or not all(
            isinstance(p, str) and _encodable(p) for p in files
        ):
            raise BadRequest("files")
        files = [_clean_path(p) for p in files]
    entries = raw.get("entries", KEEP)
    if entries not in (FIX, KEEP):
        raise BadRequest("entries")
    only = raw.get("only")
    if only is not None and (
        not isinstance(only, list)
        or not only
        or any(name not in KINDS for name in only)
        or entries == FIX
    ):
        raise BadRequest("only")
    listed = _locale_files(raw.get("locale_files", []))
    return Request(diff, files, listed, entries, _items(raw.get("items", [])), only)


def _locale_files(raw: Any) -> Dict[str, LocaleFile]:
    if not isinstance(raw, list):
        raise BadRequest("locale_files")
    listed: Dict[str, LocaleFile] = {}
    for item in raw:
        if not isinstance(item, dict) or set(item) - set(_LOCALE_FIELDS):
            raise BadRequest("locale_files")
        path, fmt = item.get("path"), item.get("format")
        syntax = item.get("syntax", "generic")
        if not isinstance(path, str) or not _encodable(path):
            raise BadRequest("locale_files")
        if not isinstance(fmt, str) or fmt not in PARSERS:
            raise BadRequest("locale_files")
        if not isinstance(syntax, str) or syntax not in placeholders.SYNTAXES:
            raise BadRequest("locale_files")
        listed[_clean_path(path)] = LocaleFile(str(fmt), str(syntax))
    return listed


def _line_number(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _items(raw: Any) -> List[Item]:
    if not isinstance(raw, list):
        raise BadRequest("items")
    items: List[Item] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - set(_ITEM_FIELDS):
            raise BadRequest("items")
        path = item.get("file")
        line: Any = item.get("line")
        end_line: Any = item.get("end_line", line)
        if not isinstance(path, str) or not _encodable(path) or "\\" in path:
            raise BadRequest("items")
        if not _line_number(line) or not _line_number(end_line) or end_line < line:
            raise BadRequest("items")
        items.append((_clean_path(path), line, end_line))
    return items


# -- the diff ------------------------------------------------------------------


class _DiffError(Exception):
    def __init__(self, number: int, detail: str) -> None:
        super().__init__(detail)
        self.detail = f"diff line {number}: {detail}"


def _diff_path(value: str, number: int) -> Optional[str]:
    """The path of a `---` or `+++` line, None for `/dev/null`; a timestamp is cut."""
    path = value.split("\t", 1)[0].rstrip(" ")
    if path == "/dev/null":
        return None
    if not path or path.startswith('"'):
        raise _DiffError(number, "a path is empty or quoted")
    if "\\" in path:
        raise _DiffError(number, "a path holds a backslash")
    return path


def parse_diff(text: str) -> List[FileDiff]:
    """The files of a git-style unified diff; raises `_DiffError` on anything else."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [line[:-1] if line.endswith("\r") else line for line in lines]
    files: List[FileDiff] = []
    index = 0
    while index < len(lines):
        line, number = lines[index], index + 1
        if line.startswith(_GIT_HEADERS):
            index += 1
        elif line.startswith("--- "):
            files.append(_file_header(lines, index, files))
            index += 2
        elif line.startswith("@@"):
            if not files:
                raise _DiffError(number, "a hunk comes before its file")
            index = _hunk(lines, index, files[-1])
        elif not line:
            index += 1  # a blank line outside a hunk, such as one after the diff
        else:
            for start, detail in _REFUSED:
                if line.startswith(start):
                    raise _DiffError(number, detail)
            raise _DiffError(number, "the line is not part of a unified diff")
    if not files:
        raise _DiffError(1, "the diff names no file")
    for file_diff in files:
        if not file_diff.hunks:
            raise _DiffError(len(lines), "a file has no hunk")
    return files


def _file_header(lines: List[str], index: int, files: List[FileDiff]) -> FileDiff:
    number = index + 1
    if index + 1 >= len(lines) or not lines[index + 1].startswith("+++ "):
        raise _DiffError(number, "a --- line has no +++ line after it")
    old = _diff_path(lines[index][4:], number)
    new = _diff_path(lines[index + 1][4:], number + 1)
    if new is None:
        raise _DiffError(number, "deletes a file")
    if old is not None and old.startswith("a/") and new.startswith("b/"):
        old, new = old[2:], new[2:]
    elif old is None and new.startswith("b/"):
        new = new[2:]
    if old is not None and old != new:
        raise _DiffError(number, "renames a file")
    path = _clean_path(new)
    if path.startswith("/"):
        raise _DiffError(number, "a path is absolute")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise _DiffError(number, "a path has an empty, . or .. part")
    if any(f.path == path for f in files):
        raise _DiffError(number, "names a file twice")
    return FileDiff(path, created=old is None)


def _file_starts(lines: List[str], index: int) -> bool:
    """Whether a `---` line and a `+++` line after it begin at `index`."""
    return lines[index].startswith("--- ") and any(
        line.startswith("+++ ") for line in lines[index + 1 : index + 2]
    )


def _miscounted(lines: List[str], start: int, counts: Tuple[int, int]) -> _DiffError:
    """The error for the hunk whose header is at `start` when its lines don't match
    the header's `counts`: it names both, the hunk holding the lines up to the next
    header, file or end of the diff."""
    held = [0, 0]
    for index in range(start + 1, len(lines)):
        tag = lines[index][:1]
        if tag not in ("", " ", "-", "+", "\\") or _file_starts(lines, index):
            break
        held[0] += tag not in ("+", "\\")
        held[1] += tag not in ("-", "\\")
    detail = f"the header says -{counts[0]} +{counts[1]}, "
    return _DiffError(start + 1, detail + f"the hunk holds -{held[0]} +{held[1]}")


def _hunk(lines: List[str], index: int, file_diff: FileDiff) -> int:
    """Read the hunk at `index` into `file_diff`; return the index after it."""
    number = index + 1
    match = _HUNK.match(lines[index])
    if match is None:
        raise _DiffError(number, "a hunk header is not @@ -a,b +c,d @@")
    # positions in the new file are counted from the old ones, not read
    old_start = int(match.group(1))
    old_count = 1 if match.group(2) is None else int(match.group(2))
    new_count = 1 if match.group(4) is None else int(match.group(4))
    if old_count == 0 and new_count == 0:
        raise _DiffError(number, "a hunk is empty")
    if file_diff.created and (old_start, old_count) != (0, 0):
        raise _DiffError(number, "a created file's hunk is not @@ -0,0")
    if file_diff.created and file_diff.hunks:
        raise _DiffError(number, "a created file has more than one hunk")
    # `-3,0` inserts after line 3; `-3,2` starts at line 3
    hunk = Hunk(old_start if old_count == 0 else old_start - 1)
    previous = file_diff.hunks[-1] if file_diff.hunks else None
    if previous is not None and hunk.start < previous.start + len(previous.old):
        raise _DiffError(number, "hunks overlap or are out of order")
    if hunk.start < 0:
        raise _DiffError(number, "a hunk starts before line 1")
    header, counts = index, (old_count, new_count)
    old_seen = new_seen = 0
    index += 1
    while old_seen < old_count or new_seen < new_count:
        if index >= len(lines):
            raise _miscounted(lines, header, counts)
        line = lines[index]
        tag, body = (line[:1], line[1:]) if line else (" ", "")
        if tag == "\\" and hunk.lines:
            hunk.mark_no_newline()
        elif tag in (" ", "-", "+"):
            hunk.lines.append((tag, body))
            old_seen += tag != "+"
            new_seen += tag != "-"
            if old_seen > old_count or new_seen > new_count:
                raise _miscounted(lines, header, counts)
        elif line.startswith(("@@", *_GIT_HEADERS)):
            raise _miscounted(lines, header, counts)
        else:
            raise _DiffError(index + 1, "a hunk line starts with no ' ', '-' or '+'")
        index += 1
    while index < len(lines) and lines[index].startswith("\\"):
        hunk.mark_no_newline()
        index += 1
    if (
        index < len(lines)
        and lines[index][:1] in (" ", "-", "+")
        and not _file_starts(lines, index)
    ):
        raise _miscounted(lines, header, counts)
    if not file_diff.created and hunk.old_no_newline != hunk.no_newline:
        # the file keeps its own final newline, so the edit could never match
        raise _DiffError(number, "adds or removes the final newline")
    file_diff.hunks.append(hunk)
    return index


# -- files ---------------------------------------------------------------------


def decode(data: bytes) -> Tuple[Optional[TextFile], int]:
    """The file as lines, or None and the line that isn't UTF-8 or has another ending."""
    bom = data.startswith(codecs.BOM_UTF8)
    body = data[len(codecs.BOM_UTF8) :] if bom else data
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        return None, body.count(b"\n", 0, exc.start) + 1
    parts = text.split("\n")
    final_newline = parts[-1] == ""
    if final_newline:
        parts.pop()
    ended = parts if final_newline else parts[:-1]
    crlf = [part.endswith("\r") for part in ended]
    for number, value in enumerate(crlf[1:], 2):
        if value != crlf[0]:
            return None, number
    ending = "\r\n" if crlf and crlf[0] else "\n"
    lines = [part[:-1] for part in ended] if ending == "\r\n" else list(ended)
    if not final_newline:
        lines.append(parts[-1])
    return TextFile(lines, bom, ending, final_newline or not lines), 0


def _first_difference(have: Sequence[str], want: Sequence[str]) -> int:
    for offset, (got, expected) in enumerate(zip(have, want)):
        if got != expected:
            return offset
    return min(len(have), len(want))


def _swap(
    lines: List[str], hunks: List[Hunk], forward: bool
) -> Tuple[List[str], Optional[int]]:
    """The lines with the hunks applied (`forward`) or reversed, or the 1-based
    line where one doesn't match."""
    out: List[str] = []
    position = shift = 0
    for hunk in hunks:
        want, put = (hunk.old, hunk.new) if forward else (hunk.new, hunk.old)
        start = hunk.start + shift
        if start > len(lines):
            return [], len(lines) + 1
        found = lines[start : start + len(want)]
        if found != want:
            return [], start + _first_difference(found, want) + 1
        out += lines[position:start] + put
        position = start + len(want)
        if not forward:  # the hunks' starts count the lines before the diff
            shift += len(want) - len(put)
    return out + lines[position:], None


def digest(request: Request, before: Sequence[Tuple[str, Optional[bytes]]]) -> str:
    """The first hex characters of the SHA-256 of the request and each file before it.

    The diff comes first, then the options that pick the rules, so a digest from
    a check with other rules doesn't verify. Items join the options only when
    there are some, and so does `only`, so a request without them keeps its digest.
    """
    listed = sorted((p, f.format, f.syntax) for p, f in request.locale_files.items())
    files = None if request.files is None else sorted(request.files)
    options: List[Any] = [files, listed, request.entries]
    if request.items:
        options.append(sorted(request.items))
    if request.only:
        options.append(sorted(set(request.only)))
    hasher = hashlib.sha256(request.diff.encode("utf-8"))
    hasher.update(json.dumps(options).encode("utf-8"))
    for path, data in before:
        state = "-" if data is None else hashlib.sha256(data).hexdigest()
        hasher.update(f"\0{path}\0{state}".encode("utf-8"))
    return hasher.hexdigest()[:DIGEST_CHARS]


def _guard(repo: Path, path: str) -> Optional[str]:
    """Why the diff may not name `path`, or None."""
    try:
        guard_path(repo, path, written=False)
    except PathRefused as exc:
        return f"the path is refused ({exc.code})"
    return None


def _drop_bom(file_diff: FileDiff) -> None:
    """Drop a BOM that starts line 1 in the hunks, as `decode` drops the file's."""
    hunk = file_diff.hunks[0]
    if hunk.start != 0:
        return
    for side in (" -", " +"):
        index = next((i for i, (tag, _) in enumerate(hunk.lines) if tag in side), None)
        if index is not None and hunk.lines[index][1].startswith("\ufeff"):
            tag, text = hunk.lines[index]
            hunk.lines[index] = (tag, text[1:])


def _listed(repo: Path, path: str, request: Request) -> Optional[LocaleFile]:
    """The locale file `path` is: listed as written, or listed as the same file."""
    if path in request.locale_files or not (repo / path).is_file():
        return request.locale_files.get(path)
    for other, listed in request.locale_files.items():
        try:
            if os.path.samefile(repo / path, repo / other):
                return listed
        except OSError:
            continue
    return None


def _created(file_diff: FileDiff) -> TextFile:
    hunk = file_diff.hunks[0]
    return TextFile(hunk.new, final_newline=not hunk.no_newline or not hunk.new)


# -- line rules ----------------------------------------------------------------


def _replacements(hunk: Hunk) -> Iterator[Tuple[int, str, Optional[str]]]:
    """Each removed line (old line number, text) with the added line in its place."""
    number = hunk.start + 1
    removed: List[Tuple[int, str]] = []
    added: List[str] = []
    for tag, text in hunk.lines + [(" ", "")]:
        if (tag == "-" and added) or (tag == " " and (removed or added)):
            for position, (line, old) in enumerate(removed):
                yield line, old, added[position] if position < len(added) else None
            removed, added = [], []
        if tag == "-":
            removed.append((number, text))
        elif tag == "+":
            added.append(text)
        number += tag != "+"


def _added_lines(hunk: Hunk) -> Iterator[Tuple[int, None, str]]:
    """Each added line with no removed line in its place, numbered as the old
    line it comes before, in the form of a replacement with no old text."""
    number = hunk.start + 1
    unpaired = 0  # the removed lines of the current run no added line replaced
    previous = " "
    for tag, text in hunk.lines:
        if tag == "+" and unpaired:
            unpaired -= 1
        elif tag == "+":
            yield number, None, text
        elif tag == "-":
            unpaired = unpaired + 1 if previous == "-" else 1
            number += 1
        else:
            unpaired = 0
            number += 1
        previous = tag


def _keeps_tokens(old: str, new: str) -> bool:
    remaining = iter(_CODE_TOKEN.findall(new))
    return all(part in remaining for part in _CODE_TOKEN.findall(old))


def _exempt_lines(file_diff: FileDiff, items: List[Item]) -> Set[int]:
    """Each item's lines, up to the end of the run of removed lines holding its
    first line, so a range can't reach past its own run."""
    removed = {n for hunk in file_diff.hunks for n, _, _ in _replacements(hunk)}
    exempt: Set[int] = set()
    for path, first, last in items:
        if path != file_diff.path:
            continue
        number = first
        while number <= last and number in removed:
            exempt.add(number)
            number += 1
    return exempt


def _line_failures(file_diff: FileDiff, items: List[Item]) -> List[Failure]:
    """A replaced line keeps its tokens, and none is removed, outside the items."""
    exempt = _exempt_lines(file_diff, items)
    found: List[Failure] = []
    for hunk in file_diff.hunks:
        for number, old, new in _replacements(hunk):
            if number in exempt:
                continue
            if new is None:
                detail = "a line is removed with no replacement"
            elif not _keeps_tokens(old, new):
                detail = "a replaced line loses or changes a token"
            else:
                continue
            found.append(_failure("lines", file_diff.path, number, detail))
    return found


def _separator_failures(file_diff: FileDiff, opens: bool) -> List[Failure]:
    """With `keep`, an existing line may only gain the comma an insertion needs,
    or, when `opens`, open an empty object or list (`{}` to `{`) to take its
    first entries."""
    found: List[Failure] = []
    for hunk in file_diff.hunks:
        for number, old, new in _replacements(hunk):
            if new is None or not _only_separated(old.rstrip(), new.rstrip(), opens):
                detail = "an existing line changes beyond a separator"
                found.append(_failure("entries", file_diff.path, number, detail))
    return found


def _only_separated(old: str, new: str, opens: bool) -> bool:
    if new == old + ",":
        return True
    # an empty object or list opens to take its first entries; allowed only
    # when the file parsed before, so its entries show nothing existing changed
    return opens and old.endswith(("{}", "[]")) and new == old[:-1]


def note_holder(fmt: str, entry: Entry) -> Tuple[Optional[str], str, int]:
    """What holds `entry`'s note: the array of an Android item, the unit of an
    XLIFF segment (the unit's line tells two units apart), else the string."""
    item = _ITEM_KEY.fullmatch(entry.key)
    if item and fmt == android_parser.FORMAT:
        return entry.context, item[1] + "[]", 0
    if item and fmt == xliff_parser.FORMAT:
        return entry.context, item[1] + "[]", entry.line
    return entry.context, entry.key, 0


def _bare(fields: Fields, line: str) -> str:
    """`line` without its note and limit parts and what may come with them."""
    for pattern in (fields.note, fields.limit, fields.extra):
        if pattern is not None:
            line = pattern.sub("", line)
    return line


def _only_line_failures(
    file_diff: FileDiff, fmt: str, old: _ByKey, new: _ByKey
) -> List[Failure]:
    """With `only`: an added line holds nothing but `fmt`'s note and limit parts
    (and what may come with them), a changed line differs only in those, a
    removed line holds only such parts, and no line holds a line break of its
    own. Each part added, filled or replaced by another, on its line or by the
    added line that replaces its removed line, is the one a string gains, and
    each string that gains a field has one; a note of several lines may be
    replaced by as many lines or fewer. A part belongs to the string after it in
    a format whose notes come first, else to the one before it, and an Android
    array or XLIFF 2.0 unit is one string. Each failure names that string's key
    when there is one."""
    fields = FIELDS.get(fmt, NO_FIELDS)
    # a STRUCTURED_JSON object's fields belong to it wherever they sit in it
    order = sorted(old.values(), key=lambda e: e.first_line or e.line)
    starts = [e.first_line or e.line for e in order]
    filled: Dict[Tuple[str, Any], Entry] = {}
    for key, entry in new.items():
        prior = old[key]
        for kind in KINDS:
            value = getattr(entry, kind)
            if value is not None and value != getattr(prior, kind):
                filled.setdefault((kind, note_holder(fmt, prior)), prior)
    found: List[Failure] = []
    gained: Counter[Tuple[str, Any]] = Counter()
    lost: Counter[Tuple[str, Any]] = Counter()
    where: Dict[Tuple[str, Any], Tuple[int, Optional[Entry]]] = {}
    failed: Set[Any] = set()  # the holders a line failure already names

    def flag(number: int, owner: Optional[Entry], detail: str) -> None:
        named = detail if owner is None else f"{detail}: {owner.key}"
        found.append(_failure("entries", file_diff.path, number, named))

    for hunk in file_diff.hunks:
        # in diff order: an added line before the removed line it comes before
        changes = heapq.merge(
            _added_lines(hunk), _replacements(hunk), key=lambda change: change[0]
        )
        for number, was, now in changes:
            if fields.before:
                at = bisect.bisect_left(starts, number)
                owner = order[at] if at < len(order) else None
            else:
                at = bisect.bisect_right(starts, number - (was is None))
                owner = order[at - 1] if at else None
            held = None if owner is None else note_holder(fmt, owner)
            # a parser that splits lines at `\r` or U+2028 reads more lines here
            if now is not None and len(now.splitlines()) > 1:
                detail = "a line holds a line break"
            elif was is None and _bare(fields, now or "").strip():
                detail = "an added line holds more than a note or limit"
            elif was is not None and (
                _bare(fields, was).strip() or not was.strip()
                if now is None
                else _bare(fields, was) != _bare(fields, now)
            ):
                detail = "an existing line changes beyond a note or limit"
            else:
                detail = None
            if detail is not None:
                flag(number, owner, detail)
                failed.add(held)
                continue
            for kind, part in (("note", fields.note), ("limit", fields.limit)):
                if part is None:
                    continue
                kept = Counter(part.findall(was or ""))
                written = Counter(part.findall(now or ""))
                gained[kind, held] += sum((written - kept).values())
                lost[kind, held] += sum((kept - written).values())
                where.setdefault((kind, held), (number, owner))
    for holder, count in gained.items():
        if count and (count > max(1, lost[holder]) or holder not in filled):
            flag(*where[holder], f"a {holder[0]} is added where no string gains one")
    for holder, count in lost.items():
        if count and not gained[holder]:
            flag(*where[holder], f"a {holder[0]} is removed")
    for holder, entry in filled.items():
        if holder[1] in failed:
            continue
        if not gained[holder]:
            flag(entry.line, entry, f"the {holder[0]} is not written at the string")
        elif getattr(entry, holder[0]) is not None and not lost[holder]:
            flag(*where[holder], f"a {holder[0]} is added to the one the string has")
    return found


# -- locale rules --------------------------------------------------------------


def _parse(fmt: str, text: str) -> Union[List[Entry], ParseError]:
    try:
        return PARSERS[fmt](text)
    except ParseError as exc:
        return exc
    except RecursionError:
        return ParseError("nested too deep", 1)


def _key(entry: Entry) -> Tuple[Optional[str], str]:
    return entry.context, entry.key


def _texts(entry: Entry) -> List[str]:
    texts = list(entry.plurals.values()) if entry.plurals else [entry.text]
    return texts + [entry.source or "", entry.source_plural or ""]


def _stored(entry: Entry) -> Tuple[str, Dict[str, str], str, str]:
    """What Transifex stores for `entry`, its plurals by category."""
    return entry.text, entry.plurals, entry.source or "", entry.source_plural or ""


def _marks(entry: Entry) -> Tuple[Optional[str], Optional[int], Tuple[str, ...]]:
    """What `keep` keeps of an existing entry besides its text."""
    return entry.note, entry.limit, entry.flags


def _pairs(old: Entry, new: Entry) -> List[Tuple[str, str]]:
    """Each old text with the new text in its place: a plural by its category,
    a mistyped name with the category it became."""
    if old.plurals and new.plurals:
        gone = [name for name in old.plurals if name not in new.plurals]
        gained = [name for name in new.plurals if name not in old.plurals]
        names = [(name, name) for name in old.plurals if name in new.plurals]
        names += zip(gone, gained)
        pairs = [(old.plurals[before], new.plurals[after]) for before, after in names]
    else:
        pairs = [(old.text, new.text)]
    return pairs + [
        (old.source or "", new.source or ""),
        (old.source_plural or "", new.source_plural or ""),
    ]


def _syntax(listed: LocaleFile, entry: Entry) -> str:
    return (
        placeholders.po_syntax(entry.flags)
        if listed.format == po_parser.FORMAT
        else listed.syntax
    )


def _icu_words(message: icu_parser.Message) -> str:
    """The text of an ICU message: no argument, selector, style or `#`, and a
    space where each argument and branch was."""
    words: List[str] = []
    stack: List[Iterator[icu_parser.Node]] = [iter(message.nodes)]
    while stack:
        for node in stack[-1]:
            if isinstance(node, icu_parser.Text):
                words.append(node.value)
            elif isinstance(node, icu_parser.Argument):
                stack.extend(iter(b.nodes) for b in reversed(node.branches))
                break
        else:
            stack.pop()
    return " ".join(words)


def _without_tokens(text: str, syntax: str) -> str:
    """`text` with a space for each token and malformed token of its syntax.

    An unclosed opener takes the name after it, and a closing tag with no `>`
    is malformed, so `{name` and `{name}` compare equal."""
    tokens = placeholders.extract(text, syntax)
    spans = [(t.start, t.end) for t in tokens.tokens]
    if syntax != "icu":
        for error in tokens.errors:
            end = error.end
            name = _OPENER_NAME.match(text, end)
            if text[error.start : error.end] in _OPENERS and name is not None:
                end = name.end()
            spans.append((error.start, end))
        spans += [
            (found.start(), found.end()) for found in _CUT_CLOSING_TAG.finditer(text)
        ]
    kept: List[str] = []
    position = 0
    for start, end in sorted(spans):
        if start > position:
            kept.append(text[position:start])
        position = max(position, end)
    return " ".join(kept + [text[position:]])


def _unescape(match: re.Match[str]) -> str:
    """The character an escape stands for; `\\n`, `\\r` and `\\t` are a space."""
    escape = match.group()
    if escape.startswith("&"):
        return html.unescape(escape)
    if len(escape) == 6:
        return chr(int(escape[2:], 16))
    return " " if escape[1] in "nrt" else escape[1]


def words(
    text: str, syntax: str, icu: bool, structure: str = "", xliff: bool = False
) -> str:
    """What must stay equal in a fix: the words of the text, each escape read
    as the character it stands for. Tokens, tags, braces, quotes, whitespace
    and the `structure` characters only separate words, so a fix may move a
    space but not join, split or change a word. With `icu`, the message parses
    and only its text counts; otherwise an ICU text also loses its simple
    arguments, `#` and commas, so a fix of a broken message compares as words too.
    """
    if icu:
        text = _without_tokens(
            _icu_words(placeholders.parse_icu(text, xliff)), "generic"
        )
    elif syntax == "icu":
        text = _without_tokens(_SIMPLE_ARGUMENT.sub(" ", text), "generic")
        structure += "#,"
    else:
        text = _without_tokens(text, syntax)
    text = _NOT_WORD.sub(" ", _ESCAPE.sub(_unescape, text))
    return " ".join(text.translate({ord(c): " " for c in structure}).split())


def _same_words(old: str, new: str, syntax: str, xliff: bool = False) -> bool:
    icu = (
        syntax == "icu"
        and not placeholders.parse_icu(old, xliff).errors
        and not placeholders.parse_icu(new, xliff).errors
    )
    return words(old, syntax, icu, xliff=xliff) == words(new, syntax, icu, xliff=xliff)


def _malformed(text: str, syntax: str, xliff: bool = False) -> bool:
    message = placeholders.parse_icu(text, xliff) if syntax == "icu" else None
    if placeholders.extract(text, syntax, message).errors:
        return True
    return message is not None and bool(message.errors)


def _categories_kept(old: Entry, new: Entry) -> bool:
    """Same kind and categories; a name that is no category may become a missing one."""
    if bool(old.plurals) != bool(new.plurals):
        return False
    before, after = set(old.plurals), set(new.plurals)
    gone, gained = before - after, after - before
    mistyped = all(name not in CATEGORIES for name in gone)
    # renamed, never dropped: removing a plural form deletes its text
    return mistyped and len(gained) == len(gone) and gained <= set(CATEGORIES)


def _entry_failures(
    path: str,
    listed: LocaleFile,
    entries: str,
    before: List[Entry],
    after: List[Entry],
) -> List[Failure]:
    old = {_key(e): e for e in before}
    new = {_key(e): e for e in after}
    found: List[Failure] = []
    for key, entry in old.items():
        if key not in new:
            detail = "an existing entry is removed or its key changed"
            found.append(_failure("entries", path, entry.line, detail))
        elif entries == KEEP and _stored(new[key]) != _stored(entry):
            detail = "an existing entry's text changes"
            found.append(_failure("entries", path, new[key].line, detail))
        elif entries == KEEP and _marks(new[key]) != _marks(entry):
            detail = "an existing entry's note, limit or flags change"
            found.append(_failure("entries", path, new[key].line, detail))
        elif entries == FIX and not _categories_kept(entry, new[key]):
            detail = "an entry's plural categories change"
            found.append(_failure("entries", path, new[key].line, detail))
    if entries == FIX:
        for key, entry in new.items():
            if key not in old:
                found.append(_failure("entries", path, entry.line, "an entry is added"))
    # the new text: with `keep` the added entries, with `fix` the changed ones
    for key, entry in new.items():
        if entries == KEEP and key in old:
            continue
        if entries == FIX and (key not in old or _stored(entry) == _stored(old[key])):
            continue
        syntax = _syntax(listed, entry)
        xliff = listed.format == xliff_parser.FORMAT
        if entries == FIX and not all(
            _same_words(a, b, syntax, xliff) for a, b in _pairs(old[key], entry)
        ):
            detail = "needs new text: a word changes"
            found.append(_failure("no-new-text", path, entry.line, detail))
        if any(_malformed(text, syntax, xliff) for text in _texts(entry) if text):
            detail = "a token is malformed after the fix"
            found.append(_failure("placeholders", path, entry.line, detail))
    return found


def _only_failures(
    path: str, only: Sequence[str], old: _ByKey, new: _ByKey
) -> List[Failure]:
    """The failures of a diff that may only give a string a note or limit, or
    replace the one it has: the same entries in the same order with the same
    texts, and each field in `only` changed only to a value (an empty note or an
    invalid limit is none), and none of a string the notes listing leaves alone
    (`Entry.left_alone`). Each names its key."""
    found = [
        (e, "an entry is removed or its key changed")
        for key, e in old.items()
        if key not in new
    ]
    found += [(e, "an entry is added") for key, e in new.items() if key not in old]
    kept = [key for key in new if key in old]
    if not found and list(old) != kept:
        first = next(key for key, was in zip(kept, old) if key != was)
        found.append((new[first], "the entries change order"))
    for key in kept:
        was, entry = old[key], new[key]
        if _stored(entry) != _stored(was):
            found.append((entry, "an entry's text changes"))
        if entry.note != was.note and (
            "note" not in only or entry.note is None or was.left_alone
        ):
            found.append((entry, "the note changes"))
        if (entry.limit or entry.bad_limit) != (was.limit or was.bad_limit) and (
            "limit" not in only
            or entry.limit is None
            or entry.bad_limit is not None
            or was.left_alone
        ):
            found.append((entry, "the limit changes"))
    return [
        _failure("entries", path, e.line, f"{detail}: {e.key}") for e, detail in found
    ]


def _unparsed_word_failures(file_diff: FileDiff, listed: LocaleFile) -> List[Failure]:
    """In a file that didn't parse, each hunk's changed lines compare as words."""
    structure = _STRUCTURE.get(listed.format, "")
    found: List[Failure] = []
    for hunk in file_diff.hunks:
        removed = [(number, old) for number, old, _ in _replacements(hunk)]
        added = [t for tag, t in hunk.lines if tag == "+"]
        old = words("\n".join(t for _, t in removed), listed.syntax, False, structure)
        new = words("\n".join(added), listed.syntax, False, structure)
        if old != new:
            line = removed[0][0] if removed else hunk.start + 1
            detail = "needs new text: a word changes"
            found.append(_failure("no-new-text", file_diff.path, line, detail))
    return found


_EMPTY_JSON = re.compile(r"\{\s*\}")
_EMPTY_YAML = re.compile(r"([\w.-]+):\s*\{\s*\}")


def _opens_empty(before: str, after: str) -> bool:
    """A file that is only an empty object (`{}`, `{ }`, or YAML `fr: {}`)
    taking its first entries: with no line to keep, it may be rewritten,
    keeping its YAML root key."""
    text = before.lstrip("\ufeff").strip()
    if _EMPTY_JSON.fullmatch(text):
        return True
    root = _EMPTY_YAML.fullmatch(text)
    first = next((line for line in after.splitlines() if line.strip()), "")
    return root is not None and first.lstrip("\ufeff").startswith(root.group(1) + ":")


def _locale_failures(
    file_diff: FileDiff,
    listed: LocaleFile,
    entries: str,
    only: Optional[Sequence[str]],
    before: Optional[TextFile],
    after: TextFile,
) -> List[Failure]:
    path = file_diff.path
    new = _parse(listed.format, after.text())
    if isinstance(new, ParseError):
        detail = f"does not parse after the diff ({new.rule})"
        return [_failure("parses", path, new.line, detail)]
    old = [] if before is None else _parse(listed.format, before.text())
    found: List[Failure] = []
    if only is not None:
        if isinstance(old, ParseError):
            detail = f"does not parse before the diff ({old.rule})"
            return [_failure("parses", path, old.line, detail)]
        before_keys = {_key(e): e for e in old}
        after_keys = {_key(e): e for e in new}
        return _only_failures(path, only, before_keys, after_keys) or (
            _only_line_failures(file_diff, listed.format, before_keys, after_keys)
        )
    if not isinstance(old, ParseError):
        found = _entry_failures(path, listed, entries, old, new)
    elif entries == FIX:
        # the file didn't parse before the diff: its entries can't be compared
        found = _unparsed_word_failures(file_diff, listed)
    if (
        entries == KEEP
        and before is not None
        and not (old == [] and _opens_empty(before.text(), after.text()))
    ):
        found += _separator_failures(file_diff, not isinstance(old, ParseError))
    return found


# -- the commands --------------------------------------------------------------


def _failed(failures: List[Failure]) -> Result:
    order = {rule: index for index, rule in enumerate(RULES + (APPLIED,))}
    failures = sorted(failures, key=lambda f: order[f["rule"]])
    return {
        "ok": False,
        "failures": failures[:MAX_FAILURES],
        "failures_more": max(len(failures) - MAX_FAILURES, 0),
    }


def check(request: Request, repo: Path = Path(".")) -> Result:
    """Run the rules on the diff and the files as they are; the digest when all pass."""
    try:
        files = parse_diff(request.diff)
    except _DiffError as exc:
        return _failed([_failure("diff", None, None, exc.detail)])
    failures = [
        _failure("diff", f.path, None, reason)
        for f in files
        for reason in [_guard(repo, f.path)]
        if reason is not None
    ]
    if failures:
        return _failed(failures)
    if request.files is not None:
        allowed = set(request.files)
        failures += [
            _failure("files", f.path, None, "the file is not one the diff may change")
            for f in files
            if f.path not in allowed
        ]
    before_bytes: List[Tuple[str, Optional[bytes]]] = []
    for file_diff in files:
        data, found = _check_file(repo, file_diff, request)
        failures += found
        before_bytes.append((file_diff.path, data))
    if failures:
        return _failed(failures)
    per_file = [
        {
            "file": f.path,
            "added": sum(tag == "+" for h in f.hunks for tag, _ in h.lines),
            "removed": sum(tag == "-" for h in f.hunks for tag, _ in h.lines),
        }
        for f in files
    ]
    return {
        "ok": True,
        "digest": digest(request, before_bytes),
        "counts": {
            "files": len(files),
            "added": sum(p["added"] for p in per_file),
            "removed": sum(p["removed"] for p in per_file),
        },
        "per_file": per_file[:MAX_PER_FILE],
        "per_file_more": max(len(per_file) - MAX_PER_FILE, 0),
    }


def _check_file(
    repo: Path, file_diff: FileDiff, request: Request
) -> Tuple[Optional[bytes], List[Failure]]:
    """The file's bytes before the diff and the failures of the rules after `files`."""
    path = file_diff.path
    full = repo / path
    listed = _listed(repo, path, request)
    if request.only is not None and (listed is None or file_diff.created):
        detail = (
            "`only` needs the file in locale_files"
            if listed is None
            else "`only` allows no new file"
        )
        return None, [_failure("entries", path, None, detail)]
    if file_diff.created:
        if full.exists() or full.is_symlink():
            return None, [_failure("stale", path, None, "the file to create exists")]
        after = _created(file_diff)
        if listed is None:
            return None, []
        return None, _locale_failures(
            file_diff, listed, request.entries, None, None, after
        )
    if not full.is_file():
        return None, [_failure("stale", path, None, "the file does not exist")]
    data = full.read_bytes()
    before, bad_line = decode(data)
    if before is None:
        detail = "the file is not UTF-8 or mixes line endings"
        return data, [_failure("encoding", path, bad_line, detail)]
    if before.bom:
        _drop_bom(file_diff)
    lines, stale_line = _swap(before.lines, file_diff.hunks, True)
    if stale_line is not None:
        detail = "a hunk does not match the file"
        return data, [_failure("stale", path, stale_line, detail)]
    after = replace(before, lines=lines)
    if listed is None:
        return data, _line_failures(file_diff, request.items)
    return data, _locale_failures(
        file_diff, listed, request.entries, request.only, before, after
    )


def verify(request: Request, expected: str, repo: Path = Path(".")) -> Result:
    """Reverse-apply the diff to the files as they are; ok when the digest matches."""
    try:
        files = parse_diff(request.diff)
    except _DiffError as exc:
        return _failed([_failure("diff", None, None, exc.detail)])
    failures: List[Failure] = []
    before_bytes: List[Tuple[str, Optional[bytes]]] = []
    for file_diff in files:
        data, line = _before(repo, file_diff)
        if line is not None:
            detail = "the file does not hold the checked diff"
            failures.append(_failure(APPLIED, file_diff.path, line or None, detail))
        before_bytes.append((file_diff.path, data))
    if failures:
        return _failed(failures)
    if digest(request, before_bytes) != expected:
        detail = "the files changed outside the checked diff"
        return _failed([_failure(APPLIED, None, None, detail)])
    return {"ok": True}


def _before(repo: Path, file_diff: FileDiff) -> Tuple[Optional[bytes], Optional[int]]:
    """The file's bytes before the diff, rebuilt, or the line that doesn't match.

    A line of 0 is a mismatch with no line: a missing or refused file.
    """
    if _guard(repo, file_diff.path) is not None:
        return None, 0
    full = repo / file_diff.path
    if not full.is_file():
        return None, 0
    data = full.read_bytes()
    if file_diff.created:
        want = _created(file_diff)
        if data == want.data():
            return None, None
        have, bad_line = decode(data)
        if have is None:
            return None, bad_line
        return None, _first_difference(have.lines, want.lines) + 1
    now, bad_line = decode(data)
    if now is None:
        return None, bad_line
    if now.bom:
        _drop_bom(file_diff)
    lines, line = _swap(now.lines, file_diff.hunks, False)
    if line is not None:
        return None, line
    return replace(now, lines=lines).data(), None


def main() -> None:
    args = sys.argv[1:]
    if args == ["check"]:
        expected = None
    elif len(args) == 3 and args[:2] == ["verify", "--digest"]:
        expected = args[2]
    else:
        fail("usage")
    try:
        raw = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        fail("bad input", field="request")
    try:
        request = parse_request(raw)
    except BadRequest as exc:
        fail("bad input", field=exc.field)
    if expected is None:
        result = check(request)
        message = "the diff does not pass the check"
    else:
        result = verify(request, expected)
        message = "the files do not equal the checked diff"
    if result["ok"]:
        ok(result)
    fail(message, **result)


if __name__ == "__main__":
    run(main)
