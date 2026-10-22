"""Parser for XLIFF 1.2 and 2.0 bilingual files (`XLIFF`).

Reads `trans-unit` (1.2) and `unit` > `segment` (2.0) elements. A unit has one
value, the raw inner XML of its `target`, so inline elements stay as markup;
the raw inner XML of its `source` is `source_text`. A missing or empty `target`
is an untranslated unit. The key is the unit `id`, prefixed with the `file`
name (`original`) when the document has several `file` elements. Malformed XML,
an entity declaration and a repeated unit `id` within one `file` are errors that
stop the file. Standard library only; no network access.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Set, Union

import xml_reader
from locale_model import STRING, FileError, ParsedFile, Unit, Value
from textfile import TextDecodeError, read_text

FORMAT = "XLIFF"


def _value(
    document: xml_reader.XmlDocument,
    owner: xml_reader.Element,
    target: Optional[xml_reader.Element],
) -> Value:
    """The target value, or an empty one at the unit when there is no target."""
    text = document.text
    if target is None:
        start = end = owner.inner_start
        line = owner.line
        col = owner.col
        end_line = owner.line
        raw = ""
    else:
        start, end = target.inner_start, target.inner_end
        raw = document.inner(target)
        line = document.line_of(start)
        col = start - (text.rfind("\n", 0, start) + 1) + 1
        end_line = document.line_of(max(start, end - 1))
    return Value(
        text=raw,
        raw=raw,
        line=line,
        col=col,
        end_line=end_line,
        span=(start, end),
    )


def _unit(
    document: xml_reader.XmlDocument,
    key: str,
    owner: xml_reader.Element,
    container: xml_reader.Element,
) -> Unit:
    sources = container.find_all("source")
    targets = container.find_all("target")
    source_text = document.inner(sources[0]) if sources else None
    target = targets[0] if targets else None
    return Unit(
        key,
        STRING,
        [_value(document, owner if target is None else container, target)],
        owner.line,
        source_text=source_text,
    )


def _file_name(element: xml_reader.Element) -> str:
    return element.attrs.get("original") or element.attrs.get("id") or ""


def parse_text(text: str, encoding: str = "utf-8") -> ParsedFile:
    """Parse decoded `text` as XLIFF 1.2 or 2.0."""
    parsed = ParsedFile(FORMAT, encoding=encoding)
    document = xml_reader.parse(text)
    if document.error is not None or document.root is None:
        error = document.error or xml_reader.XmlError("the file has no root element", 1)
        parsed.errors.append(
            FileError(error.message, error.line, error.col, rule=error.rule)
        )
        return parsed
    root = document.root
    if root.tag != "xliff":
        parsed.errors.append(
            FileError("the root element is not xliff", root.line, root.col)
        )
        return parsed
    version2 = root.attrs.get("version", "").startswith("2")
    files = root.find_all("file")
    prefix_keys = len(files) > 1
    language = root.attrs.get("trgLang") if version2 else None
    for file_element in files:
        if language is None:
            language = file_element.attrs.get("target-language")
        prefix = _file_name(file_element) + ":" if prefix_keys else ""
        seen: Set[str] = set()
        tag = "unit" if version2 else "trans-unit"
        for unit_element in file_element.iter(tag):
            unit_id = unit_element.attrs.get("id")
            if unit_id is None:
                continue
            if unit_id in seen:
                parsed.errors.append(
                    FileError(
                        f"the unit id {unit_id!r} appears twice",
                        unit_element.line,
                        unit_element.col,
                        rule="duplicate-key",
                    )
                )
                return parsed
            seen.add(unit_id)
            key = prefix + unit_id
            if not version2:
                parsed.units.append(_unit(document, key, unit_element, unit_element))
                continue
            segments = unit_element.find_all("segment")
            for index, segment in enumerate(segments):
                name = key if len(segments) == 1 else f"{key}[{index}]"
                parsed.units.append(_unit(document, name, unit_element, segment))
    parsed.language = language
    return parsed


def is_untranslated(unit: Unit) -> bool:
    """True when the unit has no target text."""
    return all(value.text.strip() == "" for value in unit.values)


def parse(path: Union[str, "Path"]) -> ParsedFile:
    """Read and parse the file at `path`. A decoding error is a parse failure."""
    try:
        text, encoding = read_text(path, declared="xml")
    except TextDecodeError as exc:
        error = FileError(f"the file is not valid {exc.encoding}", exc.line)
        return ParsedFile(FORMAT, errors=[error], encoding=exc.encoding)
    return parse_text(text, encoding)
