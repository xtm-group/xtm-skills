"""Parser for JSON locale files: `KEYVALUEJSON` and `STRUCTURED_JSON`.

`json.loads` decides whether the file is valid and gives the line of an error,
except for a comma out of place (a trailing comma, or a stray one after another
comma or an opening bracket), whose line the parser finds itself so that it is
the same on every Python version.
A small position scanner then records the line and character span of every
string value, and finds a key written twice in one object, which `json.loads`
would keep silently. Keys take the dotted form of `locale_model`.
Standard library only; no network access.
"""

from __future__ import annotations

import bisect
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple, Union

from locale_model import (
    STRING,
    FileError,
    ParsedFile,
    Unit,
    Value,
    child_key,
    index_key,
)
from textfile import TextDecodeError, read_text

KEYVALUE = "KEYVALUEJSON"
STRUCTURED = "STRUCTURED_JSON"

_SPACE = " \t\r\n"
_END_OF_SCALAR = ",]} \t\r\n"


@dataclass
class _Node:
    kind: str  # "object", "array", "string" or "scalar"
    start: int
    end: int
    entries: List[Tuple[str, int, "_Node"]] = field(default_factory=list)
    items: List["_Node"] = field(default_factory=list)


class _Scanner:
    """Walks text that `json.loads` has already accepted."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.duplicates: List[Tuple[str, int]] = []

    def _skip(self) -> None:
        text = self.text
        while self.pos < len(text) and text[self.pos] in _SPACE:
            self.pos += 1

    def _string(self) -> _Node:
        text = self.text
        start = self.pos
        self.pos += 1
        while text[self.pos] != '"':
            self.pos += 2 if text[self.pos] == "\\" else 1
        self.pos += 1
        return _Node("string", start, self.pos)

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
            name = json.loads(self.text[key_node.start : key_node.end])
            if name in seen:
                self.duplicates.append((name, key_node.start))
            seen.add(name)
            self._skip()
            self.pos += 1  # the colon
            node.entries.append((name, key_node.start, self.value()))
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


class _Lines:
    def __init__(self, text: str) -> None:
        self.starts = [0]
        index = text.find("\n")
        while index != -1:
            self.starts.append(index + 1)
            index = text.find("\n", index + 1)

    def line(self, pos: int) -> int:
        return bisect.bisect_right(self.starts, pos)

    def col(self, pos: int) -> int:
        return pos - self.starts[self.line(pos) - 1] + 1


def _value(node: _Node, text: str, lines: _Lines) -> Value:
    raw = text[node.start : node.end]
    return Value(
        text=json.loads(raw),
        raw=raw,
        line=lines.line(node.start),
        col=lines.col(node.start),
        end_line=lines.line(node.end - 1),
        span=(node.start, node.end),
        style="double",
    )


def _unit(node: _Node, key: str, text: str, lines: _Lines) -> Unit:
    value = _value(node, text, lines)
    return Unit(key, STRING, [value], value.line)


def _walk_keyvalue(
    node: _Node, key: str, text: str, lines: _Lines, units: List[Unit]
) -> None:
    if node.kind == "string":
        units.append(_unit(node, key, text, lines))
    elif node.kind == "object":
        for name, _, child in node.entries:
            _walk_keyvalue(child, child_key(key, name), text, lines, units)
    elif node.kind == "array":
        for position, child in enumerate(node.items):
            _walk_keyvalue(child, index_key(key, position), text, lines, units)


def _walk_structured(
    node: _Node, key: str, text: str, lines: _Lines, units: List[Unit]
) -> None:
    if node.kind == "array":
        for position, child in enumerate(node.items):
            _walk_structured(child, index_key(key, position), text, lines, units)
        return
    if node.kind != "object":
        return
    leaf: Optional[_Node] = None
    for name, _, child in node.entries:
        if name == "string" and child.kind == "string":
            leaf = child
    if leaf is not None and key:
        units.append(_unit(leaf, key, text, lines))
        return
    for name, _, child in node.entries:
        _walk_structured(child, child_key(key, name), text, lines, units)


def _comma_misuse(text: str, error_pos: int) -> Optional[Tuple[bool, int]]:
    """Find the comma `json.loads` stopped at, as `(is_trailing, position)`.

    A comma right before the closing bracket of the container it sits in,
    after a value, is a trailing comma. A comma that follows another comma or
    an opening bracket is a stray one. The position is found here, not taken
    from `json.loads`, so the line is the same on every Python version.
    Strings are skipped, so a comma inside one never counts."""
    stack: List[str] = []
    before = ""  # what the last token was: value, open, comma or colon
    before_pos = 0
    comma = -1
    pos = 0
    size = len(text)
    while pos < size:
        char = text[pos]
        if char in _SPACE:
            pos += 1
            continue
        start = pos
        if char == '"':
            pos += 1
            while pos < size and text[pos] != '"':
                pos += 2 if text[pos] == "\\" else 1
            kind = "value"
        elif char == ",":
            if before in ("open", "comma"):
                if before_pos <= error_pos <= pos:
                    return (False, pos)
                return None
            comma = pos if before == "value" else -1
            kind = "comma"
        elif char in "}]":
            matched = bool(stack) and stack.pop() == char
            if matched and before == "comma" and comma != -1:
                if comma <= error_pos <= pos:
                    return (True, comma)
            comma = -1
            kind = "value"
        elif char in "{[":
            stack.append("}" if char == "{" else "]")
            kind = "open"
        elif char == ":":
            kind = "colon"
        else:
            kind = "value"
        before = kind
        before_pos = start
        pos += 1
    return None


def _failure(message: str, line: int, fmt: str, encoding: str) -> ParsedFile:
    return ParsedFile(fmt, errors=[FileError(message, line)], encoding=encoding)


def parse_text(text: str, fmt: str, encoding: str = "utf-8") -> ParsedFile:
    """Parse decoded `text` as `fmt` (`KEYVALUEJSON` or `STRUCTURED_JSON`)."""
    if fmt not in (KEYVALUE, STRUCTURED):
        raise ValueError(f"not a JSON format: {fmt!r}")
    try:
        root = json.loads(text)
    except json.JSONDecodeError as exc:
        misuse = _comma_misuse(text, exc.pos)
        if misuse is not None:
            trailing, comma = misuse
            message = (
                "trailing comma before the closing bracket" if trailing else exc.msg
            )
            return _failure(message, _Lines(text).line(comma), fmt, encoding)
        return _failure(exc.msg, exc.lineno, fmt, encoding)
    except ValueError:
        return _failure("a number has too many digits", 1, fmt, encoding)
    except RecursionError:
        return _failure("the file is nested too deeply", 1, fmt, encoding)
    if not isinstance(root, dict):
        return _failure("the file must hold a JSON object", 1, fmt, encoding)
    scanner = _Scanner(text)
    lines = _Lines(text)
    try:
        tree = scanner.value()
        if scanner.duplicates:
            errors = [
                FileError(
                    f"the key {name!r} appears twice in the same object",
                    lines.line(pos),
                    lines.col(pos),
                    rule="duplicate-key",
                )
                for name, pos in scanner.duplicates[:1]
            ]
            return ParsedFile(fmt, errors=errors, encoding=encoding)
        parsed = ParsedFile(fmt, encoding=encoding)
        walk = _walk_keyvalue if fmt == KEYVALUE else _walk_structured
        walk(tree, "", text, lines, parsed.units)
    except RecursionError:
        return _failure("the file is nested too deeply", 1, fmt, encoding)
    return parsed


def parse(path: Union[str, "Path"], fmt: str) -> ParsedFile:
    """Read and parse the file at `path`. A decoding error is a parse failure."""
    try:
        text, encoding = read_text(path)
    except TextDecodeError as exc:
        return _failure(
            f"the file is not valid {exc.encoding}", exc.line, fmt, exc.encoding
        )
    return parse_text(text, fmt, encoding)
