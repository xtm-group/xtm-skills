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
from functools import partial
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    FrozenSet,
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
import xml_reader  # noqa: E402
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
# the most branch choices a fix of one message is compared by
MAX_RENDERS = 64

# each format's parser; Android files are read as source files, so strings
# marked `translatable="false"` are entries too; a JSON plural Transifex refuses
# is read, as a fix changes it: the check fails one the diff adds or changes
PARSERS: Dict[str, Callable[[str], List[Entry]]] = {
    **{
        fmt: partial(json_parser.parse_text, fmt=fmt, strict=False)
        for fmt in json_parser.FORMATS
    },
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
    # the note is a `description` in the string's `@<key>` object; a diff that
    # adds one is checked whole (NOTES_APART), so this tells only where it goes
    json_parser.ARB: Fields(
        re.compile(r'(?:,\s?)?"description"\s*:\s*(?:"(?:[^"\\]|\\.)*"|null)'),
        None,
        None,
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
# A file's content apart from its notes: what may not change, and where the
# notes sit, so none is removed. Raises ValueError when the text can't be read.
_Apart = Tuple[Any, FrozenSet[Any]]
_STRINGS_PUNCT = frozenset("=;")


_ASCII_SPACE = frozenset(" \t\r\n\f\v")


def _strings_apart(text: str) -> _Apart:
    """A `.strings` file as its tokens, and each note by the token index it
    comes before and its place among the notes there, so a note taken from a
    stack of them shows: a note is a `/* */` comment alone on its lines where a
    statement may start (a `//` comment between keeps that place); any other
    comment is a token, so it can't change either. Only ASCII space separates
    tokens."""
    tokens, notes, _ = _strings_scan(text)
    return tokens, frozenset(notes)


def _strings_note_lines(text: str) -> Set[int]:
    """The lines a `.strings` file's notes sit on, 1-based."""
    return _strings_scan(text)[2]


def _strings_scan(text: str) -> Tuple[List[str], Set[Tuple[int, int]], Set[int]]:
    tokens: List[str] = []
    notes: Set[Tuple[int, int]] = set()
    note_lines: Set[int] = set()
    stacked: Counter[int] = Counter()  # the notes before each token
    pos, size = 0, len(text)
    line_clear = True  # nothing but space since the last line break
    statement_next = True  # a statement may start here
    while pos < size:
        char = text[pos]
        if char in _ASCII_SPACE:
            line_clear = line_clear or char == "\n"
            pos += 1
            continue
        if text.startswith("/*", pos):
            end = text.find("*/", pos + 2) + 2
            if end < 2:
                raise ValueError("a comment is not closed")
            after = end
            while after < size and text[after] in " \t\r":
                after += 1
            alone = after == size or text[after] == "\n"
            if line_clear and statement_next and alone:
                notes.add((len(tokens), stacked[len(tokens)]))
                stacked[len(tokens)] += 1
                first = text.count("\n", 0, pos) + 1
                note_lines.update(range(first, first + text.count("\n", pos, end) + 1))
            else:
                tokens.append(text[pos:end])
            pos = end
        elif text.startswith("//", pos):
            end = text.find("\n", pos)
            end = size if end < 0 else end
            tokens.append(text[pos:end])
            pos = end
        elif char == '"':
            end = pos + 1
            while end < size and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            if end >= size:
                raise ValueError("a string is not closed")
            tokens.append(text[pos : end + 1])
            statement_next = False
            pos = end + 1
        elif char in _STRINGS_PUNCT:
            tokens.append(char)
            statement_next = char == ";"
            pos += 1
        else:
            end = pos
            while end < size and not (
                text[end] in _ASCII_SPACE
                or text[end] in _STRINGS_PUNCT
                or text[end] in '"/'
            ):
                end += 1
            end = max(end, pos + 1)
            tokens.append(text[pos:end])
            statement_next = False
            pos = end
        line_clear = False
    return tokens, notes, note_lines


def _unique_keys(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    """A JSON object's members; a key written twice makes the text unreadable,
    as a later copy would hide what the earlier one holds."""
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ValueError("a key appears twice in the same object")
    return members


def _json_object(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_unique_keys)


def _without_field(
    members: Dict[str, Any],
    name: str,
    holds_note: Callable[[str], bool],
    drop_empty: bool,
) -> Tuple[Dict[str, Any], FrozenSet[str]]:
    """`members` with field `name` taken out of each object member whose key
    `holds_note` and where the field is text (a note) or null (no note yet),
    an empty object dropped when `drop_empty` (so `{}` and no object are the
    same), and the keys that had a note. A field that is neither, or on a key
    that holds no note, stays, so adding or changing it changes the file."""
    bare: Dict[str, Any] = {}
    had = set()
    for key, value in members.items():
        if isinstance(value, dict) and holds_note(key):
            field = value.get(name, False)
            if isinstance(field, str):
                had.add(key)
            if isinstance(field, str) or field is None:
                value = {k: v for k, v in value.items() if k != name}
        if drop_empty and value == {} and holds_note(key):
            continue
        bare[key] = value
    return bare, frozenset(had)


def _xcstrings_apart(text: str) -> _Apart:
    """An `.xcstrings` file without each string's `comment`, and the strings
    that have one."""
    root = _json_object(text)
    strings = root.get("strings") if isinstance(root, dict) else None
    if not isinstance(strings, dict):
        return json.dumps(root, sort_keys=True), frozenset()
    bare, notes = _without_field(strings, "comment", lambda key: True, False)
    return json.dumps({**root, "strings": bare}, sort_keys=True), notes


def _resx_apart(text: str) -> _Apart:
    """A `.resx` file's elements without the `comment` of each `data`, and the
    `data` names that have one."""
    try:
        document = xml_reader.parse(text)
    except ParseError as exc:
        raise ValueError(exc.rule) from None
    notes = set()

    def outer_end(element: xml_reader.Element) -> int:
        if document.text.startswith("/>", element.inner_start - 2):
            return element.inner_start
        return document.text.find(">", element.inner_end) + 1

    def own_text(element: xml_reader.Element) -> List[str]:
        """The text between an element's children, comments included."""
        pos, parts = element.inner_start, []
        for child in element.children:
            parts.append(document.text[pos : child.start].strip())
            pos = outer_end(child)
        parts.append(document.text[pos : element.inner_end].strip())
        return [part for part in parts if part]

    def shape(element: xml_reader.Element) -> Any:
        comments = element.find_all("comment") if element.tag == "data" else []
        note = comments[0] if comments else None  # a second one is no note
        if note is not None and "<" in document.inner(note):
            note = None  # markup or an XML comment in it: no note
        if note is not None:
            notes.add(element.attrs.get("name"))
        children = [shape(child) for child in element.children if child is not note]
        inner = own_text(element) if element.children else document.inner(element)
        return element.tag, sorted(element.attrs.items()), inner, children

    # the declaration, processing instructions and comments around the root
    # stay as written
    root = document.root
    around = (document.text[: root.start], document.text[outer_end(root) :])
    return (around, shape(root)), frozenset(notes)


def _arb_apart(text: str) -> _Apart:
    """An ARB file without the `description` of each `@<key>` object of a
    string (an empty object goes too), and the keys that have one."""
    root = _json_object(text)  # an object: the ARB parser read it first
    meta = {k: v for k, v in root.items() if k.startswith("@") and k[1:2] != "@"}
    bare, notes = _without_field(
        meta, "description", lambda key: isinstance(root.get(key[1:]), str), True
    )
    rest = {k: v for k, v in root.items() if k not in meta}
    return json.dumps({**rest, **bare}, sort_keys=True), frozenset(k[1:] for k in notes)


# formats whose notes belong to a string by its key or place, not by line: with
# `only` (just `["note"]` for a format with no parser here) a diff may only add,
# fill or replace notes, and the file apart from its notes must stay the same;
# which string a note goes to is not checked for the formats with no parser here
NOTES_APART: Dict[str, Callable[[str], _Apart]] = {
    "STRINGS": _strings_apart,
    "STRINGS_UTF8": _strings_apart,
    "STRINGS_KEY": _strings_apart,
    "XCSTRINGS": _xcstrings_apart,
    "RESX": _resx_apart,
    "RESX_KEY": _resx_apart,
    json_parser.ARB: _arb_apart,
}
# the JSON formats whose notes are compared parsed, and the member that holds a
# note: a diff must also keep every line but a note's as it was written, so the
# file is not reformatted or reordered while its content stays the same
_JSON_NOTE_MEMBER = {
    "XCSTRINGS": re.compile(r'\s*"comment"\s*:\s*"(?:[^"\\]|\\.)*"(?:\s*,)?\s*'),
    json_parser.ARB: re.compile(
        r'\s*"description"\s*:\s*(?:"(?:[^"\\]|\\.)*"|null)(?:\s*,)?\s*'
    ),
}
_DANGLING_COMMA = re.compile(r",(\s*[}\]])")
# how a file's name ends (an extension) or what it is, in the formats no parser
# here reads and in ARB (JSON that only its `@` keys tell apart): the format
# named for a file must fit it (a UWP project keeps its RESX in `.resw` files)
_NAME_ENDINGS: Dict[str, Union[str, Tuple[str, ...]]] = {
    "STRINGS": ".strings",
    "STRINGS_UTF8": ".strings",
    "STRINGS_KEY": ".strings",
    "XCSTRINGS": ".xcstrings",
    "RESX": (".resx", ".resw"),
    "RESX_KEY": (".resx", ".resw"),
    "STRINGSDICT": ".stringsdict",
    "PROPERTIES": ".properties",
    "CHROME": "messages.json",
    "PHP_ARRAY": ".php",
    json_parser.ARB: ".arb",
}
# the formats with no parser here that a skill still gives notes or fixes line
# by line, on a best effort basis
BEST_EFFORT = tuple(fmt for fmt in _NAME_ENDINGS if fmt not in PARSERS)
# a fixed line of a format with no parser here, whole: what comes before its
# value, the value (group `value`, a string's text inside its quotes, or the
# text of an XML element) and what comes after; only the value may change, so a
# line no pattern reads can't be fixed. A value holds only what its format
# reads as text there: a PHP string in double quotes no `$` (which would run
# code), a JSON string only valid escapes, a properties value no line break or
# lone `\` at its end (either would start or join a line), XML text no markup.
_IN_DOUBLE = r'(?:[^"\\]|\\.)*'
_QUOTED = rf'"{_IN_DOUBLE}"'
_JSON_TEXT = r'(?:[^"\\\x00-\x1f]|\\["\\/bfnrt]|\\u[0-9A-Fa-f]{4})*'
_XML_VALUE = r"(?:(?!\]\]>)[^<&]|&(?:amp|lt|gt|quot|apos|#[0-9]+|#x[0-9A-Fa-f]+);)*"
_STRINGS_LINE = re.compile(
    rf'\s*(?:{_QUOTED}|[^\s="/;]+)\s*=\s*"(?P<value>{_IN_DOUBLE})".*'
)
_PHP_KEY = rf"\s*(?:'(?:[^'\\]|\\.)*'|{_QUOTED})\s*=>\s*"
_LINE_VALUES: Dict[str, Tuple[Pattern[str], ...]] = {
    "STRINGS": (_STRINGS_LINE,),
    "STRINGS_UTF8": (_STRINGS_LINE,),
    "STRINGS_KEY": (_STRINGS_LINE,),
    "PROPERTIES": (
        re.compile(
            r"\s*(?![#!])(?:[^\\:=\s]|\\.)+(?:\s*[:=]\s*|\s+)"
            r"(?P<value>(?:[^\\\r\n]|\\[^\r\n])*)"
        ),
    ),
    "PHP_ARRAY": (
        re.compile(rf"{_PHP_KEY}'(?P<value>(?:[^'\\]|\\.)*)'.*"),
        re.compile(rf'{_PHP_KEY}"(?P<value>(?:[^"\\$]|\\.)*)".*'),
    ),
    # only a translation's text: a string unit's `value`, a message's `message`
    "XCSTRINGS": (re.compile(rf'\s*"value"\s*:\s*"(?P<value>{_JSON_TEXT})".*'),),
    "CHROME": (re.compile(rf'\s*"message"\s*:\s*"(?P<value>{_JSON_TEXT})".*'),),
    "RESX": (re.compile(rf".*<value(?:\s[^<>]*)?>(?P<value>{_XML_VALUE})</value>.*"),),
    "STRINGSDICT": (re.compile(rf"\s*<string>(?P<value>{_XML_VALUE})</string>\s*"),),
}
_LINE_VALUES["RESX_KEY"] = _LINE_VALUES["RESX"]
_PHP_HEREDOC = re.compile(r"<<<[ \t]*(['\"]?)([A-Za-z_]\w*)\1")
# the keys of a `.stringsdict` whose `<string>` is text to translate
_STRINGSDICT_TEXT_KEYS = frozenset(
    ("zero", "one", "two", "few", "many", "other", "NSStringLocalizedFormatKey")
)
_ByKey = Dict[Tuple[Optional[str], str], Entry]  # a file's entries by `_key`
# an Android `string-array` item or a segment of an XLIFF 2.0 unit
_ITEM_KEY = re.compile(r"(.*)\[\d+\]", re.S)

# what a file of each format that didn't parse loses besides its tokens, so
# only its words compare
_STRUCTURE = {
    json_parser.KEYVALUE: "{}[]:,",
    json_parser.STRUCTURED: "{}[]:,",
    json_parser.ARB: "{}[]:,",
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
# a created file's plain mode, as `git diff --no-index` writes it, is a header;
# any other mode is refused above
_GIT_HEADERS = ("diff --git ", "index ", "new file mode 100644")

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
        if not isinstance(fmt, str) or fmt not in (*PARSERS, *BEST_EFFORT):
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


def _misnamed(path: str, fmt: str) -> List[Failure]:
    """A failure when the file's name doesn't fit the format named for it."""
    endings = _NAME_ENDINGS.get(fmt)
    if endings is None:
        return []
    endings = (endings,) if isinstance(endings, str) else endings
    name = path.rsplit("/", 1)[-1]
    if any(
        name.lower().endswith(ending) if ending[0] == "." else name == ending
        for ending in endings
    ):
        return []
    named = " or ".join(f"{'*' if e[0] == '.' else ''}{e}" for e in endings)
    detail = f"a {fmt} file is named {named}"
    return [_failure("entries", path, None, detail)]


def _line_shape(fmt: str, line: str) -> Optional[Tuple[int, str, str]]:
    """What a fixed line keeps: all but its value (which pattern read it, and
    the text before and after the value); None when no pattern reads the whole
    line."""
    for which, pattern in enumerate(_LINE_VALUES.get(fmt, ())):
        found = pattern.fullmatch(line)
        if found:
            return which, line[: found.start("value")], line[found.end("value") :]
    return None


def _code_line_starts(lines: List[str], php: bool) -> Set[int]:
    """The lines (1-based) of a `.strings` or PHP file that start in code, not
    inside a comment, a string, a heredoc or (PHP) text outside `<?php`."""
    starts: Set[int] = set()
    state = "html" if php else "code"
    heredoc = ""
    for number, line in enumerate(lines, start=1):
        pos = 0
        if state == "heredoc":
            closing = re.match(rf"\s*{heredoc}\b", line)
            if closing is None:
                continue
            state, pos = "code", closing.end()
        elif state == "code":
            starts.add(number)
        while pos < len(line):
            if state == "html":
                found = line.find("<?", pos)
                if found < 0:
                    break
                state, pos = "code", found + 2
            elif state == "code":
                char, pair = line[pos], line[pos : pos + 2]
                heredoc_start = _PHP_HEREDOC.match(line, pos) if php else None
                if heredoc_start:
                    state, heredoc = "heredoc", heredoc_start[2]
                    break
                if char == '"' or (php and char == "'"):
                    state = char
                elif pair == "/*":
                    state, pos = "block", pos + 1
                elif pair == "//" or (php and char == "#"):
                    state = "line"
                elif php and pair == "?>":
                    state, pos = "html", pos + 1
                pos += 1
            elif state in ('"', "'"):
                if line[pos] == "\\":
                    pos += 1
                elif line[pos] == state:
                    state = "code"
                pos += 1
            elif state == "block":
                found = line.find("*/", pos)
                if found < 0:
                    break
                state, pos = "code", found + 2
            else:  # a line comment, which in PHP `?>` ends
                found = line.find("?>", pos) if php else -1
                if found < 0:
                    break
                state, pos = "html", found + 2
        if state == "line":
            state = "code"
    return starts


def _properties_line_starts(lines: List[str]) -> Set[int]:
    """The lines of a `.properties` file that don't carry on the line before
    (one ending in an odd run of backslashes, unless it is a comment)."""
    starts: Set[int] = set()
    carried = False
    for number, line in enumerate(lines, start=1):
        if not carried:
            starts.add(number)
            if line.lstrip()[:1] in ("#", "!"):
                continue
        carried = (len(line) - len(line.rstrip("\\"))) % 2 == 1
    return starts


def _xml_text_lines(fmt: str, text: str) -> Set[int]:
    """The lines of a RESX or `.stringsdict` file whose text is a string to
    translate: a RESX `value` of a `data` with no `type` or `mimetype` (which
    would make it a file reference or an object), or a `.stringsdict` `string`
    after a plural category or `NSStringLocalizedFormatKey`."""
    try:
        document = xml_reader.parse(text)
    except ParseError:
        return set()
    if fmt != "STRINGSDICT":
        return {
            value.line
            for data in document.root.iter("data")
            if not {"type", "mimetype"} & set(data.attrs)
            for value in data.find_all("value")
        }
    found: Set[int] = set()
    for holder in [document.root, *document.root.iter("dict")]:
        for key, value in zip(holder.children, holder.children[1:]):
            if (
                key.tag == "key"
                and value.tag == "string"
                and document.inner(key).strip() in _STRINGSDICT_TEXT_KEYS
            ):
                found.add(value.line)
    return found


def _fixable_lines(fmt: str, before: TextFile) -> Optional[Set[int]]:
    """The lines a fix may rewrite, as the whole file shows them; None for all."""
    if fmt in ("STRINGS", "STRINGS_UTF8", "STRINGS_KEY", "PHP_ARRAY"):
        return _code_line_starts(before.lines, fmt == "PHP_ARRAY")
    if fmt == "PROPERTIES":
        return _properties_line_starts(before.lines)
    if fmt in ("RESX", "RESX_KEY", "STRINGSDICT"):
        return _xml_text_lines(fmt, before.text())
    return None


def _rewrite_failures(
    file_diff: FileDiff, fmt: str, items: List[Item], before: TextFile
) -> List[Failure]:
    """A fix to a file no parser here reads: only the items' lines change, each
    replaced by one line that differs only in its value, as no parser checks
    what a new line holds; any other line stays. A named line must hold a whole
    string to translate on its own: not one inside a comment, a string or a
    heredoc, nor the carried-on part of a properties value, nor XML text other
    than a translation's."""
    exempt = _exempt_lines(file_diff, items)
    fixable = _fixable_lines(fmt, before)
    found: List[Failure] = []
    for hunk in file_diff.hunks:
        for number, _, _ in _added_lines(hunk):
            found.append(_failure("lines", file_diff.path, number, "a line is added"))
        for number, old, now in _replacements(hunk):
            shape = _line_shape(fmt, old)
            if now is None:
                detail = "a line is removed with no replacement"
            elif number not in exempt:
                if now == old:
                    continue
                detail = "a line the items don't name changes"
            elif shape is None or (fixable is not None and number not in fixable):
                detail = "a fixed line has no value this check can find"
            elif shape != _line_shape(fmt, now):
                detail = "a fixed line changes more than its value"
            else:
                continue
            found.append(_failure("lines", file_diff.path, number, detail))
    return sorted(found, key=lambda failure: failure["line"])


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


def _refused_plural(
    fmt: str, old: Union[List[Entry], ParseError], new: List[Entry]
) -> Optional[Entry]:
    """An entry of `new` the diff adds or changes whose plural Transifex refuses:
    one the diff leaves as it was is no failure of it. When the file didn't
    parse before the diff, its plurals can't be compared, so none fails."""
    if fmt not in json_parser.FORMATS or isinstance(old, ParseError):
        return None
    kept = {(_key(e), e.text) for e in old}
    for entry in new:
        if (_key(entry), entry.text) not in kept:
            if json_parser.refused_plural(entry.text, fmt) is not None:
                return entry
    return None


def _same_words(old: str, new: str, syntax: str, xliff: bool = False) -> bool:
    parsed = (
        [placeholders.parse_icu(t, xliff) for t in (old, new)]
        if syntax == "icu"
        else []
    )
    icu = bool(parsed) and not any(m.errors for m in parsed)
    if icu and not _same_plurals(*parsed):
        return False
    if words(old, syntax, icu, xliff=xliff) == words(new, syntax, icu, xliff=xliff):
        # a renamed branch keeps the word compare; text moved between branches
        # must render the same, or a half-copied text passes
        return (
            not icu
            or _selectors(parsed[0]) != _selectors(parsed[1])
            or _same_renders(*parsed)
        )
    return icu and _same_renders(*parsed)


def _selectors(message: icu_parser.Message) -> Set[Tuple[str, str]]:
    return {
        (arg.name, branch.selector)
        for arg in icu_parser.arguments(message)
        for branch in arg.branches
    }


def _same_plurals(old: icu_parser.Message, new: icu_parser.Message) -> bool:
    """Whether each branching argument keeps its type and offset, and the fix
    adds no `=N` branch: a plural made a `selectordinal` picks other branches,
    an offset changes the number `#` shows, and an added `=N` makes a JSON
    plural plain text or adds a category in ARB."""
    # one name may be a plural and a selectordinal in the same message
    shapes: List[Dict[str, Set[Tuple[str, int]]]] = []
    explicit: List[Set[Tuple[str, str]]] = []
    for message in (old, new):
        shapes.append({})
        explicit.append(set())
        for arg in icu_parser.arguments(message):
            if arg.branches:
                shapes[-1].setdefault(arg.name, set()).add((arg.type, arg.offset))
                explicit[-1].update(
                    (arg.name, b.selector) for b in arg.branches if b.explicit
                )
    return not explicit[1] - explicit[0] and all(
        found <= shapes[0].get(name, found) for name, found in shapes[1].items()
    )


def _rendered(message: icu_parser.Message, choice: Dict[str, str]) -> str:
    """The words `message` shows when each branching argument takes the branch
    `choice` names for it, else its `other` (an argument with neither shows none)."""
    parts: List[str] = []
    stack: List[Iterator[icu_parser.Node]] = [iter(message.nodes)]
    while stack:
        for node in stack[-1]:
            if isinstance(node, icu_parser.Argument) and node.branches:
                by = {b.selector: b for b in node.branches}
                branch = by.get(choice.get(node.name, "other")) or by.get("other")
                if branch is not None:
                    stack.append(iter(branch.nodes))
                    break
            else:
                # a value (`{name}`, `#`) parts words; a branch's text joins its
                # neighbours, as the app shows it
                parts.append(node.value if isinstance(node, icu_parser.Text) else " ")
        else:
            stack.pop()
    return words("".join(parts), "generic", False)


def _same_renders(old: icu_parser.Message, new: icu_parser.Message) -> bool:
    """Whether the two messages show the same words for every choice of branch:
    a fix may copy the text around a plural into each branch, or drop a branch
    that reads as `other` does."""
    selectors: Dict[str, Set[str]] = {}
    for message in (old, new):
        for arg in icu_parser.arguments(message):
            if arg.branches:
                selectors.setdefault(arg.name, {"other"}).update(
                    b.selector for b in arg.branches
                )
    names = sorted(selectors)
    choices: List[Dict[str, str]] = [{}]
    for name in names:
        choices = [{**c, name: s} for c in choices for s in sorted(selectors[name])]
        if len(choices) > MAX_RENDERS:
            return False
    return all(_rendered(old, c) == _rendered(new, c) for c in choices)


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
    text = before.strip()
    if _EMPTY_JSON.fullmatch(text):
        return True
    root = _EMPTY_YAML.fullmatch(text)
    first = next((line for line in after.splitlines() if line.strip()), "")
    return root is not None and first.lstrip("\ufeff").startswith(root.group(1) + ":")


def _json_line_bare(member: Pattern[str], line: str) -> str:
    """A JSON line without its note members, and the comma left before a
    closing brace."""
    return _DANGLING_COMMA.sub(r"\1", member.sub("", line)).rstrip()


def _json_layout_failures(file_diff: FileDiff, fmt: str) -> List[Failure]:
    """With notes only, a JSON file's lines other than its notes stay as they
    were written: a replaced line differs only in note members, the comma an
    added member needs, or an empty `{}` opened for a note; a removed line held
    nothing but notes or space."""
    member = _JSON_NOTE_MEMBER[fmt]
    found: List[Failure] = []
    for hunk in file_diff.hunks:
        for number, old, now in _replacements(hunk):
            was = _json_line_bare(member, old)
            if not was.strip():
                continue
            if now is not None:
                bare = _json_line_bare(member, now)
                shut = was.rstrip(",")
                if bare in (was, was + ",") or (
                    shut.endswith(("{}", "[]")) and bare == shut[:-1]
                ):
                    continue
            detail = "a line other than a note changes"
            found.append(_failure("entries", file_diff.path, number, detail))
    return found


def _strings_layout_failures(file_diff: FileDiff, before: TextFile) -> List[Failure]:
    """With notes only, a `.strings` file's lines other than its notes stay as
    they were written: a removed or replaced line was a note's or blank."""
    note_lines = _strings_note_lines(before.text())
    found: List[Failure] = []
    for hunk in file_diff.hunks:
        for number, old, now in _replacements(hunk):
            if now == old or not old.strip() or number in note_lines:
                continue
            detail = "a line other than a note changes"
            found.append(_failure("entries", file_diff.path, number, detail))
    return found


def _notes_only_failures(
    file_diff: FileDiff, fmt: str, before: TextFile, after: TextFile
) -> List[Failure]:
    """The file apart from its notes is the same before and after the diff, and
    no note is removed. A failure names the first line other than a note's that
    changes, else the diff's first changed line."""
    line = _first_change(file_diff)
    read = []
    for text, when, at in ((before, "before", None), (after, "after", line)):
        try:
            read.append(NOTES_APART[fmt](text.text()))
        except (ValueError, RecursionError):
            detail = f"cannot be read {when} the diff"
            return [_failure("parses", file_diff.path, at, detail)]
    (old, old_notes), (new, new_notes) = read
    layout: List[Failure] = []
    if fmt in _JSON_NOTE_MEMBER:
        layout = _json_layout_failures(file_diff, fmt)
    elif NOTES_APART[fmt] is _strings_apart:
        layout = _strings_layout_failures(file_diff, before)
    if old != new:
        detail = "changes more than notes"
        return layout or [_failure("entries", file_diff.path, line, detail)]
    if old_notes - new_notes:
        return [_failure("entries", file_diff.path, line, "a note is removed")]
    return layout


def _first_change(file_diff: FileDiff) -> Optional[int]:
    """The old line number of a diff's first removed or added line."""
    for hunk in file_diff.hunks:
        number = hunk.start + 1
        for tag, _ in hunk.lines:
            if tag != " ":
                return number
            number += 1
    return None


def _locale_failures(
    file_diff: FileDiff,
    listed: LocaleFile,
    entries: str,
    only: Optional[Sequence[str]],
    before: Optional[TextFile],
    after: TextFile,
) -> List[Failure]:
    path = file_diff.path
    if only is not None and before is None:
        raise ValueError("`only` reached a created file")  # refused before this
    if listed.format not in PARSERS:
        if (
            only is None
            or before is None
            or list(only) != ["note"]
            or listed.format not in NOTES_APART
        ):
            detail = f"{listed.format} has no parser here, so only notes or fixes to named lines are checked"
            return [_failure("entries", path, None, detail)]
        return _notes_only_failures(file_diff, listed.format, before, after)
    new = _parse(listed.format, after.text())
    if isinstance(new, ParseError):
        detail = f"does not parse after the diff ({new.rule})"
        return [_failure("parses", path, new.line, detail)]
    old = [] if before is None else _parse(listed.format, before.text())
    refused = _refused_plural(listed.format, old, new)
    if refused is not None:
        detail = "does not parse after the diff (Transifex refuses a plural it changes)"
        return [_failure("parses", path, refused.line, detail)]
    found: List[Failure] = []
    if only is not None and before is not None:
        if isinstance(old, ParseError):
            detail = f"does not parse before the diff ({old.rule})"
            return [_failure("parses", path, old.line, detail)]
        before_keys = {_key(e): e for e in old}
        after_keys = {_key(e): e for e in new}
        found = _only_failures(path, only, before_keys, after_keys)
        if found:
            return found
        if listed.format in NOTES_APART:
            return _notes_only_failures(file_diff, listed.format, before, after)
        return _only_line_failures(file_diff, listed.format, before_keys, after_keys)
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
        misnamed = _misnamed(path, listed.format)
        if misnamed:
            return None, misnamed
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
    misnamed = _misnamed(path, listed.format)
    if misnamed:
        return data, misnamed
    if listed.format not in PARSERS and request.entries == FIX:
        return data, _rewrite_failures(file_diff, listed.format, request.items, before)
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
