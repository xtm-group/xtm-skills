"""A small line-aware XML tree for the Android and XLIFF readers.

Built with expat. Each element records its line and column, the span of its raw
inner text (entities and inline tags as written), its children and the last
comment before it among its siblings. Any DOCTYPE is refused, so no entity can
expand; a file that does not parse raises `ParseError`.
Standard library only; no network access.
"""

from __future__ import annotations

import bisect
import re
from array import array
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from xml.parsers import expat

from locale_entries import LineIndex, ParseError

ENTITIES_RULE = "xml-entities-not-supported"

_NON_ASCII = re.compile(r"[^\x00-\x7f]")


@dataclass
class Element:
    """One element: tag, attributes, position and children."""

    tag: str
    attrs: Dict[str, str]
    line: int
    col: int
    start: int
    inner_start: int = 0
    inner_end: int = 0
    children: List["Element"] = field(default_factory=list)
    comment: Optional[Tuple[int, str]] = None  # (offset, text)

    def find_all(self, tag: str) -> List["Element"]:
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
class XmlDocument:
    """The root element, the text and its line index."""

    root: Element
    text: str
    lines: LineIndex

    def inner(self, element: Element) -> str:
        return self.text[element.inner_start : element.inner_end]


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
    lines = LineIndex(text)
    # expat reports byte offsets: record where each non-ASCII character starts
    # and how many extra bytes precede it, to map a byte back to a character.
    wide_starts = array("q")
    wide_extra = array("q")
    extra = 0
    for match in _NON_ASCII.finditer(text):
        wide_starts.append(match.start() + extra)
        extra += len(match.group().encode("utf-8", "replace")) - 1
        wide_extra.append(extra)

    def char_at(byte: int) -> int:
        before = bisect.bisect_left(wide_starts, byte)
        return byte - (wide_extra[before - 1] if before else 0)

    parser = expat.ParserCreate()
    stack: List[Element] = []
    roots: List[Element] = []
    comments: List[Optional[Tuple[int, str]]] = [None]  # the last one per level

    def position() -> Tuple[int, int, int]:
        pos = char_at(parser.CurrentByteIndex)
        line, col = lines.line_col(pos)
        return pos, line, col

    def start_element(name: str, attrs: Dict[str, str]) -> None:
        pos, line, col = position()
        element = Element(name.rpartition(":")[2], attrs, line, col, pos)
        element.inner_start = element.inner_end = _tag_end(text, pos)
        element.comment = comments[-1]
        comments.append(None)
        if stack:
            stack[-1].children.append(element)
        else:
            roots.append(element)
        stack.append(element)

    def end_element(name: str) -> None:
        element = stack.pop()
        comments.pop()
        if not text.startswith("/>", element.inner_start - 2):
            element.inner_end = char_at(parser.CurrentByteIndex)

    def comment(data: str) -> None:
        comments[-1] = (position()[0], data)

    def doctype(*rest: object) -> None:
        _, line, col = position()
        raise ParseError("the file has a DOCTYPE", line, col, ENTITIES_RULE)

    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CommentHandler = comment
    parser.StartDoctypeDeclHandler = doctype
    try:
        parser.Parse(text, True)
    except expat.ExpatError as exc:
        raise ParseError(
            expat.ErrorString(exc.code),
            parser.ErrorLineNumber,
            parser.ErrorColumnNumber + 1,
        ) from None
    except (RecursionError, UnicodeError):
        raise ParseError("the file cannot be read as XML", 1) from None
    if not roots:
        raise ParseError("the file has no root element", 1)
    return XmlDocument(roots[0], text, lines)
