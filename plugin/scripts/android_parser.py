"""Parser for Android string resources (`ANDROID`).

Reads `string`, `plurals` (with `item quantity`) and `string-array` items from
the `resources` element. A value is the raw inner XML, so inline elements stay
as markup. Two kinds of format error are findings and leave the file readable:
an unescaped `'` or `"` outside a quoted value, and a backslash escape Android
does not know. They are found in the text as Android reads it: CDATA text is
checked and `&apos;` or `&#39;` is a `'`. Malformed XML, an entity
declaration, a repeated name, and a plural item with no or a repeated
`quantity` are errors that stop the file. Standard library only; no network
access.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple, Union

import xml_reader
from locale_model import (
    PLURAL,
    STRING,
    FileError,
    Finding,
    ParsedFile,
    Unit,
    Value,
)
from textfile import TextDecodeError, read_text

FORMAT = "ANDROID"

_TAG = re.compile(r"<!\[CDATA\[(.*?)\]\]>|<!--.*?-->|<[^>]*>", re.DOTALL)
_REFERENCE = re.compile(r"&(#[0-9]+|#x[0-9A-Fa-f]+|amp|lt|gt|apos|quot);")
_NAMED = {"amp": "&", "lt": "<", "gt": ">", "apos": "'", "quot": '"'}
_UNICODE = re.compile(r"u[0-9A-Fa-f]{4}")
_SIMPLE_ESCAPES = "'\"\\nt@?"
_NAME_KINDS = ("string", "plurals", "string-array")

# One character of a value as Android reads it: (offset in the raw text,
# length of what is written there, the character).
_Char = Tuple[int, int, str]


def _decoded(text: str, base: int) -> List[_Char]:
    """The characters of XML text at `base`, with references such as `&apos;` read."""
    chars = []
    index = 0
    while index < len(text):
        match = _REFERENCE.match(text, index) if text[index] == "&" else None
        if match is None:
            chars.append((base + index, 1, text[index]))
            index += 1
            continue
        name = match.group(1)
        if name.startswith("#x"):
            char = chr(int(name[2:], 16))
        elif name.startswith("#"):
            char = chr(int(name[1:]))
        else:
            char = _NAMED[name]
        chars.append((base + index, match.end() - index, char))
        index = match.end()
    return chars


def _text_runs(raw: str) -> List[List[_Char]]:
    """The text of `raw` between inline tags. CDATA is text, a comment is skipped."""
    runs: List[List[_Char]] = [[]]
    last = 0
    for match in _TAG.finditer(raw):
        runs[-1].extend(_decoded(raw[last : match.start()], last))
        if match.group(1) is not None:
            body = match.start(1)
            runs[-1].extend((body + i, 1, c) for i, c in enumerate(match.group(1)))
        elif not match.group().startswith("<!--"):
            runs.append([])
        last = match.end()
    runs[-1].extend(_decoded(raw[last:], last))
    return runs


def _format_errors(raw: str) -> List[Tuple[int, int, str, str]]:
    """The `(offset, length, rule, detail)` of each Android format error in `raw`.

    Characters are taken as Android reads them: a backslash before `&apos;`
    escapes it, and an escape does not reach past an inline tag. An error spans
    what is written, such as a whole `&apos;`, so a backslash inserted at its
    start fixes an `android-escape` error, inside CDATA too.
    """
    runs = _text_runs(raw)
    errors = []
    plain = []
    for run in runs:
        text = "".join(char for _, _, char in run)
        index = 0
        while index < len(text):
            offset, length, char = run[index]
            if char == "\\":
                following = text[index + 1 : index + 2]
                if following and following in _SIMPLE_ESCAPES:
                    index += 2
                    continue
                if following == "u" and _UNICODE.match(text, index + 1):
                    index += 6
                    continue
                shown = "\\" + following
                errors.append(
                    (
                        offset,
                        length,
                        "android-bad-escape",
                        f"{shown} is not an Android escape",
                    )
                )
                index += 2
                continue
            plain.append(run[index])
            index += 1
    visible = [c for run in runs for c in run if not c[2].isspace()]
    edges: Tuple[int, ...] = ()
    if (
        len(visible) >= 2
        and visible[0][2] == '"'
        and visible[-1] in plain
        and visible[-1][2] == '"'
    ):
        edges = (visible[0][0], visible[-1][0])
    for offset, length, char in plain:
        if char == '"' and offset not in edges:
            errors.append(
                (offset, length, "android-escape", 'an unescaped " needs a backslash')
            )
        elif char == "'" and not edges:
            errors.append(
                (offset, length, "android-escape", "an unescaped ' needs a backslash")
            )
    return sorted(errors)


def _col(document: xml_reader.XmlDocument, pos: int) -> int:
    return pos - document.starts[document.line_of(pos) - 1] + 1


def _value(
    document: xml_reader.XmlDocument,
    element: xml_reader.Element,
    form: Optional[str] = None,
) -> Value:
    raw = document.inner(element)
    start = element.inner_start
    return Value(
        text=raw,
        raw=raw,
        line=document.line_of(start),
        col=_col(document, start),
        end_line=document.line_of(max(start, element.inner_end - 1)),
        span=(start, element.inner_end),
        form=form,
    )


def _findings(
    document: xml_reader.XmlDocument, value: Value, key: str, file: str
) -> List[Finding]:
    found = []
    for offset, length, rule, detail in _format_errors(value.raw):
        pos = value.span[0] + offset
        found.append(
            Finding(
                file=file,
                line=document.line_of(pos),
                type="syntax",
                rule=rule,
                key=key,
                detail=detail,
                col=_col(document, pos),
                excerpt=value.raw[:80],
                span=(pos, pos + length),
            )
        )
    return found


def _quantity_error(element: xml_reader.Element) -> Optional[FileError]:
    """Why the items of a `plurals` element do not read: no or a repeated quantity."""
    name = element.attrs.get("name")
    seen: Set[str] = set()
    for item in element.find_all("item"):
        quantity = item.attrs.get("quantity")
        if quantity is None:
            return FileError(
                f"an item of the plural {name!r} has no quantity", item.line, item.col
            )
        if quantity in seen:
            return FileError(
                f"the quantity {quantity!r} appears twice in the plural {name!r}",
                item.line,
                item.col,
                rule="duplicate-key",
            )
        seen.add(quantity)
    return None


def parse_text(
    text: str, encoding: str = "utf-8", file: str = "", source: bool = False
) -> ParsedFile:
    """Parse decoded `text`. A `translatable="false"` unit is skipped unless `source`."""
    parsed = ParsedFile(FORMAT, encoding=encoding)
    document = xml_reader.parse(text)
    if document.error is not None or document.root is None:
        error = document.error or xml_reader.XmlError("the file has no root element", 1)
        parsed.errors.append(
            FileError(error.message, error.line, error.col, rule=error.rule)
        )
        return parsed
    seen: Dict[str, Set[str]] = {kind: set() for kind in _NAME_KINDS}
    for element in document.root.children:
        if element.tag not in _NAME_KINDS:
            continue
        name = element.attrs.get("name")
        if name is None:
            continue
        if name in seen[element.tag]:
            parsed.errors.append(
                FileError(
                    f"the name {name!r} appears twice",
                    element.line,
                    element.col,
                    rule="duplicate-key",
                )
            )
            return parsed
        seen[element.tag].add(name)
        if element.tag == "plurals":
            quantity_error = _quantity_error(element)
            if quantity_error is not None:
                parsed.errors.append(quantity_error)
                return parsed
        if element.attrs.get("translatable") == "false" and not source:
            continue
        units: List[Unit] = []
        if element.tag == "string":
            units.append(Unit(name, STRING, [_value(document, element)], element.line))
        elif element.tag == "plurals":
            values = [
                _value(document, item, item.attrs.get("quantity"))
                for item in element.find_all("item")
            ]
            units.append(Unit(name, PLURAL, values, element.line))
        else:
            for position, item in enumerate(element.find_all("item")):
                units.append(
                    Unit(
                        f"{name}[{position}]",
                        STRING,
                        [_value(document, item)],
                        item.line,
                    )
                )
        for unit in units:
            parsed.units.append(unit)
            for value in unit.values:
                parsed.findings.extend(_findings(document, value, unit.key, file))
    return parsed


def parse(path: Union[str, "Path"], source: bool = False) -> ParsedFile:
    """Read and parse the file at `path`. A decoding error is a parse failure."""
    file = Path(path).name
    try:
        text, encoding = read_text(path, declared="xml")
    except TextDecodeError as exc:
        error = FileError(f"the file is not valid {exc.encoding}", exc.line)
        return ParsedFile(FORMAT, errors=[error], encoding=exc.encoding)
    return parse_text(text, encoding, file, source)
