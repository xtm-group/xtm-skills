"""Parser for YAML locale files: Rails `YML` and `YAML_GENERIC`.

Reads a file with the YAML subset reader and returns its units, with the line
and character span of every raw value. A YAML error is a parse failure of the
file; YAML the reader does not support makes the file "not checked", since it
is valid and blocks nothing.
Standard library only; no network access.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Union

import yaml_reader
from locale_model import (
    CATEGORIES,
    PLURAL,
    STRING,
    FileError,
    NotChecked,
    ParsedFile,
    Unit,
    Value,
    child_key,
    index_key,
)
from textfile import TextDecodeError, read_text
from yaml_reader import Map, Node, Scalar, Seq

RAILS = "YML"
GENERIC = "YAML_GENERIC"

_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*")
# A plain scalar with one of these texts is null: a key with no value.
_NULLS = frozenset(("", "~", "null", "Null", "NULL"))


def _value(scalar: Scalar, form: Union[str, None] = None) -> Value:
    return Value(
        text=scalar.text,
        raw=scalar.raw,
        line=scalar.line,
        col=scalar.col,
        end_line=scalar.end_line,
        span=scalar.span,
        form=form,
        style=scalar.style,
    )


def _is_plural(node: Map) -> bool:
    """A mapping of scalars named like plural categories is one plural.

    Every key is a category name, or at least two are and the others are
    unknown category names with scalar values.
    """
    if not all(isinstance(entry.value, Scalar) for entry in node.entries):
        return False
    named = sum(1 for entry in node.entries if entry.key in CATEGORIES)
    return named == len(node.entries) or named >= 2


def _walk(node: Node, key: str, units: List[Unit]) -> None:
    if isinstance(node, Scalar):
        if node.style == "plain" and node.text in _NULLS:
            return
        units.append(Unit(key, STRING, [_value(node)], node.line))
    elif isinstance(node, Seq):
        for position, item in enumerate(node.items):
            _walk(item, index_key(key, position), units)
    elif key and _is_plural(node):
        values = []
        for entry in node.entries:
            assert isinstance(entry.value, Scalar)
            values.append(_value(entry.value, entry.key))
        units.append(Unit(key, PLURAL, values, values[0].line))
    else:
        for entry in node.entries:
            _walk(entry.value, child_key(key, entry.key), units)


def _failure(fmt: str, message: str, line: int, encoding: str) -> ParsedFile:
    return ParsedFile(fmt, errors=[FileError(message, line)], encoding=encoding)


def parse_text(text: str, fmt: str, encoding: str = "utf-8") -> ParsedFile:
    """Parse decoded `text` as `fmt` (`YML` or `YAML_GENERIC`)."""
    if fmt not in (RAILS, GENERIC):
        raise ValueError(f"not a YAML format: {fmt!r}")
    result = yaml_reader.read(text)
    if isinstance(result, yaml_reader.YamlError):
        return _failure(fmt, result.message, result.line, encoding)
    if isinstance(result, yaml_reader.Unsupported):
        note = NotChecked("yaml-unsupported", result.construct, result.line)
        return ParsedFile(fmt, not_checked=note, encoding=encoding)
    parsed = ParsedFile(fmt, encoding=encoding)
    root = result.root
    if root is None:
        return parsed
    if fmt == GENERIC:
        _walk(root, "", parsed.units)
        return parsed
    if not isinstance(root, Map):
        return _failure(
            fmt, "the file must start with a language key", root.line, encoding
        )
    if len(root.entries) > 1:
        return _failure(
            fmt,
            "the file must have a single language key at its root",
            root.entries[1].key_line,
            encoding,
        )
    entry = root.entries[0]
    if not _LANGUAGE.fullmatch(entry.key):
        return _failure(
            fmt,
            f"the root key {entry.key!r} is not a language code",
            entry.key_line,
            encoding,
        )
    parsed.language = entry.key
    _walk(entry.value, "", parsed.units)
    return parsed


def parse(path: Union[str, "Path"], fmt: str) -> ParsedFile:
    """Read and parse the file at `path`. A decoding error is a parse failure."""
    try:
        text, encoding = read_text(path)
    except TextDecodeError as exc:
        return _failure(
            fmt, f"the file is not valid {exc.encoding}", exc.line, exc.encoding
        )
    return parse_text(text, fmt, encoding)
