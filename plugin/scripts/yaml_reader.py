"""A small YAML reader for locale files, with lines and spans.

It reads a subset of YAML: block mappings and sequences; plain, single-quoted
and double-quoted scalars; literal and folded block scalars with chomping and
indent indicators; comments; and one optional leading `---`. Every node has its
start and end line and column, and every scalar the character span of its raw
text. No scalar is typed: `yes`, `1` and `null` stay text.

`read(text)` returns a `Doc`, a `YamlError` (the text is not valid in this
subset) or an `Unsupported` (valid YAML this reader does not read: anchors,
`<<:` merges, flow collections, tags, complex keys, directives and a second
document). It never guesses at a construct it does not read. An alias is an
error, since the reader stops at the anchor that could define it, and so is a
flow collection that never closes or has text after it.
Standard library only; no network access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, NoReturn, Optional, Set, Tuple, Union


@dataclass
class Scalar:
    """A scalar. `style` is plain, single, double, literal or folded.

    `span` is the character span of the raw text: the whole token for a plain or
    quoted scalar (quotes included), the content lines for a block scalar (from
    the start of its first line to the end of its last). Columns are 1-based and
    `end_col` is the column after the last character. `header` (`|-`, `>2`) and
    `indent` are set for a block scalar.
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


@dataclass
class Seq:
    items: List[Node]
    line: int
    col: int
    end_line: int
    end_col: int
    span: Tuple[int, int]


Node = Union[Scalar, Map, Seq]


@dataclass
class Doc:
    root: Optional[Node]


@dataclass
class YamlError:
    message: str
    line: int


@dataclass
class Unsupported:
    construct: str
    line: int


class _Stop(Exception):
    def __init__(self, result: Union[YamlError, Unsupported]) -> None:
        super().__init__()
        self.result = result


@dataclass
class _Line:
    start: int
    text: str
    indent: int  # leading spaces; -1 for a document marker
    kind: str  # blank, comment, content, docstart, docend
    tab: bool  # a tab follows the indent spaces, before the content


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

    # -- helpers -----------------------------------------------------------

    def fail(self, message: str, index: int) -> NoReturn:
        raise _Stop(YamlError(message, index + 1))

    def unsupported(self, construct: str, index: int) -> NoReturn:
        raise _Stop(Unsupported(construct, index + 1))

    def offset(self, index: int, col: int) -> int:
        return self.lines[index].start + col

    def next_content(self, index: int) -> int:
        size = len(self.lines)
        while index < size:
            line = self.lines[index]
            if line.kind in ("blank", "comment"):
                index += 1
                continue
            if line.tab:
                self.fail("a tab can't be used for indentation", index)
            return index
        return size

    def empty(self, index: int, col: int) -> Scalar:
        at = self.offset(index, col)
        return Scalar("", "plain", index + 1, col + 1, index + 1, col + 1, (at, at), "")

    def guard(self, index: int, col: int, key: bool = True) -> None:
        """Stop at a node start this reader does not read.

        An alias is an error: the reader stops at the first anchor, so an alias
        it reaches is never defined. A flow collection is unsupported only when
        it closes and nothing but a comment, or a `:` when a key may start here,
        follows it.
        """
        text = self.lines[index].text
        char = text[col]
        if char == "&":
            self.unsupported("anchor", index)
        if char == "*":
            self.fail("undefined alias", index)
        if char == "!":
            self.unsupported("tag", index)
        if char in "{[":
            end_index, end_col = self.flow_end(index, col)
            tail = self.lines[end_index].text[end_col:].lstrip(" \t")
            colon = key and _MAP_VALUE.match(tail) is not None
            if tail and not tail.startswith("#") and not colon:
                self.fail("unexpected text after a flow collection", end_index)
            construct = "flow mapping" if char == "{" else "flow sequence"
            self.unsupported(construct, index)
        if char == "?" and (col + 1 >= len(text) or text[col + 1] in " \t"):
            self.unsupported("complex key", index)

    def flow_end(self, index: int, col: int) -> Tuple[int, int]:
        """Find where the flow collection opening at `col` closes.

        Returns (line, column after the closing bracket). Brackets inside quoted
        scalars and comments don't count.
        """
        closers = {"[": "]", "{": "}"}
        stack: List[str] = []
        quote = ""
        last = ""  # the last non-blank character outside quotes
        line_index, pos = index, col
        while line_index < len(self.lines):
            text = self.lines[line_index].text
            while pos < len(text):
                char = text[pos]
                if quote:
                    if char == "\\" and quote == '"':
                        pos += 1
                    elif char == quote:
                        if quote == "'" and text[pos + 1 : pos + 2] == "'":
                            pos += 1
                        else:
                            quote = ""
                elif char == "#" and (pos == 0 or text[pos - 1] in " \t[]{},"):
                    break
                elif char in "\"'" and last in "[{,:?":
                    quote = char
                elif char in closers:
                    stack.append(closers[char])
                elif char in "]}":
                    if stack.pop() != char:
                        self.fail(
                            "unbalanced brackets in a flow collection", line_index
                        )
                    if not stack:
                        return line_index, pos + 1
                if not quote and char not in " \t":
                    last = char
                pos += 1
            line_index, pos = line_index + 1, 0
        self.fail("flow collection is never closed", index)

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
        text = self.lines[index].text
        self.guard(index, col)
        if _is_item(text, col):
            return self.sequence(index, col)
        key = self.try_key(index, col)
        if key is not None:
            return self.mapping(index, col, key)
        return self.inline_value(index, col, parent)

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
        """Return (key, key column, colon column) when a key starts at `col`."""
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
        entries: List[Entry] = []
        seen: Set[str] = set()
        start = (index, col)
        key = first_key
        while True:
            name, key_col, colon = key
            if name in seen:
                self.fail(f"duplicate key {name!r}", index)
            if name == "<<" and self.lines[index].text[key_col] not in "\"'":
                self.unsupported("merge key", index)
            seen.add(name)
            key_line = index
            value, index = self.map_value(index, col, colon)
            entries.append(Entry(name, key_line + 1, key_col + 1, value))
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
            self.guard(following, col)
            found = None if _is_item(line.text, col) else self.try_key(following, col)
            if found is None:
                self.fail("expected a 'key: value' entry", following)
            key = found
            index = following
        end_line, end_col, end_span = _end_of(entries[-1].value)
        node = Map(
            entries,
            start[0] + 1,
            start[1] + 1,
            end_line,
            end_col,
            (self.offset(start[0], start[1]), end_span),
        )
        return node, index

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
        return self.inline_value(index, content, col)

    # -- scalars -----------------------------------------------------------

    def inline_value(self, index: int, col: int, parent: int) -> Tuple[Scalar, int]:
        text = self.lines[index].text
        self.guard(index, col, key=False)
        char = text[col]
        if char in "|>":
            return self.block_scalar(index, col, parent)
        if char in "\"'":
            found = self.scan_quoted(index, col, char, single_line=False)
            assert found is not None
            value, end_index, end_col = found
            tail = self.lines[end_index].text[end_col:]
            rest = tail.strip(" \t")
            if rest and not (rest.startswith("#") and tail[:1] in " \t"):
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
        """Read a quoted scalar from the opening quote at `col`.

        Returns (decoded text, line of the closing quote, column after it), or
        None when `single_line` and the quote doesn't close on this line.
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
                            buf.append(chr(int(digits, 16)))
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
        if first_char in "%@`":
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
        filled = [i for i, (_, t) in enumerate(body) if t.strip(" \t")]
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
        trailing = len(body) - (last + 1)
        used = lines_text[: last + 1]
        if style == "literal":
            joined = "\n".join(used)
        else:
            joined = self.fold(used)
        if chomp == "-":
            text_out = joined
        elif chomp == "+":
            text_out = joined + "\n" + "\n" * trailing
        else:
            text_out = joined + "\n"
        first_line = body[filled[0]][0]
        last_line = body[last][0]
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


def read(text: str) -> Union[Doc, YamlError, Unsupported]:
    """Read `text` as a document of the supported subset."""
    try:
        return _Parser(text).parse()
    except _Stop as stop:
        return stop.result
    except RecursionError:
        return YamlError("the document is nested too deeply", 1)
