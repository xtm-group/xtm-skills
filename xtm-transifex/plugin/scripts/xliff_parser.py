"""Parser for XLIFF 1.2 and 2.0 bilingual files (`XLIFF`).

`parse_text` returns one entry per `trans-unit` (1.2) or `segment` (2.0): `text`
is the raw `target`, `source` the raw `source`, the target `state` a flag. The
note is the `note` texts of the enclosing groups, then of the unit, decoded,
each prefixed `[from:X] ` when it has a `from`, as Transifex reads XLIFF 1.2
source files (2.0 follows the same rule). The limit is a 1.2 `trans-unit`'s
`maxwidth` with `size-unit="char"`; 2.0 has none. A missing, empty or
whitespace-only target is untranslated; `translate="no"` is not an entry. The
key is the unit `id`, prefixed with the file's `original` when there are
several. Malformed XML, a DOCTYPE and a repeated key raise `ParseError`.
Standard library only; no network access.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Set, Tuple, Union

import xml_reader
from locale_entries import (
    Entry,
    ParseError,
    whole_limit,
)
from textfile import read_and_parse

FORMAT = "XLIFF"


def _file_name(element: xml_reader.Element) -> str:
    return element.attrs.get("original") or element.attrs.get("id") or ""


@dataclass
class _Item:
    key: str
    unit: xml_reader.Element  # the trans-unit or unit
    container: xml_reader.Element  # the element holding source and target
    flags: Tuple[str, ...]
    notes: List[xml_reader.Element]  # the groups' notes, then the unit's
    limit: Optional[int] = None  # the `maxwidth` of a 1.2 `trans-unit` in characters
    bad_limit: Optional[str] = None  # a `maxwidth` in another unit or form, or none


def _own_notes(element: xml_reader.Element) -> List[xml_reader.Element]:
    notes = element.find_all("note")  # 1.2; 2.0 holds them in `notes`
    for holder in element.find_all("notes"):
        notes.extend(holder.find_all("note"))
    return notes


_Unit = Tuple[xml_reader.Element, str, List[xml_reader.Element]]


def _units(file_element: xml_reader.Element, tag: str) -> List[_Unit]:
    """The units below a file in document order, each with its `translate`
    (the nearest attribute wins: the unit's, the group's, the file's) and its
    notes, the enclosing groups' first.
    """
    found: List[_Unit] = []
    pending: List[_Unit] = [(file_element, "", [])]
    while pending:
        element, inherited, notes = pending.pop()
        translate = element.attrs.get("translate", inherited)
        if element.tag == "group" or element.tag == tag:
            notes = notes + _own_notes(element)
        if element is not file_element and element.tag == tag:
            found.append((element, translate, notes))
        pending.extend(
            (child, translate, notes) for child in reversed(element.children)
        )
    return found


def _items(
    document: xml_reader.XmlDocument,
) -> Tuple[List[_Item], Optional[str], bool]:
    root = document.root
    if root.tag != "xliff":
        raise ParseError("the root element is not xliff", root.line, root.col)
    version2 = root.attrs.get("version", "").startswith("2")
    files = root.find_all("file")
    prefix_keys = len(files) > 1
    language = root.attrs.get("trgLang") if version2 else None
    tag = "unit" if version2 else "trans-unit"
    items: List[_Item] = []
    seen: Set[str] = set()  # full keys, so a repeated `original` repeats them too
    for file_element in files:
        if language is None:
            language = file_element.attrs.get("target-language")
        prefix = _file_name(file_element) + ":" if prefix_keys else ""
        for unit_element, translate, notes in _units(file_element, tag):
            unit_id = unit_element.attrs.get("id")
            if unit_id is None:
                continue
            key = prefix + unit_id
            if key in seen:
                raise ParseError(
                    f"the unit id {unit_id!r} appears twice",
                    unit_element.line,
                    unit_element.col,
                    rule="duplicate-key",
                )
            seen.add(key)
            if translate == "no":
                continue
            if not version2:
                items.append(
                    _Item(
                        key,
                        unit_element,
                        unit_element,
                        _state(unit_element),
                        notes,
                        *_limit(unit_element),
                    )
                )
                continue
            segments = unit_element.find_all("segment")
            for index, segment in enumerate(segments):
                name = key if len(segments) == 1 else f"{key}[{index}]"
                state = segment.attrs.get("state")
                items.append(
                    _Item(name, unit_element, segment, (state,) if state else (), notes)
                )
    return items, language, version2


def _limit(unit: xml_reader.Element) -> Tuple[Optional[int], Optional[str]]:
    """The limit in characters and, for any other non-empty `maxwidth` or a
    `size-unit` with no `maxwidth`, `bad_limit`; `size-unit` is `pixel` when not
    given."""
    width = unit.attrs.get("maxwidth")
    size_unit = unit.attrs.get("size-unit")
    limit = whole_limit(width or "") if size_unit == "char" else None
    if limit is not None or width in ("", "0") or width is None and size_unit is None:
        return limit, None
    return None, f"{width or ''} {size_unit}"


def _state(unit: xml_reader.Element) -> Tuple[str, ...]:
    targets = unit.find_all("target")
    state = targets[0].attrs.get("state") if targets else None
    return (state,) if state else ()


def _note_text(document: xml_reader.XmlDocument, note: xml_reader.Element) -> str:
    text = html.unescape(document.inner(note)).strip()
    author = note.attrs.get("from", "").strip()
    return f"[from:{author}] {text}" if text and author else text


def _note(
    document: xml_reader.XmlDocument, notes: List[xml_reader.Element]
) -> Optional[str]:
    texts = [_note_text(document, note) for note in notes]
    return "\n".join(text for text in texts if text) or None


def parse_catalog(text: str) -> Tuple[List[Entry], Optional[str], bool]:
    """Parse decoded `text` as XLIFF 1.2 or 2.0: its entries, its target language
    and whether it is 2.0, which has no character limit."""
    document = xml_reader.parse(text)
    items, language, version2 = _items(document)
    entries = []
    for item in items:
        sources = item.container.find_all("source")
        targets = item.container.find_all("target")
        target = document.inner(targets[0]) if targets else ""
        entries.append(
            Entry(
                item.key,
                target if target.strip() else "",
                line=item.unit.line,
                flags=item.flags,
                source=document.inner(sources[0]) if sources else None,
                note=_note(document, item.notes),
                limit=item.limit,
                bad_limit=item.bad_limit,
            )
        )
    return entries, language, version2


def parse_text(text: str) -> List[Entry]:
    return parse_catalog(text)[0]


def parse(path: Union[str, "Path"]) -> List[Entry]:
    return read_and_parse(path, parse_text, declared="xml")
