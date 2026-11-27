"""Parser for YAML locale files: Rails `YML` and `YAML_GENERIC`.

`parse_text` returns the entries Transifex stores or raises `ParseError`, with
its key form (`a<TX_DOT>b` for a dot in a key, `days.[0]` for a list item).
Empty values, nulls and plain values YAML 1.1 types as a boolean, number or date
are not entries; a quoted value is text. Only Rails YAML has plurals. A value
that came through an alias or a merge is not an entry. A key's note is the
comment lines above it, as Transifex reads them.
Standard library only; no network access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Set, Tuple, Union

import yaml_reader
from locale_entries import (
    CATEGORIES,
    Entry,
    LineIndex,
    ParseError,
)
from textfile import read_and_parse
from yaml_reader import Map, Node, Scalar, Seq

RAILS = "YML"
GENERIC = "YAML_GENERIC"

_CUSTOM_TAG = re.compile(r"!([a-zA-Z0-9_:.\-]*)")
_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)*(?:@[A-Za-z]+)?")
# A plain scalar with one of these texts is null: a key with no value.
_NULLS = frozenset(("", "~", "null", "Null", "NULL"))
# Plain scalars YAML 1.1 reads as a bool, int, float or timestamp.
_TYPED = re.compile(
    r"[Yy]es|YES|[Nn]o|NO|[Tt]rue|TRUE|[Ff]alse|FALSE|[Oo]n|ON|[Oo]ff|OFF"
    r"|[-+]?0b[01_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+"
    r"|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+"
    r"|[-+]?[0-9][0-9_]*\.[0-9_]*(?:[eE][-+][0-9]+)?"
    r"|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?"
    r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*"
    r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
    r"|[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"|[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}(?:[Tt]|[ \t]+)[0-9]{1,2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9]{1,2}(?::[0-9]{2})?))?"
)
# Tags that make a scalar a number, boolean, null, binary or date, not text.
_CORE_NON_TEXT = frozenset(
    ("!!int", "!!float", "!!bool", "!!null", "!!binary", "!!timestamp")
)


@dataclass
class _Leaf:
    key: str
    line: int
    start: int  # the offset of the value: the scalar, or the plural's mapping
    forms: List[Tuple[Optional[str], Scalar]]  # (category, scalar); [(None, s)]
    context: Optional[str] = None


def _context(scalar: Scalar) -> Optional[str]:
    match = _CUSTOM_TAG.fullmatch(scalar.tag)
    return match.group(1) if match and match.group(1) else None


def _skipped(scalar: Scalar) -> bool:
    """A value Transifex does not store: empty, null, or typed by YAML 1.1.
    A `!!str` or custom tag makes it text; a core tag such as `!!int` makes it
    typed whatever its style.
    """
    if scalar.text == "":
        return True
    if scalar.tag in _CORE_NON_TEXT:
        return True
    if scalar.tag == "!!str" or _context(scalar) is not None:
        return False
    return _typed(scalar)


def _typed(scalar: Scalar) -> bool:
    return scalar.style == "plain" and (
        scalar.text in _NULLS or _TYPED.fullmatch(scalar.text) is not None
    )


def _counts(item: Node) -> bool:
    """Whether a list item takes a position: not a plain null or typed scalar."""
    if not isinstance(item, Scalar):
        return True
    if item.tag in _CORE_NON_TEXT:
        return False
    if item.tag == "!!str" or _context(item) is not None:
        return True
    return not _typed(item)


def _child(parent: str, name: str) -> str:
    segment = name.replace(".", "<TX_DOT>")
    return f"{parent}.{segment}" if parent else segment


def _item(parent: str, index: int) -> str:
    return f"{parent}.[{index}]" if parent else f"[{index}]"


def _one_edit(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) < len(b):
        return a[i:] == b[i + 1 :]
    swapped = a[i + 1 : i + 2] + a[i : i + 1] + a[i + 2 :]
    return a[i + 1 :] == b[i + 1 :] or swapped == b[i:]


def _is_plural(node: Map) -> bool:
    """A Rails plural: scalars under category names, `other` among them. One key
    one edit from a category (`othr`) still makes one, so the check can report it.
    """
    if not all(isinstance(entry.value, Scalar) for entry in node.entries):
        return False
    keys = [entry.key for entry in node.entries]
    odd = [key for key in keys if key not in CATEGORIES]
    if not odd:
        return "other" in keys
    return (
        len(odd) == 1
        and len(keys) > 1
        and any(_one_edit(odd[0], category) for category in CATEGORIES)
    )


def _walk(node: Node, key: str, line: int, leaves: List[_Leaf], plurals: bool) -> None:
    if node.aliased:  # copied by an alias or a merge: not stored
        return
    if isinstance(node, Scalar):
        if not _skipped(node):
            context = _context(node)
            name = key if context is None else f"{context}\x04{key}"
            leaves.append(_Leaf(name, line, node.span[0], [(None, node)], context))
    elif isinstance(node, Seq):
        position = 0
        for item in node.items:
            if not _counts(item):
                continue
            _walk(item, _item(key, position), item.line, leaves, plurals)
            position += 1
    elif plurals and key and _is_plural(node):
        forms: List[Tuple[Optional[str], Scalar]] = []
        for entry in node.entries:
            assert isinstance(entry.value, Scalar)
            if not entry.value.aliased and not _skipped(entry.value):
                forms.append((entry.key, entry.value))
        if forms:
            leaves.append(_Leaf(key, line, node.span[0], forms))
    else:
        for entry in node.entries:
            _walk(entry.value, _child(key, entry.key), entry.key_line, leaves, plurals)


def _read(text: str, fmt: str) -> Tuple[List[_Leaf], Optional[str]]:
    if fmt not in (RAILS, GENERIC):
        raise ValueError(f"not a YAML format: {fmt!r}")
    root = yaml_reader.read(text)
    leaves: List[_Leaf] = []
    if root is None:
        return leaves, None
    if fmt == GENERIC:
        if isinstance(root, Scalar):
            raise ParseError("the file must hold a mapping or a list", root.line)
        _walk(root, "", root.line, leaves, plurals=False)
        return leaves, None
    if not isinstance(root, Map):
        raise ParseError("the file must start with a language key", root.line)
    if len(root.entries) > 1:
        raise ParseError(
            "the file must have a single language key at its root",
            root.entries[1].key_line,
        )
    entry = root.entries[0]
    if not _LANGUAGE.fullmatch(entry.key):
        raise ParseError(
            f"the root key {entry.key!r} is not a language code", entry.key_line
        )
    value = entry.value
    null = isinstance(value, Scalar) and value.style == "plain" and value.text in _NULLS
    if not isinstance(value, Map) and not null:
        raise ParseError(
            f"the language key {entry.key!r} must hold a mapping of keys",
            entry.key_line,
        )
    if isinstance(value, Map):
        _walk(value, "", value.line, leaves, plurals=True)
    return leaves, entry.key


def _note(between: str) -> Optional[str]:
    """The comment lines that end `between`, the text before a value, blank lines
    skipped, joined by spaces. The key's line just before the value is passed
    over, as Transifex does, so a comment between `key:` and the value counts.
    """
    lines = [line.strip() for line in between.split("\n") if line.strip()]
    if lines and not lines[-1].startswith("#"):
        lines.pop()
    notes: List[str] = []
    for line in reversed(lines):
        if not line.startswith("#"):
            break
        notes.append(line[1:].strip())
    return " ".join(reversed(notes)) or None


def parse_catalog(text: str, fmt: str) -> Tuple[List[Entry], Optional[str]]:
    """Parse decoded `text` as `fmt` (`YML` or `YAML_GENERIC`): entries and language."""
    leaves, language = _read(text, fmt)
    starts = LineIndex(text).starts
    entries = []
    end = 0  # the offset after the previous entry's value
    for leaf in leaves:
        note = _note(text[end : leaf.start])
        last = leaf.forms[-1][1]
        end = starts[last.end_line - 1] + last.end_col - 1
        if leaf.forms[0][0] is None:
            entries.append(
                Entry(
                    leaf.key,
                    leaf.forms[0][1].text,
                    line=leaf.line,
                    context=leaf.context,
                    note=note,
                )
            )
        else:
            plurals = {str(form): scalar.text for form, scalar in leaf.forms}
            entries.append(Entry(leaf.key, plurals=plurals, line=leaf.line, note=note))
    return entries, language


def typed_values(text: str) -> Set[Tuple[str, str]]:
    """The values of decoded `text` that aren't strings, so not entries: each
    scalar YAML 1.1 types as a boolean, number or date (a core tag such as
    `!!int` too), by its key, with its text as written. Empty values and nulls,
    and values that came through an alias or a merge, are left out.
    """
    found: Set[Tuple[str, str]] = set()

    def walk(node: Node, key: str) -> None:
        if node.aliased:
            return
        if isinstance(node, Scalar):
            empty = node.text in _NULLS if node.style == "plain" else not node.text
            if _skipped(node) and not empty and node.tag != "!!null":
                found.add((key, node.text))
        elif isinstance(node, Seq):
            for position, item in enumerate(node.items):
                walk(item, _item(key, position))
        else:
            for entry in node.entries:
                walk(entry.value, _child(key, entry.key))

    root = yaml_reader.read(text)
    if root is not None:
        walk(root, "")
    return found


def parse_text(text: str, fmt: str) -> List[Entry]:
    return parse_catalog(text, fmt)[0]


def parse(path: Union[str, "Path"], fmt: str) -> List[Entry]:
    return read_and_parse(path, lambda text: parse_text(text, fmt))
