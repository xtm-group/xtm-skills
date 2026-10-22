"""A small line-aware XML tree for the Android and XLIFF readers.

Built with the standard library's expat parser. Every element records its
line and column, the character span of its raw inner text (entities and inline
tags left as written) and its children. A DOCTYPE that declares an entity, or
any external entity reference, is refused: such a file is not read, so no
entity can expand into the values. Standard library only; no network access.
"""

from __future__ import annotations

import bisect
import re
from array import array
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from xml.parsers import expat

ENTITIES_RULE = "xml-entities-not-supported"

_NON_ASCII = re.compile(r"[^\x00-\x7f]")


@dataclass
class Element:
    """One element: its tag, attributes, position and children."""

    tag: str
    attrs: Dict[str, str]
    line: int
    col: int
    start: int
    end: int = 0
    inner_start: int = 0
    inner_end: int = 0
    children: List["Element"] = field(default_factory=list)
    parent: Optional["Element"] = None

    def find_all(self, tag: str) -> List["Element"]:
        """The direct children called `tag`."""
        return [child for child in self.children if child.tag == tag]

    def iter(self, tag: str) -> List["Element"]:
        """Every descendant called `tag`, in document order."""
        found: List[Element] = []
        pending = list(reversed(self.children))
        while pending:
            element = pending.pop()
            if element.tag == tag:
                found.append(element)
            pending.extend(reversed(element.children))
        return found


@dataclass
class XmlError:
    """Why the text is not read: a rule (`file-parse` or the entity rule)."""

    message: str
    line: int
    col: Optional[int] = None
    rule: str = "file-parse"


@dataclass
class XmlDocument:
    """The root element, or the reason there is none."""

    root: Optional[Element] = None
    error: Optional[XmlError] = None
    text: str = ""
    starts: List[int] = field(default_factory=lambda: [0])

    def inner(self, element: Element) -> str:
        """The raw text between the start and end tags of `element`."""
        return self.text[element.inner_start : element.inner_end]

    def line_of(self, pos: int) -> int:
        return bisect.bisect_right(self.starts, pos)


class _Refused(Exception):
    def __init__(self, message: str, line: int, col: int) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col


def _line_starts(text: str) -> List[int]:
    starts = [0]
    index = text.find("\n")
    while index != -1:
        starts.append(index + 1)
        index = text.find("\n", index + 1)
    return starts


def _tag_end(text: str, start: int) -> int:
    """The index just after the `>` that closes the start tag at `start`."""
    quote = ""
    pos = start + 1
    while pos < len(text):
        char = text[pos]
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == ">":
            return pos + 1
        pos += 1
    return len(text)


def parse(text: str) -> XmlDocument:
    """Build the tree of `text` (decoded, without a byte-order mark)."""
    starts = _line_starts(text)
    document = XmlDocument(text=text, starts=starts)
    # expat reports byte offsets: record where each non-ASCII character starts
    # and how many extra bytes precede it, to map a byte back to a character.
    wide_starts = array("q")
    wide_extra = array("q")
    extra = 0
    for match in _NON_ASCII.finditer(text):
        wide_starts.append(match.start() + extra)
        extra += len(match.group().encode("utf-8")) - 1
        wide_extra.append(extra)

    def char_at(byte: int) -> int:
        before = bisect.bisect_left(wide_starts, byte)
        return byte - (wide_extra[before - 1] if before else 0)

    parser = expat.ParserCreate()
    stack: List[Element] = []
    roots: List[Element] = []

    def position() -> Tuple[int, int, int]:
        pos = char_at(parser.CurrentByteIndex)
        line = bisect.bisect_right(starts, pos)
        return pos, line, pos - starts[line - 1] + 1

    def start_element(name: str, attrs: Dict[str, str]) -> None:
        pos, line, col = position()
        element = Element(name.rpartition(":")[2], attrs, line, col, pos)
        tag_end = _tag_end(text, pos)
        element.inner_start = element.inner_end = tag_end
        element.end = tag_end
        if stack:
            element.parent = stack[-1]
            stack[-1].children.append(element)
        else:
            roots.append(element)
        stack.append(element)

    def end_element(name: str) -> None:
        pos = char_at(parser.CurrentByteIndex)
        element = stack.pop()
        if not text.startswith("/>", element.inner_start - 2):
            close = text.find(">", pos)
            element.inner_end = pos
            element.end = (close + 1) if close != -1 else len(text)

    def entity_decl(name: str, *rest: object) -> None:
        _, line, col = position()
        raise _Refused("the file declares an XML entity", line, col)

    def external_ref(*rest: object) -> int:
        _, line, col = position()
        raise _Refused("the file refers to an external XML entity", line, col)

    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.EntityDeclHandler = entity_decl
    parser.ExternalEntityRefHandler = external_ref
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(text, True)
    except _Refused as exc:
        document.error = XmlError(exc.message, exc.line, exc.col, ENTITIES_RULE)
        return document
    except expat.ExpatError as exc:
        document.error = XmlError(
            expat.ErrorString(exc.code),
            parser.ErrorLineNumber,
            parser.ErrorColumnNumber + 1,
        )
        return document
    if roots:
        document.root = roots[0]
    return document
