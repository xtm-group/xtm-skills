"""Parser for JSON locale files: `KEYVALUEJSON`, `STRUCTURED_JSON` and `ARB`.

`json.loads` decides validity and its message, line and column are the error's.
A position scanner then finds a key repeated in one object, which `json.loads`
would keep silently. Values and keys are kept as written between the quotes,
escapes included, as Transifex stores them; a key repeated after decoding (`a`
and `\u0061`) is still a duplicate, and a Structured JSON `context` is decoded.
An ARB file's strings are its root text members, as Transifex reads them: an
`@` key holds metadata, `@<key>.description` is the string's note and
`@<key>.context` its context, and a key whose `@<key>.type` isn't `text` is no
string.
Standard library only; no network access.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple, Union

from locale_entries import (
    Entry,
    LineIndex,
    ParseError,
    child_key,
    index_key,
    whole_limit,
)
from textfile import read_and_parse

KEYVALUE = "KEYVALUEJSON"
STRUCTURED = "STRUCTURED_JSON"
ARB = "ARB"
FORMATS = (KEYVALUE, STRUCTURED, ARB)

_SPACE = " \t\r\n"
_END_OF_SCALAR = ",]} \t\r\n"
_DECODER = json.JSONDecoder()
_SURROGATE = re.compile("[\ud800-\udfff]")
# a `character_limit` that holds no limit: 0, null or an empty text
_EMPTY_LIMITS = (("scalar", "0"), ("scalar", "null"), ("string", ""))


@dataclass
class _Node:
    kind: str  # "object", "array", "string" or "scalar"
    start: int
    end: int
    entries: List[Tuple[str, int, "_Node"]] = field(default_factory=list)
    items: List["_Node"] = field(default_factory=list)
    text: str = ""  # the decoded string, for a "string" node
    raw: str = ""  # the same string as written between its quotes


class _Scanner:
    """Walks text that `json.loads` has already accepted."""

    def __init__(self, text: str, lines: LineIndex) -> None:
        self.text = text
        self.lines = lines
        self.pos = 0
        self.duplicates: List[Tuple[str, int]] = []

    def _skip(self) -> None:
        text = self.text
        while self.pos < len(text) and text[self.pos] in _SPACE:
            self.pos += 1

    def _string(self) -> _Node:
        start = self.pos
        value, self.pos = _DECODER.raw_decode(self.text, start)
        if _SURROGATE.search(value):
            raise ParseError(
                "a lone surrogate is not a character", self.lines.line(start)
            )
        raw = self.text[start + 1 : self.pos - 1]
        return _Node("string", start, self.pos, text=value, raw=raw)

    def value(self) -> _Node:
        self._skip()
        char = self.text[self.pos]
        if char == "{":
            return self._object()
        if char == "[":
            return self._array()
        if char == '"':
            return self._string()
        start = self.pos
        while self.text[self.pos] not in _END_OF_SCALAR:
            self.pos += 1
        return _Node("scalar", start, self.pos)

    def _object(self) -> _Node:
        node = _Node("object", self.pos, self.pos)
        seen = set()
        self.pos += 1
        self._skip()
        if self.text[self.pos] == "}":
            self.pos += 1
            node.end = self.pos
            return node
        while True:
            self._skip()
            key_node = self._string()
            name = key_node.text
            if name in seen:
                self.duplicates.append((name, key_node.start))
            seen.add(name)
            self._skip()
            self.pos += 1  # the colon
            node.entries.append((key_node.raw, key_node.start, self.value()))
            self._skip()
            char = self.text[self.pos]
            self.pos += 1
            if char == "}":
                node.end = self.pos
                return node

    def _array(self) -> _Node:
        node = _Node("array", self.pos, self.pos)
        self.pos += 1
        self._skip()
        if self.text[self.pos] == "]":
            self.pos += 1
            node.end = self.pos
            return node
        while True:
            node.items.append(self.value())
            self._skip()
            char = self.text[self.pos]
            self.pos += 1
            if char == "]":
                node.end = self.pos
                return node


def _walk_keyvalue(
    node: _Node, key: str, scanner: _Scanner, entries: List[Entry]
) -> None:
    if node.kind == "string":
        entries.append(Entry(key, node.raw, line=scanner.lines.line(node.start)))
    elif node.kind == "object":
        for name, _, child in node.entries:
            _walk_keyvalue(child, child_key(key, name), scanner, entries)
    elif node.kind == "array":
        for position, child in enumerate(node.items):
            _walk_keyvalue(child, index_key(key, position), scanner, entries)


def _walk_structured(
    node: _Node, key: str, scanner: _Scanner, entries: List[Entry]
) -> None:
    if node.kind == "array":
        for position, child in enumerate(node.items):
            _walk_structured(child, index_key(key, position), scanner, entries)
        return
    if node.kind != "object":
        return
    leaf: Optional[_Node] = None
    context: Optional[str] = None
    note: Optional[str] = None
    limit: Optional[int] = None
    bad_limit: Optional[str] = None
    bad_note = False
    for name, _, child in node.entries:
        if name == "string" and child.kind == "string":
            leaf = child
        elif name == "context" and child.kind == "string":
            context = child.text
        elif name == "developer_comment":
            note, bad_note = _note(child, scanner)
        elif name == "character_limit":
            scalar = child.kind == "scalar"
            written = scanner.text[child.start : child.end] if scalar else child.raw
            limit = whole_limit(written) if scalar else None
            if limit is None and (child.kind, written) not in _EMPTY_LIMITS:
                bad_limit = f"{child.kind} {written}"
    if leaf is not None and key:
        entries.append(
            Entry(
                key,
                leaf.raw,
                line=scanner.lines.line(leaf.start),
                context=context,
                note=note,
                limit=limit,
                bad_limit=bad_limit,
                bad_note=bad_note,
                first_line=scanner.lines.line(node.start),
            )
        )
        return
    for name, _, child in node.entries:
        _walk_structured(child, child_key(key, name), scanner, entries)


def _note(child: _Node, scanner: _Scanner) -> Tuple[Optional[str], bool]:
    """A note field's text, and whether it is neither text nor null."""
    written = scanner.text[child.start : child.end]
    # no text when the child is no string
    return child.text or None, child.kind != "string" and written != "null"


def _metadata(
    node: Optional[_Node], scanner: _Scanner
) -> Tuple[Optional[str], Optional[str], bool, bool]:
    """An ARB `@<key>` object's description, context, whether the description is
    neither text nor null, and whether its type makes the key no string."""
    note: Optional[str] = None
    context: Optional[str] = None
    bad_note = False
    skipped = False
    for name, _, child in node.entries if node is not None else ():
        if name == "description":
            note, bad_note = _note(child, scanner)
        elif name == "context" and child.kind == "string":
            context = child.text
        elif name == "type":
            skipped = child.kind != "string" or child.text != "text"
    return note, context, bad_note, skipped


def _walk_arb(node: _Node, _: str, scanner: _Scanner, entries: List[Entry]) -> None:
    # keys as Transifex reads them: `\u0040x` is `@x`
    named = [
        (json.loads(f'"{raw}"') if "\\" in raw else raw, raw, child)
        for raw, _, child in node.entries
    ]
    meta = {
        name[1:]: child
        for name, _, child in named
        if name.startswith("@") and child.kind == "object"
    }
    for name, raw, child in named:
        if name.startswith("@") or child.kind != "string":
            continue
        note, context, bad_note, skipped = _metadata(meta.get(name), scanner)
        if skipped:
            continue
        line = scanner.lines.line(child.start)
        entries.append(
            Entry(
                child_key("", raw),
                child.raw,
                line=line,
                context=context,
                note=note,
                bad_note=bad_note,
                first_line=line,
            )
        )


_WALKERS = {KEYVALUE: _walk_keyvalue, STRUCTURED: _walk_structured, ARB: _walk_arb}


def parse_text(text: str, fmt: str) -> List[Entry]:
    """Parse decoded `text` as `fmt` (`KEYVALUEJSON`, `STRUCTURED_JSON` or `ARB`)."""
    return parse_catalog(text, fmt)[0]


def parse_catalog(text: str, fmt: str) -> Tuple[List[Entry], Optional[str]]:
    """The entries of `text` read as `fmt`, and the language an ARB file's
    `@@locale` names (else None)."""
    if fmt not in FORMATS:
        raise ValueError(f"not a JSON format: {fmt!r}")
    try:
        root = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError(exc.msg, exc.lineno, exc.colno) from None
    except ValueError:
        raise ParseError("a number has too many digits", 1) from None
    except RecursionError:
        raise ParseError("the file is nested too deeply", 1) from None
    if not isinstance(root, dict):
        raise ParseError("the file must hold a JSON object", 1)
    lines = LineIndex(text)
    scanner = _Scanner(text, lines)
    entries: List[Entry] = []
    try:
        tree = scanner.value()
        if scanner.duplicates:
            name, pos = scanner.duplicates[0]
            line, col = lines.line_col(pos)
            raise ParseError(
                f"the key {name!r} appears twice in the same object",
                line,
                col,
                rule="duplicate-key",
            )
        _WALKERS[fmt](tree, "", scanner, entries)
    except RecursionError:
        raise ParseError("the file is nested too deeply", 1) from None
    locale = root.get("@@locale") if fmt == ARB else None
    return entries, locale if isinstance(locale, str) and locale else None


def parse(path: Union[str, "Path"], fmt: str) -> List[Entry]:
    return read_and_parse(path, lambda text: parse_text(text, fmt))
