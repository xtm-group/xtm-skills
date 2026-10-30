"""Parser for JSON locale files: `KEYVALUEJSON` and `STRUCTURED_JSON`.

`json.loads` decides validity and its message, line and column are the error's.
A position scanner then finds a key repeated in one object, which `json.loads`
would keep silently. Values and keys are kept as written between the quotes,
escapes included, as Transifex stores them; a key repeated after decoding (`a`
and `\u0061`) is still a duplicate, and a Structured JSON `context` is decoded.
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
)
from textfile import read_and_parse

KEYVALUE = "KEYVALUEJSON"
STRUCTURED = "STRUCTURED_JSON"

_SPACE = " \t\r\n"
_END_OF_SCALAR = ",]} \t\r\n"
_DECODER = json.JSONDecoder()
_SURROGATE = re.compile("[\ud800-\udfff]")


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


_Leaf = Tuple[str, _Node, Optional[str], Optional[str]]  # key, node, context, note


def _walk_keyvalue(node: _Node, key: str, leaves: List[_Leaf]) -> None:
    if node.kind == "string":
        leaves.append((key, node, None, None))
    elif node.kind == "object":
        for name, _, child in node.entries:
            _walk_keyvalue(child, child_key(key, name), leaves)
    elif node.kind == "array":
        for position, child in enumerate(node.items):
            _walk_keyvalue(child, index_key(key, position), leaves)


def _walk_structured(node: _Node, key: str, leaves: List[_Leaf]) -> None:
    if node.kind == "array":
        for position, child in enumerate(node.items):
            _walk_structured(child, index_key(key, position), leaves)
        return
    if node.kind != "object":
        return
    leaf: Optional[_Node] = None
    context: Optional[str] = None
    note: Optional[str] = None
    for name, _, child in node.entries:
        if name == "string" and child.kind == "string":
            leaf = child
        elif name == "context" and child.kind == "string":
            context = child.text
        elif name == "developer_comment" and child.kind == "string":
            note = child.text or None
    if leaf is not None and key:
        leaves.append((key, leaf, context, note))
        return
    for name, _, child in node.entries:
        _walk_structured(child, child_key(key, name), leaves)


def _leaves(text: str, fmt: str, lines: LineIndex) -> List[_Leaf]:
    """The string leaves of the file, or `ParseError` when it does not parse."""
    if fmt not in (KEYVALUE, STRUCTURED):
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
    scanner = _Scanner(text, lines)
    leaves: List[_Leaf] = []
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
        walk = _walk_keyvalue if fmt == KEYVALUE else _walk_structured
        walk(tree, "", leaves)
    except RecursionError:
        raise ParseError("the file is nested too deeply", 1) from None
    return leaves


def parse_text(text: str, fmt: str) -> List[Entry]:
    """Parse decoded `text` as `fmt` (`KEYVALUEJSON` or `STRUCTURED_JSON`)."""
    lines = LineIndex(text)
    return [
        Entry(key, node.raw, line=lines.line(node.start), context=context, note=note)
        for key, node, context, note in _leaves(text, fmt, lines)
    ]


def parse(path: Union[str, "Path"], fmt: str) -> List[Entry]:
    return read_and_parse(path, lambda text: parse_text(text, fmt))
