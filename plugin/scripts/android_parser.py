"""Parser for Android string resources (`ANDROID`).

Reads `string`, `plurals` (with `item quantity`) and `string-array` items from
the `resources` element. A value is the raw inner XML, so inline elements stay
as markup. Two kinds of format error are findings and leave the file readable:
an unescaped `'` or `"` outside a quoted value, and a backslash escape Android
does not know. Malformed XML, an entity declaration and a repeated name are
errors that stop the file. Standard library only; no network access.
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

_TAG = re.compile(r"<!\[CDATA\[.*?\]\]>|<!--.*?-->|<[^>]*>", re.DOTALL)
_UNICODE = re.compile(r"u[0-9A-Fa-f]{4}")
_SIMPLE_ESCAPES = "'\"\\nt@?"
_NAME_KINDS = ("string", "plurals", "string-array")


def _is_quoted(raw: str) -> bool:
    body = raw.strip()
    return (
        len(body) >= 2
        and body.startswith('"')
        and body.endswith('"')
        and (not body[:-1].endswith("\\") or body[:-1].endswith("\\\\"))
    )


def _text_runs(raw: str) -> List[Tuple[int, str]]:
    """The (offset, text) pieces of `raw` outside inline tags."""
    runs = []
    last = 0
    for match in _TAG.finditer(raw):
        if match.start() > last:
            runs.append((last, raw[last : match.start()]))
        last = match.end()
    if last < len(raw):
        runs.append((last, raw[last:]))
    return runs


def _format_errors(raw: str) -> List[Tuple[int, str, str]]:
    """The `(offset, rule, detail)` of each Android format error in `raw`."""
    quoted = _is_quoted(raw)
    lead = len(raw) - len(raw.lstrip())
    trail = len(raw.rstrip())
    errors = []
    for base, run in _text_runs(raw):
        index = 0
        while index < len(run):
            char = run[index]
            pos = base + index
            if char == "\\":
                following = run[index + 1 : index + 2]
                if following and following in _SIMPLE_ESCAPES:
                    index += 2
                    continue
                if following == "u" and _UNICODE.match(run, index + 1):
                    index += 6
                    continue
                shown = "\\" + following
                errors.append(
                    (pos, "android-bad-escape", f"{shown} is not an Android escape")
                )
                index += 2
                continue
            edge = quoted and (pos == lead or pos == trail - 1)
            if char == '"' and not edge:
                errors.append(
                    (pos, "android-escape", 'an unescaped " needs a backslash')
                )
            elif char == "'" and not quoted:
                errors.append(
                    (pos, "android-escape", "an unescaped ' needs a backslash")
                )
            index += 1
    return errors


def _value(
    document: xml_reader.XmlDocument,
    element: xml_reader.Element,
    form: Optional[str] = None,
) -> Value:
    raw = document.inner(element)
    text = document.text
    start = element.inner_start
    line_start = text.rfind("\n", 0, start) + 1
    return Value(
        text=raw,
        raw=raw,
        line=document.line_of(start),
        col=start - line_start + 1,
        end_line=document.line_of(max(start, element.inner_end - 1)),
        span=(start, element.inner_end),
        form=form,
    )


def _findings(
    document: xml_reader.XmlDocument, value: Value, key: str, file: str
) -> List[Finding]:
    found = []
    for offset, rule, detail in _format_errors(value.raw):
        pos = value.span[0] + offset
        line = document.line_of(pos)
        line_start = document.text.rfind("\n", 0, pos) + 1
        found.append(
            Finding(
                file=file,
                line=line,
                type="syntax",
                rule=rule,
                key=key,
                detail=detail,
                col=pos - line_start + 1,
                excerpt=value.raw[:80],
                span=(pos, pos + 1),
            )
        )
    return found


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
