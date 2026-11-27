"""Parser for Android string resources (`ANDROID`).

`parse_text` returns one entry per `string`, `plurals` and `string-array` item,
its value the raw inner XML, or raises `ParseError`. A `product` is a context
and part of the key (`product\\x04name`). Quote and escape errors are findings
of `format_findings`, not parse errors, and are read as Android reads the text
(CDATA is text, `&apos;` is a `'`).
Standard library only; no network access.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple, Union

import xml_reader
from locale_entries import (
    PLURAL,
    STRING,
    Entry,
    Finding,
    ParseError,
)
from textfile import read_and_parse

FORMAT = "ANDROID"

_PIECE = re.compile(
    r"<!\[CDATA\[(?P<cdata>.*?)\]\]>|<!--.*?-->"
    r"|(?P<tag><(?:[^>\"']|\"[^\"]*\"|'[^']*')*>)"
    r"|&(?P<ref>#[0-9]+|#x[0-9A-Fa-f]+|amp|lt|gt|apos|quot);",
    re.DOTALL,
)
_NAMED = {"amp": "&", "lt": "<", "gt": ">", "apos": "'", "quot": '"'}
_SIMPLE_ESCAPES = "'\"\\nt@?"
# a known escape (skipped), any other backslash (group 1), or a quote
_SPECIAL = re.compile(
    r"\\(?:u[0-9A-Fa-f]{4}|[" + re.escape(_SIMPLE_ESCAPES) + r"])|\\(.?)|['\"]",
    re.DOTALL,
)
_NAME_KINDS = ("string", "plurals", "string-array")
_EXCERPT = 80


def _char(ref: str) -> str:
    if ref.startswith("#x"):
        return chr(int(ref[2:], 16))
    if ref.startswith("#"):
        return chr(int(ref[1:]))
    return _NAMED[ref]


class _Run:
    """Text between two inline tags as Android reads it, and where it is written."""

    def __init__(self) -> None:
        self.parts: List[str] = []
        self.starts: List[int] = []  # index in the text where each part starts
        self.places: List[Tuple[int, int]] = []  # (offset in raw, length or 0)
        self.size = 0

    def add(self, text: str, offset: int, written: int = 0) -> None:
        if text:
            self.parts.append(text)
            self.starts.append(self.size)
            self.places.append((offset, written))
            self.size += len(text)

    def where(self, index: int) -> Tuple[int, int]:
        """The `(offset, length)` in the raw text of the character at `index`."""
        part = bisect.bisect_right(self.starts, index) - 1
        offset, written = self.places[part]
        if written:
            return offset, written
        return offset + index - self.starts[part], 1


def _text_runs(raw: str) -> List[_Run]:
    runs = [_Run()]
    last = 0
    for match in _PIECE.finditer(raw):
        runs[-1].add(raw[last : match.start()], last)
        if match.group("tag"):
            runs.append(_Run())
        elif match.group("ref"):
            runs[-1].add(
                _char(match.group("ref")), match.start(), match.end() - match.start()
            )
        elif match.group("cdata") is not None:
            runs[-1].add(match.group("cdata"), match.start("cdata"))
        last = match.end()
    runs[-1].add(raw[last:], last)
    return runs


def _format_errors(raw: str) -> List[Tuple[int, int, str, str]]:
    """The `(offset, length, rule, detail)` of each format error in `raw`.

    An escape does not reach past an inline tag. Each unescaped `"` toggles
    quoting as aapt2 does; a `'` needs a backslash only outside quotes, and a
    `"` is reported unless it opens or closes the whole value.
    """
    errors: List[Tuple[int, int, str, str]] = []
    quotes: List[Tuple[_Run, int, int, str]] = []  # run, index, index in value, char
    seen = 0
    texts = []
    for run in _text_runs(raw):
        text = "".join(run.parts)
        for match in _SPECIAL.finditer(text):
            if match.group(1) is not None:
                detail = f"\\{match.group(1)} is not an Android escape"
                errors.append((*run.where(match.start()), "android-bad-escape", detail))
            elif match.group() in ("'", '"'):
                quotes.append((run, match.start(), seen + match.start(), match.group()))
        texts.append(text)
        seen += len(text)
    value = "".join(texts)
    first, last = len(value) - len(value.lstrip()), len(value.rstrip()) - 1
    whole = (
        len(quotes) >= 2
        and quotes[0][2:] == (first, '"')
        and quotes[-1][2:] == (last, '"')
    )
    quoted = False
    for number, (run, index, _, char) in enumerate(quotes):
        if char == '"':
            quoted = not quoted
            if whole and number in (0, len(quotes) - 1):
                continue
            detail = 'an unescaped " needs a backslash'
        elif quoted:
            continue
        else:
            detail = "an unescaped ' needs a backslash"
        errors.append((*run.where(index), "android-escape", detail))
    return sorted(errors)


def _quantity_error(element: xml_reader.Element) -> Optional[ParseError]:
    name = element.attrs.get("name")
    seen: Set[str] = set()
    for item in element.find_all("item"):
        quantity = item.attrs.get("quantity")
        if quantity is None:
            return ParseError(
                f"an item of the plural {name!r} has no quantity", item.line, item.col
            )
        if quantity in seen:
            return ParseError(
                f"the quantity {quantity!r} appears twice in the plural {name!r}",
                item.line,
                item.col,
                rule="duplicate-key",
            )
        seen.add(quantity)
    return None


@dataclass
class _Item:
    key: str
    kind: str
    context: Optional[str]
    line: int
    parts: List[Tuple[Optional[str], xml_reader.Element]]  # form, element
    note: Optional[str] = None
    fixed: bool = False  # `translatable="false"`


def _items(document: xml_reader.XmlDocument, source: bool) -> List[_Item]:
    """The strings of the file, or `ParseError`. A string, array item or plural
    with no text is skipped (a plural with only some empty items is an error).
    A `string` and a `plurals` sharing a name and product: the second one gets
    its tag added to its context. The note is the last comment before the
    element that no earlier string has taken (a string, array or plural with no
    text leaves it to the next one; a `translatable="false"` one takes it and is
    then dropped), as Transifex reads it.
    """
    items: List[_Item] = []
    tags: Dict[Tuple[str, str], List[str]] = {}  # (name, product) -> element tags
    taken = -1  # the offset of the last comment a string has taken
    for element in document.root.children:
        if element.tag not in _NAME_KINDS:
            continue
        name = element.attrs.get("name")
        if name is None:
            continue
        product = element.attrs.get("product") or ""
        if element.tag == "plurals":
            problem = _quantity_error(element)
            if problem is not None:
                raise problem
        texts = {
            id(item): document.inner(item).strip() for item in element.find_all("item")
        }
        fixed = element.attrs.get("translatable") == "false"
        blank = [text == "" for text in texts.values()]
        if element.tag == "string":
            empty = not document.inner(element).strip()
        else:
            empty = all(blank)
            if element.tag == "plurals" and any(blank) and not empty:
                raise ParseError(
                    f"an item of the plural {name!r} has no text",
                    element.line,
                    element.col,
                )
        if empty:
            if fixed and element.comment is not None:
                taken = element.comment[0]  # Transifex drops it
            continue
        # the arrays live under their own names (`name[0]`): they never collide
        slot = (name + "[]" if element.tag == "string-array" else name, product)
        used = tags.setdefault(slot, [])
        if element.tag in used:
            raise ParseError(
                f"the name {name!r} appears twice",
                element.line,
                element.col,
                rule="duplicate-key",
            )
        context = product + element.tag if used else product
        used.append(element.tag)
        note = None
        if element.comment is not None and element.comment[0] > taken:
            taken = element.comment[0]
            note = element.comment[1] or None
        if fixed and not source:
            continue
        key = f"{context}\x04{name}" if context else name
        owner = context or None
        if element.tag == "string":
            items.append(
                _Item(key, STRING, owner, element.line, [(None, element)], note, fixed)
            )
        elif element.tag == "plurals":
            parts = [
                (item.attrs.get("quantity"), item) for item in element.find_all("item")
            ]
            items.append(_Item(key, PLURAL, owner, element.line, parts, note, fixed))
        else:
            for position, item in enumerate(element.find_all("item")):
                if not texts[id(item)]:
                    continue
                items.append(
                    _Item(
                        f"{key}[{position}]",
                        STRING,
                        owner,
                        item.line,
                        [(None, item)],
                        note,
                        fixed,
                    )
                )
    return items


def _document(text: str) -> xml_reader.XmlDocument:
    return xml_reader.parse(text)


def parse_text(text: str, source: bool = False) -> List[Entry]:
    """Parse decoded `text`; a `translatable="false"` entry is skipped unless `source`."""
    document = _document(text)
    entries = []
    for item in _items(document, source):
        if item.kind == PLURAL:
            plurals = {str(form): document.inner(el) for form, el in item.parts}
            entries.append(
                Entry(
                    item.key,
                    plurals=plurals,
                    line=item.line,
                    context=item.context,
                    note=item.note,
                    translatable=not item.fixed,
                )
            )
        else:
            entries.append(
                Entry(
                    item.key,
                    document.inner(item.parts[0][1]),
                    line=item.line,
                    context=item.context,
                    note=item.note,
                    translatable=not item.fixed,
                )
            )
    return entries


def parse(path: Union[str, "Path"], source: bool = False) -> List[Entry]:
    return read_and_parse(path, lambda text: parse_text(text, source), declared="xml")


def format_findings(entries: List[Entry], file: str) -> List[Finding]:
    found = []
    for entry in entries:
        texts: List[Tuple[Optional[str], str]] = [(None, entry.text)]
        if entry.plurals:
            texts = list(entry.plurals.items())
        for form, raw in texts:
            for _, _, rule, detail in _format_errors(raw):
                found.append(
                    Finding(
                        file=file,
                        line=entry.line,
                        type="syntax",
                        rule=rule,
                        key=entry.key,
                        detail=detail,
                        excerpt=raw[:_EXCERPT],
                        plural_form=form,
                    )
                )
    return found
