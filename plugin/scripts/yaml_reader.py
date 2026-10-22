"""A small YAML reader for locale files, with lines and columns.

Reads block and flow collections, plain, quoted and block scalars, anchors,
aliases, `<<:` merges, tags and comments. No scalar is typed: `yes`, `1` and
`null` stay text. A node that came through an alias or a merge has `aliased` set.
`read(text)` returns the root node (None when empty) or raises `ParseError`:
rule `file-parse` for invalid text, `yaml-unsupported` for valid YAML it does
not read (a second document, a complex `?` key, a directive).
Standard library only; no network access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, NoReturn, Optional, Set, Tuple, Union

from locale_entries import LineIndex, ParseError

UNSUPPORTED = "yaml-unsupported"


@dataclass
class Scalar:
    """A scalar; `style` is plain, single, double, literal or folded. Columns are
    1-based and `end_col` is the column after the last character. `span`, `raw`,
    `header` and `indent` are internal: the entry readers do not use them.
    """

    text: str
    style: str
    line: int
    col: int
    end_line: int
    end_col: int
    span: Tuple[int, int]
    raw: str
    header: str = ""
    indent: int = 0
    aliased: bool = False
    tag: str = ""  # the tag it was written with, such as `!!str` or `!html`


@dataclass
class Entry:
    key: str
    key_line: int
    key_col: int
    value: Node


@dataclass
class Map:
    entries: List[Entry]
    line: int
    col: int
    end_line: int
    end_col: int
    span: Tuple[int, int]
    aliased: bool = False


@dataclass
class Seq:
    items: List[Node]
    line: int
    col: int
    end_line: int
    end_col: int
    span: Tuple[int, int]
    aliased: bool = False


Node = Union[Scalar, Map, Seq]


@dataclass
class Doc:
    root: Optional[Node]


@dataclass
class _Line:
    start: int
    text: str
    indent: int  # leading spaces; -1 for a document marker
    kind: str  # blank, comment, content, docstart, docend
    tab: bool  # a tab follows the indent spaces, before the content


_ANCHOR = re.compile(r"&([A-Za-z0-9_-]+)(?=[ \t\r,\[\]{}]|$)")
_ALIAS = re.compile(r"\*([^\s,\[\]{}]+)")
_TAG = re.compile(r"!(?:<[^>\s]*>|[^\s,\[\]{}]*)")
_ALIAS_BUDGET = 100_000  # nodes all the aliases of a document may copy
_COMMENT = re.compile(r"[ \t]#")
_MAP_VALUE = re.compile(r":(?:[ \t]|$)")
_BLOCK_HEADER = re.compile(r"([|>])((?:[1-9][+-]?|[+-][1-9]?)?)(?=[ \t]|$)")
_ESCAPES: Dict[str, str] = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
    "\t": "\t",
    "n": "\n",
    "v": "\v",
    "f": "\f",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
    "L": " ",
    "P": " ",
}
_HEX_ESCAPES = {"x": 2, "u": 4, "U": 8}


def _classify(start: int, text: str) -> _Line:
    for marker, kind in (("---", "docstart"), ("...", "docend")):
        if text.startswith(marker) and (len(text) == 3 or text[3] in " \t"):
            return _Line(start, text, -1, kind, False)
    stripped = text.lstrip(" ")
    indent = len(text) - len(stripped)
    body = stripped.lstrip(" \t")
    if not body:
        return _Line(start, text, indent, "blank", False)
    if body.startswith("#"):
        return _Line(start, text, indent, "comment", False)
    return _Line(start, text, indent, "content", stripped.startswith("\t"))


def _split(text: str) -> List[_Line]:
    lines: List[_Line] = []
    pos = 0
    size = len(text)
    while pos < size:
        newline = text.find("\n", pos)
        if newline < 0:
            raw, following = text[pos:], size
        else:
            raw, following = text[pos:newline], newline + 1
        lines.append(_classify(pos, raw[:-1] if raw.endswith("\r") else raw))
        pos = following
    return lines


def _is_item(text: str, col: int) -> bool:
    return text[col : col + 1] == "-" and (col + 1 >= len(text) or text[col + 1] == " ")


def _skip_blanks(text: str, col: int) -> int:
    while col < len(text) and text[col] in " \t":
        col += 1
    return col


def _end_of(node: Node) -> Tuple[int, int, int]:
    return node.end_line, node.end_col, node.span[1]


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = _split(text)
        self.index = LineIndex(text)
        self.anchors: Dict[str, Node] = {}
        self.budget = _ALIAS_BUDGET

    # -- helpers -----------------------------------------------------------

    def fail(self, message: str, index: int) -> NoReturn:
        raise ParseError(message, index + 1)

    def unsupported(self, construct: str, index: int) -> NoReturn:
        raise ParseError(construct, index + 1, rule=UNSUPPORTED)

    def offset(self, index: int, col: int) -> int:
        return self.lines[index].start + col

    def next_content(self, index: int) -> int:
        size = len(self.lines)
        while index < size:
            line = self.lines[index]
            if line.kind in ("blank", "comment") and not line.text.startswith("\t"):
                index += 1
                continue
            if line.tab or line.text.startswith("\t"):
                self.fail("a tab can't be used for indentation", index)
            return index
        return size

    def empty(self, index: int, col: int) -> Scalar:
        at = self.offset(index, col)
        return Scalar("", "plain", index + 1, col + 1, index + 1, col + 1, (at, at), "")

    # -- node properties, aliases and flow collections ---------------------

    def props(self, index: int, col: int) -> Tuple[Optional[str], str, int]:
        """Read the anchor and tag before a node: (anchor, tag, column where the node starts)."""
        text = self.lines[index].text
        anchor: Optional[str] = None
        tag = ""
        while col < len(text):
            if text[col] == "&" and anchor is None:
                match = _ANCHOR.match(text, col)
                if match is None:
                    self.fail(
                        "an anchor needs a name of letters, digits, '-' or '_'", index
                    )
                anchor = match.group(1)
            elif text[col] == "!" and not tag:
                match = _TAG.match(text, col)
                assert match is not None
                tag = match.group(0)
            else:
                break
            col = _skip_blanks(text, match.end())
        return anchor, tag, col

    def with_props(
        self,
        index: int,
        col: int,
        parent: int,
        inner: Callable[[int, int, int], Tuple[Node, int]],
        sibling: bool,
    ) -> Tuple[Node, int]:
        anchor, tag, start = self.props(index, col)
        text = self.lines[index].text
        if start != col and (start >= len(text) or text[start] == "#"):
            node, following = self.after_props(index, len(text), parent, sibling)
        else:
            if (
                start != col
                and text[start] not in "{[*|>"
                and self.try_key(index, start) is not None
            ):
                self.unsupported("anchor or tag on a key", index)
            node, following = inner(index, start, parent)
        if tag and isinstance(node, Scalar) and not node.aliased:
            node = replace(node, tag=tag)
        if anchor is not None:
            self.anchors[anchor] = node
        return node, following

    def after_props(
        self, index: int, col: int, parent: int, sibling: bool
    ) -> Tuple[Node, int]:
        following = self.next_content(index + 1)
        if following < len(self.lines):
            line = self.lines[following]
            if line.indent > parent or (
                sibling and line.indent == parent and _is_item(line.text, parent)
            ):
                return self.block_node(following, line.indent, parent)
        return self.empty(index, col), index + 1

    def copy_aliased(self, node: Node, index: int) -> Node:
        """A copy of `node` and all under it, marked `aliased`."""
        self.budget -= 1
        if self.budget < 0:
            self.fail("the aliases expand to too many nodes", index)
        if isinstance(node, Scalar):
            return replace(node, aliased=True)
        if isinstance(node, Seq):
            items = [self.copy_aliased(item, index) for item in node.items]
            return replace(node, items=items, aliased=True)
        entries = [
            Entry(e.key, e.key_line, e.key_col, self.copy_aliased(e.value, index))
            for e in node.entries
        ]
        return replace(node, entries=entries, aliased=True)

    def alias_node(self, name: str, index: int) -> Node:
        node = self.anchors.get(name)
        if node is None:
            self.fail("undefined alias", index)
        return self.copy_aliased(node, index)

    def alias_value(self, index: int, col: int) -> Tuple[Node, int]:
        """An alias that is a whole value (a key can't be an alias here)."""
        text = self.lines[index].text
        match = _ALIAS.match(text, col)
        if match is None:
            self.fail("an alias needs a name", index)
        node = self.alias_node(match.group(1), index)
        tail = text[match.end() :].lstrip(" \t")
        if tail and not tail.startswith("#"):
            if _MAP_VALUE.match(tail):
                self.unsupported("alias as a key", index)
            self.fail("unexpected text after an alias", index)
        return node, index + 1

    def flow_value(self, index: int, col: int, key: bool) -> Tuple[Node, int]:
        node, end = self.flow_node(self.offset(index, col))
        end_line = self.index.line(end) - 1
        tail = self.lines[end_line].text[end - self.lines[end_line].start :]
        tail = tail.lstrip(" \t")
        if tail and not tail.startswith("#"):
            if key and _MAP_VALUE.match(tail):
                self.unsupported("complex key", index)
            self.fail("unexpected text after a flow collection", end_line)
        return node, end_line + 1

    def flow_fail(self, message: str, pos: int) -> NoReturn:
        raise ParseError(message, self.index.line(pos))

    def flow_ws(self, pos: int) -> int:
        text = self.text
        size = len(text)
        while pos < size:
            char = text[pos]
            if char in " \t\r\n":
                pos += 1
            elif char == "#" and (pos == 0 or text[pos - 1] in " \t\r\n"):
                newline = text.find("\n", pos)
                pos = size if newline < 0 else newline + 1
            else:
                break
        return pos

    def flow_empty(self, pos: int) -> Scalar:
        line, col = self.index.line_col(pos)
        return Scalar("", "plain", line, col, line, col, (pos, pos), "")

    def flow_node(self, pos: int) -> Tuple[Node, int]:
        text = self.text
        pos = self.flow_ws(pos)
        anchor: Optional[str] = None
        tag = ""
        while pos < len(text) and text[pos] in "&!":
            if text[pos] == "&" and anchor is None:
                match = _ANCHOR.match(text, pos)
                if match is None:
                    self.flow_fail(
                        "an anchor needs a name of letters, digits, '-' or '_'", pos
                    )
                anchor = match.group(1)
            elif text[pos] == "!" and not tag:
                match = _TAG.match(text, pos)
                assert match is not None
                tag = match.group(0)
            else:
                break
            pos = self.flow_ws(match.end())
        if pos >= len(text):
            self.flow_fail("flow collection is never closed", pos)
        char = text[pos]
        node: Node
        if char == "[":
            node, pos = self.flow_seq(pos)
        elif char == "{":
            node, pos = self.flow_map(pos)
        elif char == "*":
            match = _ALIAS.match(text, pos)
            if match is None:
                self.flow_fail("an alias needs a name", pos)
            node = self.alias_node(match.group(1), self.index.line(pos) - 1)
            pos = match.end()
        elif char in "\"'":
            node, pos = self.flow_quoted(pos)
        else:
            node, pos = self.flow_plain(pos)
        if tag and isinstance(node, Scalar) and not node.aliased:
            node = replace(node, tag=tag)
        if anchor is not None:
            self.anchors[anchor] = node
        return node, pos

    def flow_quoted(self, pos: int) -> Tuple[Scalar, int]:
        line, col = self.index.line_col(pos)
        quote = self.text[pos]
        found = self.scan_quoted(line - 1, col - 1, quote, single_line=False)
        assert found is not None
        value, end_index, end_col = found
        end = self.offset(end_index, end_col)
        scalar = Scalar(
            value,
            "double" if quote == '"' else "single",
            line,
            col,
            end_index + 1,
            end_col + 1,
            (pos, end),
            self.text[pos:end],
        )
        return scalar, end

    def flow_plain(self, pos: int) -> Tuple[Scalar, int]:
        text = self.text
        size = len(text)
        chars: List[str] = []
        last = pos  # the offset after the last character that belongs to the text
        i = pos
        while i < size:
            char = text[i]
            if char in ",[]{}":
                break
            if char == ":" and (i + 1 >= size or text[i + 1] in " \t\r\n,[]{}"):
                break
            if char == "#" and i > pos and text[i - 1] in " \t\r\n":
                break
            if char == "\n":
                j = i + 1
                blanks = 0
                while j < size and text[j] in " \t\r\n":
                    blanks += text[j] == "\n"
                    j += 1
                ahead = text[j : j + 1]
                if (
                    not ahead
                    or ahead in ",[]{}#"
                    or (ahead == ":" and text[j + 1 : j + 2] in ("", " ", "\n", "\r"))
                ):
                    break
                chars.append(" " if blanks == 0 else "\n" * blanks)
                i = j
                continue
            if char == "\r" and text[i + 1 : i + 2] == "\n":
                i += 1
                continue
            chars.append(char)
            if char not in " \t":
                last = i + 1
            i += 1
        value = "".join(chars).rstrip(" \t\n")
        if not value:
            return self.flow_empty(pos), pos
        line, col = self.index.line_col(pos)
        end_line, end_col = self.index.line_col(last)
        scalar = Scalar(
            value, "plain", line, col, end_line, end_col, (pos, last), text[pos:last]
        )
        return scalar, last

    def flow_box(
        self, start: int, end: int
    ) -> Tuple[int, int, int, int, Tuple[int, int]]:
        line, col = self.index.line_col(start)
        end_line, end_col = self.index.line_col(end)
        return line, col, end_line, end_col, (start, end)

    def flow_seq(self, start: int) -> Tuple[Seq, int]:
        text = self.text
        items: List[Node] = []
        pos = start + 1
        while True:
            pos = self.flow_ws(pos)
            if pos >= len(text):
                self.flow_fail("flow collection is never closed", start)
            if text[pos] == "]":
                pos += 1
                break
            if text[pos] == ",":
                self.flow_fail("an unexpected ',' in a flow sequence", pos)
            item, pos = self.flow_node(pos)
            pos = self.flow_ws(pos)
            if pos < len(text) and text[pos] == ":":
                # a single `key: value` pair inside a sequence
                if not isinstance(item, Scalar):
                    self.unsupported("complex key", self.index.line(pos) - 1)
                pos = self.flow_ws(pos + 1)
                if pos < len(text) and text[pos] in ",]":
                    value: Node = self.flow_empty(pos)
                else:
                    value, pos = self.flow_node(pos)
                    pos = self.flow_ws(pos)
                entry = Entry(item.text, item.line, item.col, value)
                box = self.flow_box(item.span[0], _end_of(value)[2])
                items.append(Map([entry], *box))
            else:
                items.append(item)
            if pos >= len(text):
                self.flow_fail("flow collection is never closed", start)
            if text[pos] == ",":
                pos += 1
            elif text[pos] == "]":
                pos += 1
                break
            elif text[pos] in "}":
                self.flow_fail("unbalanced brackets in a flow collection", pos)
            else:
                self.flow_fail("expected ',' or ']' in a flow sequence", pos)
        return Seq(items, *self.flow_box(start, pos)), pos

    def flow_map(self, start: int) -> Tuple[Map, int]:
        text = self.text
        slots: List[Union[Entry, List[Entry]]] = []
        seen: Set[str] = set()
        pos = start + 1
        while True:
            pos = self.flow_ws(pos)
            if pos >= len(text):
                self.flow_fail("flow collection is never closed", start)
            if text[pos] == "}":
                pos += 1
                break
            if text[pos] == ",":
                self.flow_fail("an unexpected ',' in a flow mapping", pos)
            line_index = self.index.line(pos) - 1
            key, pos = self.flow_node(pos)
            if not isinstance(key, Scalar):
                self.unsupported("complex key", line_index)
            pos = self.flow_ws(pos)
            if pos < len(text) and text[pos] == ":":
                pos = self.flow_ws(pos + 1)
                if pos < len(text) and text[pos] in ",}":
                    value: Node = self.flow_empty(pos)
                else:
                    value, pos = self.flow_node(pos)
                    pos = self.flow_ws(pos)
            else:
                value = self.flow_empty(key.span[1])
            if key.text == "<<" and key.style == "plain":
                slots.append(self.merge_entries(value, line_index))
            else:
                if key.text in seen:
                    self.fail(f"duplicate key {key.text!r}", line_index)
                seen.add(key.text)
                slots.append(Entry(key.text, key.line, key.col, value))
            if pos >= len(text):
                self.flow_fail("flow collection is never closed", start)
            if text[pos] == ",":
                pos += 1
            elif text[pos] == "}":
                pos += 1
                break
            elif text[pos] == "]":
                self.flow_fail("unbalanced brackets in a flow collection", pos)
            else:
                self.flow_fail("expected ',' or '}' in a flow mapping", pos)
        return Map(self.join_merges(slots), *self.flow_box(start, pos)), pos

    def merge_entries(self, value: Node, index: int) -> List[Entry]:
        if isinstance(value, Map):
            sources: List[Map] = [value]
        elif isinstance(value, Seq) and all(isinstance(i, Map) for i in value.items):
            sources = [i for i in value.items if isinstance(i, Map)]
        else:
            self.fail("a merge key needs a mapping or a list of mappings", index)
        found: List[Entry] = []
        for source in sources:
            for entry in source.entries:
                moved = self.copy_aliased(entry.value, index)
                found.append(Entry(entry.key, entry.key_line, entry.key_col, moved))
        return found

    @staticmethod
    def join_merges(slots: List[Union[Entry, List[Entry]]]) -> List[Entry]:
        """A mapping's entries: its own win over merged ones, an earlier merged mapping over a later."""
        own = {slot.key for slot in slots if isinstance(slot, Entry)}
        entries: List[Entry] = []
        taken: Set[str] = set()
        for slot in slots:
            if isinstance(slot, Entry):
                entries.append(slot)
                continue
            for entry in slot:
                if entry.key not in own and entry.key not in taken:
                    taken.add(entry.key)
                    entries.append(entry)
        return entries

    # -- document ----------------------------------------------------------

    def parse(self) -> Doc:
        size = len(self.lines)
        index = 0
        while index < size and self.lines[index].kind in ("blank", "comment"):
            index += 1
        if (
            index < size
            and self.lines[index].kind == "content"
            and self.lines[index].text.startswith("%")
        ):
            self.unsupported("directive", index)
        if index < size and self.lines[index].kind == "docstart":
            tail = self.lines[index].text[3:].strip()
            if tail and not tail.startswith("#"):
                self.unsupported("content after the document start", index)
            index += 1
        index = self.next_content(index)
        if index >= size:
            return Doc(None)
        first = self.lines[index]
        if first.kind == "docstart":
            self.unsupported("second document", index)
        if first.kind == "docend":
            return Doc(None)
        root, index = self.block_node(index, first.indent, -1)
        index = self.next_content(index)
        if index < size:
            line = self.lines[index]
            if line.kind == "docstart":
                self.unsupported("second document", index)
            if line.kind == "docend":
                later = self.next_content(index + 1)
                if later < size:
                    self.unsupported("second document", later)
            else:
                self.fail("unexpected content or bad indentation", index)
        return Doc(root)

    # -- block structure ---------------------------------------------------

    def block_node(self, index: int, col: int, parent: int) -> Tuple[Node, int]:
        return self.with_props(index, col, parent, self.plain_block_node, False)

    def plain_block_node(self, index: int, col: int, parent: int) -> Tuple[Node, int]:
        text = self.lines[index].text
        char = text[col]
        if char == "*":
            return self.alias_value(index, col)
        if char in "{[":
            return self.flow_value(index, col, key=True)
        if char == "?" and (col + 1 >= len(text) or text[col + 1] in " \t"):
            self.unsupported("complex key", index)
        if _is_item(text, col):
            return self.sequence(index, col)
        key = self.try_key(index, col)
        if key is not None:
            return self.mapping(index, col, key)
        return self.scalar_value(index, col, parent)

    def sequence(self, index: int, col: int) -> Tuple[Seq, int]:
        size = len(self.lines)
        items: List[Node] = []
        first = (index, col)
        while True:
            text = self.lines[index].text
            content = _skip_blanks(text, col + 1)
            if content >= len(text) or text[content] == "#":
                following = self.next_content(index + 1)
                if following < size and self.lines[following].indent > col:
                    item, index = self.block_node(
                        following, self.lines[following].indent, col
                    )
                else:
                    item = self.empty(index, len(text))
                    index += 1
            else:
                item, index = self.block_node(index, content, col)
            items.append(item)
            following = self.next_content(index)
            if following >= size:
                index = following
                break
            line = self.lines[following]
            if line.indent == col and _is_item(line.text, col):
                index = following
                continue
            if line.indent > col:
                self.fail("bad indentation of a sequence entry", following)
            index = following
            break
        end_line, end_col, end_span = _end_of(items[-1])
        node = Seq(
            items,
            first[0] + 1,
            first[1] + 1,
            end_line,
            end_col,
            (self.offset(first[0], first[1]), end_span),
        )
        return node, index

    def try_key(self, index: int, col: int) -> Optional[Tuple[str, int, int]]:
        text = self.lines[index].text
        if text[col] in "\"'":
            found = self.scan_quoted(index, col, text[col], single_line=True)
            if found is None:
                return None
            value, _, end = found
            colon = _skip_blanks(text, end)
            if text[colon : colon + 1] == ":" and (
                colon + 1 >= len(text) or text[colon + 1] in " \t"
            ):
                return value, col, colon
            return None
        if text[col] in "%@`,[]{}":
            return None
        position = col
        while True:
            colon = text.find(":", position)
            if colon < 0:
                return None
            if colon + 1 >= len(text) or text[colon + 1] in " \t":
                key = text[col:colon]
                if _COMMENT.search(key):
                    return None
                key = key.rstrip(" \t")
                if not key:
                    return None
                return key, col, colon
            position = colon + 1

    def mapping(
        self, index: int, col: int, first_key: Tuple[str, int, int]
    ) -> Tuple[Map, int]:
        size = len(self.lines)
        slots: List[Union[Entry, List[Entry]]] = []
        last: Optional[Node] = None  # the value that ends the mapping
        seen: Set[str] = set()
        start = (index, col)
        key = first_key
        while True:
            name, key_col, colon = key
            merge = name == "<<" and self.lines[index].text[key_col] not in "\"'"
            if not merge and name in seen:
                self.fail(f"duplicate key {name!r}", index)
            seen.add(name)
            key_line = index
            value, index = self.map_value(index, col, colon)
            last = value
            if merge:
                slots.append(self.merge_entries(value, key_line))
            else:
                slots.append(Entry(name, key_line + 1, key_col + 1, value))
            following = self.next_content(index)
            if following >= size:
                index = following
                break
            line = self.lines[following]
            if line.indent < col:
                index = following
                break
            if line.indent > col:
                self.fail("bad indentation of a mapping entry", following)
            self.key_start(following, col)
            found = None if _is_item(line.text, col) else self.try_key(following, col)
            if found is None:
                self.fail("expected a 'key: value' entry", following)
            key = found
            index = following
        assert last is not None
        end_line, end_col, end_span = _end_of(last)
        node = Map(
            self.join_merges(slots),
            start[0] + 1,
            start[1] + 1,
            end_line,
            end_col,
            (self.offset(start[0], start[1]), end_span),
        )
        return node, index

    def key_start(self, index: int, col: int) -> None:
        text = self.lines[index].text
        char = text[col]
        if char in "&!":
            self.unsupported("anchor or tag on a key", index)
        if char == "*":
            self.alias_value(index, col)
        if char in "{[":
            self.flow_value(index, col, key=True)
        if char == "?" and (col + 1 >= len(text) or text[col + 1] in " \t"):
            self.unsupported("complex key", index)

    def map_value(self, index: int, col: int, colon: int) -> Tuple[Node, int]:
        text = self.lines[index].text
        content = _skip_blanks(text, colon + 1)
        if _is_item(text, content):
            self.fail("block sequence entries are not allowed here", index)
        if content >= len(text) or text[content] == "#":
            following = self.next_content(index + 1)
            if following < len(self.lines):
                line = self.lines[following]
                if line.indent > col:
                    return self.block_node(following, line.indent, col)
                if line.indent == col and _is_item(line.text, col):
                    return self.block_node(following, col, col)
            return self.empty(index, colon + 1), index + 1
        return self.with_props(index, content, col, self.inline_value, True)

    # -- scalars -----------------------------------------------------------

    def inline_value(self, index: int, col: int, parent: int) -> Tuple[Node, int]:
        text = self.lines[index].text
        char = text[col]
        if char == "*":
            return self.alias_value(index, col)
        if char in "{[":
            return self.flow_value(index, col, key=False)
        if char == "?" and (col + 1 >= len(text) or text[col + 1] in " \t"):
            self.unsupported("complex key", index)
        return self.scalar_value(index, col, parent)

    def scalar_value(self, index: int, col: int, parent: int) -> Tuple[Scalar, int]:
        text = self.lines[index].text
        char = text[col]
        if char in "|>":
            return self.block_scalar(index, col, parent)
        if char in "\"'":
            found = self.scan_quoted(index, col, char, single_line=False)
            assert found is not None
            value, end_index, end_col = found
            tail = self.lines[end_index].text[end_col:]
            rest = tail.strip(" \t")
            if rest and not rest.startswith("#"):
                self.fail("unexpected text after a quoted scalar", end_index)
            span = (self.offset(index, col), self.offset(end_index, end_col))
            style = "double" if char == '"' else "single"
            scalar = Scalar(
                value,
                style,
                index + 1,
                col + 1,
                end_index + 1,
                end_col + 1,
                span,
                self.text[span[0] : span[1]],
            )
            return scalar, end_index + 1
        return self.plain_scalar(index, col, parent)

    def scan_quoted(
        self, index: int, col: int, quote: str, single_line: bool
    ) -> Optional[Tuple[str, int, int]]:
        """Read a quoted scalar from the opening quote at `col`: (decoded text, line of
        the closing quote, column after it), or None when `single_line` and it
        doesn't close on this line.
        """
        size = len(self.lines)
        buf: List[str] = []
        protect = 0
        line_index, pos = index, col + 1
        while True:
            text = self.lines[line_index].text
            length = len(text)
            escaped_break = False
            while pos < length:
                char = text[pos]
                if char == quote:
                    if quote == "'" and text[pos + 1 : pos + 2] == "'":
                        buf.append("'")
                        protect = len(buf)
                        pos += 2
                        continue
                    return "".join(buf), line_index, pos + 1
                if char == "\\" and quote == '"':
                    if pos + 1 >= length:
                        escaped_break = True
                        pos = length
                        break
                    code = text[pos + 1]
                    if code in _HEX_ESCAPES:
                        width = _HEX_ESCAPES[code]
                        digits = text[pos + 2 : pos + 2 + width]
                        try:
                            if len(digits) != width:
                                raise ValueError
                            char = chr(int(digits, 16))
                            if "\ud800" <= char <= "\udfff":
                                self.fail(
                                    "a lone surrogate is not a character", line_index
                                )
                            buf.append(char)
                        except (ValueError, OverflowError):
                            self.fail(
                                f"bad escape sequence '\\{code}{digits}'", line_index
                            )
                        pos += 2 + width
                    elif code in _ESCAPES:
                        buf.append(_ESCAPES[code])
                        pos += 2
                    else:
                        self.fail(f"unknown escape sequence '\\{code}'", line_index)
                    protect = len(buf)
                    continue
                buf.append(char)
                pos += 1
            if single_line:
                return None
            if not escaped_break:
                while len(buf) > protect and buf[-1] in " \t":
                    buf.pop()
            line_index += 1
            blanks = 0
            while line_index < size and not self.lines[line_index].text.strip(" \t"):
                blanks += 1
                line_index += 1
            if line_index >= size:
                kind = "double" if quote == '"' else "single"
                self.fail(f"unterminated {kind}-quoted string", index)
            pos = _skip_blanks(self.lines[line_index].text, 0)
            if escaped_break:
                buf.append("\n" * blanks)
            else:
                buf.append(" " if blanks == 0 else "\n" * blanks)
            protect = len(buf)

    def plain_part(self, index: int, col: int) -> Tuple[str, bool]:
        text = self.lines[index].text
        match = _COMMENT.search(text, col)
        part = text[col : match.start()] if match else text[col:]
        part = part.rstrip(" \t")
        if _MAP_VALUE.search(part):
            self.fail("mapping values are not allowed here", index)
        return part, match is not None

    def plain_scalar(self, index: int, col: int, parent: int) -> Tuple[Scalar, int]:
        first_char = self.lines[index].text[col]
        if first_char in "%@`,[]{}":
            self.fail(f"a plain scalar can't start with {first_char!r}", index)
        part, commented = self.plain_part(index, col)
        pieces = [part]
        end_index, end_col = index, col + len(part)
        following = index + 1
        blanks = 0
        size = len(self.lines)
        while not commented and following < size:
            line = self.lines[following]
            if line.kind == "blank":
                blanks += 1
                following += 1
                continue
            if line.kind != "content" or line.indent <= parent:
                break
            start = _skip_blanks(line.text, 0)
            part, commented = self.plain_part(following, start)
            pieces.append(" " if blanks == 0 else "\n" * blanks)
            pieces.append(part)
            blanks = 0
            end_index, end_col = following, start + len(part)
            following += 1
        span = (self.offset(index, col), self.offset(end_index, end_col))
        scalar = Scalar(
            "".join(pieces),
            "plain",
            index + 1,
            col + 1,
            end_index + 1,
            end_col + 1,
            span,
            self.text[span[0] : span[1]],
        )
        return scalar, end_index + 1

    def block_scalar(self, index: int, col: int, parent: int) -> Tuple[Scalar, int]:
        header_line = self.lines[index].text
        match = _BLOCK_HEADER.match(header_line, col)
        if match is None:
            self.fail("bad block scalar header", index)
        tail = header_line[match.end() :].strip(" \t")
        if tail and not tail.startswith("#"):
            self.fail("bad block scalar header", index)
        style = "literal" if match.group(1) == "|" else "folded"
        modifiers = match.group(2)
        header = match.group(1) + modifiers
        digit = re.search("[1-9]", modifiers)
        chomp = "-" if "-" in modifiers else ("+" if "+" in modifiers else "")
        size = len(self.lines)
        begin = index + 1
        indent: Optional[int] = None
        if digit:
            indent = max(parent, 0) + int(digit.group())
        else:
            probe = begin
            while probe < size and not self.lines[probe].text.strip(" \t"):
                probe += 1
            if probe < size and self.lines[probe].kind in ("content", "comment"):
                spaces = self.lines[probe].indent
                if spaces > parent:
                    indent = spaces
        body: List[Tuple[int, str]] = []
        following = begin
        if indent is not None:
            while following < size:
                line = self.lines[following]
                if line.kind in ("docstart", "docend"):
                    break
                text = line.text
                if not text.strip(" \t"):
                    body.append(
                        (following, text[indent:] if len(text) > indent else "")
                    )
                elif len(text) - len(text.lstrip(" ")) < indent:
                    break
                else:
                    body.append((following, text[indent:]))
                following += 1
        filled = [i for i, (_, t) in enumerate(body) if t]
        lines_text = [t for _, t in body]
        if not filled:
            trailing = len(body)
            text_out = "\n" * trailing if chomp == "+" else ""
            at = self.offset(index, len(header_line))
            scalar = Scalar(
                text_out,
                style,
                index + 1,
                len(header_line) + 1,
                index + 1,
                len(header_line) + 1,
                (at, at),
                "",
                header,
                indent or 0,
            )
            return scalar, following
        last = filled[-1]
        trailing = self.breaks(body[last + 1 :])
        used = lines_text[: last + 1]
        if style == "literal":
            joined = "\n".join(used)
        else:
            joined = self.fold(used)
        first_line = body[filled[0]][0]
        last_line = body[last][0]
        line_end = self.lines[last_line].start + len(self.lines[last_line].text)
        newline = "\n" if line_end < len(self.text) else ""
        if chomp == "-":
            text_out = joined
        elif chomp == "+":
            text_out = joined + newline + "\n" * trailing
        else:
            text_out = joined + newline
        span = (
            self.lines[first_line].start,
            self.lines[last_line].start + len(self.lines[last_line].text),
        )
        scalar = Scalar(
            text_out,
            style,
            first_line + 1,
            1,
            last_line + 1,
            len(self.lines[last_line].text) + 1,
            span,
            self.text[span[0] : span[1]],
            header,
            indent or 0,
        )
        return scalar, following

    def breaks(self, body: List[Tuple[int, str]]) -> int:
        return sum(
            1
            for number, _ in body
            if self.lines[number].start + len(self.lines[number].text) < len(self.text)
        )

    @staticmethod
    def fold(lines: List[str]) -> str:
        out = ""
        previous_more = False
        pending = 0
        first = True
        for text in lines:
            if text == "":
                pending += 1
                continue
            more = text[0] in " \t"
            if first:
                out = "\n" * pending + text
                first = False
            else:
                if not more and not previous_more:
                    out += " " if pending == 0 else "\n" * pending
                else:
                    out += "\n" + "\n" * pending
                out += text
            pending = 0
            previous_more = more
        return out


def read(text: str) -> Optional[Node]:
    """Read `text` as a document: the root node, or None when empty. Raises `ParseError`
    (rule `yaml-unsupported` for valid YAML this reader does not read).
    """
    try:
        return _Parser(text).parse().root
    except RecursionError:
        raise ParseError("the document is nested too deeply", 1) from None
