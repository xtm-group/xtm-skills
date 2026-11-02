"""Parser for gettext catalogs (`.po` and `.pot`).

`parse_text` returns the entries Transifex stores (the header and obsolete
entries are not entries) or raises `ParseError` at the first problem;
`parse_catalog` also returns the header.
Standard library only; no network access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from locale_entries import Entry, LineIndex, ParseError
from textfile import declared_encoding, read_and_parse

FORMAT = "PO"

_KEYWORD = re.compile(
    r"(msgctxt|msgid_plural|msgid|msgstr)(?:\[(\d{1,9})\])?(?=[\s\"]|$)"
)
_NPLURALS = re.compile(r"nplurals\s*=\s*(\d{1,3})(?!\d)")
_SIMPLE_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "\\": "\\",
    '"': '"',
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
}
_OCTAL = "01234567"
_HEX = "0123456789abcdefABCDEF"


@dataclass
class _Str:
    """A quoted string, possibly over continuation lines."""

    text: str
    start: int
    end: int
    line: int
    col: int
    end_line: int


@dataclass
class _Entry:
    line: int
    flags: Tuple[str, ...] = ()
    comments: List[str] = field(default_factory=list)  # the `#.` lines
    tcomments: List[str] = field(default_factory=list)  # translator comments
    ctxt: Optional[_Str] = None
    msgid: Optional[_Str] = None
    plural: Optional[_Str] = None
    msgstr: Optional[_Str] = None
    forms: List[Tuple[int, _Str]] = field(default_factory=list)


def _unquote(
    content: str, line: int, col: int, encoding: str = "utf-8"
) -> Tuple[str, int]:
    """Decode a quoted string at the start of `content`; return it and its length.

    Octal and `\\x` escapes are bytes; a run of them is decoded in `encoding`.
    """
    if not content.startswith('"'):
        raise ParseError("a string must start with a quote", line, col)
    out: List[str] = []
    pending = bytearray()

    def flush() -> None:
        if pending:
            try:
                out.append(pending.decode(encoding))
            except UnicodeDecodeError:
                raise ParseError(
                    f"the escapes are not valid {encoding}", line, col
                ) from None
            pending.clear()

    i = 1
    while True:
        if i >= len(content):
            raise ParseError("the string is not closed", line, col)
        char = content[i]
        if char == '"':
            flush()
            return "".join(out), i + 1
        if char != "\\":
            flush()
            out.append(char)
            i += 1
            continue
        i += 1
        if i >= len(content):
            raise ParseError("the string is not closed", line, col)
        esc = content[i]
        if esc in _OCTAL:
            j = i
            while j < len(content) and j < i + 3 and content[j] in _OCTAL:
                j += 1
            pending.append(int(content[i:j], 8) & 0xFF)
            i = j
        elif esc == "x":
            j = i + 1
            while j < len(content) and content[j] in _HEX:
                j += 1
            if j == i + 1:
                raise ParseError("the escape \\x has no digits", line, col + i - 1)
            pending.append(int(content[i + 1 : j], 16) & 0xFF)
            i = j
        elif esc in _SIMPLE_ESCAPES:
            flush()
            out.append(_SIMPLE_ESCAPES[esc])
            i += 1
        else:
            raise ParseError(f"unknown escape \\{esc}", line, col + i - 1)


class _Reader:
    def __init__(self, text: str, encoding: str) -> None:
        self.text = text
        self.encoding = encoding
        self.lines = text.split("\n")
        self.starts = LineIndex(text).starts
        self.entries: List[_Entry] = []
        self.current: Optional[_Entry] = None
        self.last: Optional[str] = None  # last keyword of the current entry
        self.last_str: Optional[_Str] = None
        self._reset_pending()
        self.last_target: Tuple[str, Optional[int]] = ("", None)
        self.at_start = True  # only translator comments read so far

    def _reset_pending(self) -> None:
        """Forget the flags and comments read for the next entry."""
        self.flags: Tuple[str, ...] = ()
        self.comments: List[str] = []
        self.tcomments: List[str] = []

    def _string(self, content: str, index: int, indent: int) -> _Str:
        line_no = index + 1
        col = indent + 1
        text, length = _unquote(content, line_no, col, self.encoding)
        if content[length:].strip():
            raise ParseError("unexpected text after the string", line_no, col + length)
        base = self.starts[index] + indent
        return _Str(text, base, base + length, line_no, col, line_no)

    def _finish(self) -> None:
        entry = self.current
        if entry is None:
            return
        if entry.msgid is None:
            raise ParseError("the entry has no msgid", entry.line)
        if entry.plural is None and entry.msgstr is None:
            raise ParseError("the entry has no msgstr", entry.line)
        if entry.plural is not None and not entry.forms:
            raise ParseError("the plural entry has no msgstr[n]", entry.line)
        self.entries.append(entry)
        self.current = None
        self.last = None
        self.last_str = None

    def _keyword(
        self, word: str, index: Optional[int], string: _Str, line: int
    ) -> None:
        entry = self.current
        if (
            entry is not None
            and word in ("msgctxt", "msgid")
            and (entry.msgstr is not None or entry.forms)
        ):
            self._finish()
            entry = None
        if entry is None:
            entry = _Entry(line, self.flags, self.comments, self.tcomments)
            self._reset_pending()
            self.current = entry
        if word == "msgctxt":
            if entry.ctxt is not None or entry.msgid is not None:
                raise ParseError("msgctxt is out of order", line)
            entry.ctxt = string
        elif word == "msgid":
            if entry.msgid is not None or entry.plural is not None:
                raise ParseError("msgid is out of order", line)
            entry.msgid = string
        elif word == "msgid_plural":
            if (
                entry.msgid is None
                or entry.plural is not None
                or entry.msgstr is not None
                or entry.forms
            ):
                raise ParseError("msgid_plural is out of order", line)
            entry.plural = string
        elif index is None:
            if (
                entry.msgid is None
                or entry.plural is not None
                or entry.msgstr is not None
            ):
                raise ParseError("msgstr is out of order", line)
            entry.msgstr = string
        else:
            if entry.msgid is None or entry.plural is None or entry.msgstr is not None:
                raise ParseError("msgstr[n] needs a msgid_plural before it", line)
            if index != len(entry.forms):
                raise ParseError("plural form has wrong index", line)
            entry.forms.append((index, string))
        self.last = word
        self.last_str = string
        self.last_target = (word, index)

    def _continue(self, content: str, index: int, indent: int) -> None:
        if self.last_str is None or self.current is None:
            raise ParseError("a string has no keyword before it", index + 1)
        part = self._string(content, index, indent)
        prior = self.last_str
        merged = _Str(
            prior.text + part.text,
            prior.start,
            part.end,
            prior.line,
            prior.col,
            part.end_line,
        )
        entry = self.current
        word, number = self.last_target
        if word == "msgctxt":
            entry.ctxt = merged
        elif word == "msgid":
            entry.msgid = merged
        elif word == "msgid_plural":
            entry.plural = merged
        elif number is None:
            entry.msgstr = merged
        else:
            entry.forms = [(n, merged if n == number else s) for n, s in entry.forms]
        self.last_str = merged

    def run(self) -> List[_Entry]:
        for index, raw_line in enumerate(self.lines):
            line_no = index + 1
            content = raw_line.rstrip("\r")
            stripped = content.lstrip(" \t")
            indent = len(content) - len(stripped)
            if not stripped.strip():
                continue
            if stripped.startswith("#"):
                if stripped.startswith("#~"):
                    self.at_start = False
                    self._finish()
                    self._reset_pending()
                    continue
                if self.current is not None and self.last is not None:
                    self._finish()
                if stripped.startswith("#,"):
                    names = tuple(
                        name.strip() for name in stripped[2:].split(",") if name.strip()
                    )
                    self.flags = self.flags + names
                comment = stripped.strip()  # as polib reads comments
                tokens = comment.split(None, 1)
                if tokens[0] == "#" or tokens[0].startswith("##"):
                    text = comment.lstrip("#")
                    # polib gives the lines that start the file to its header,
                    # and drops bare lines before an entry's first one with text
                    if not self.at_start and (text or self.tcomments):
                        self.tcomments.append(text[1:] if text[:1] == " " else text)
                    continue
                if len(tokens) > 1:  # polib skips a bare `#.`, `#,` or `#:`
                    self.at_start = False
                if tokens[0] == "#." and len(tokens) > 1:
                    self.comments.append(comment[3:])
                continue
            self.at_start = False
            if stripped.startswith('"'):
                self._continue(stripped, index, indent)
                continue
            match = _KEYWORD.match(stripped)
            if match is None:
                raise ParseError(
                    "this line is not part of a PO entry", line_no, indent + 1
                )
            word, number = match.group(1), match.group(2)
            if number is not None and word != "msgstr":
                raise ParseError(
                    "this line is not part of a PO entry", line_no, indent + 1
                )
            rest = stripped[match.end() :]
            lead = len(rest) - len(rest.lstrip(" \t"))
            string = self._string(
                rest.lstrip(" \t"), index, indent + match.end() + lead
            )
            self._keyword(
                word, None if number is None else int(number), string, line_no
            )
        self._finish()
        return self.entries


def _header(text: str) -> Dict[str, str]:
    header: Dict[str, str] = {}
    for line in text.split("\n"):
        name, sep, value = line.partition(":")
        if sep and name.strip():
            header[name.strip()] = value.strip()
    return header


def _catalog(
    text: str,
) -> Tuple[List[_Entry], Dict[str, str], Optional[_Entry]]:
    """The entries after the header, the header fields and the header entry."""
    entries = _Reader(text, declared_encoding(text, "po")).run()
    seen = set()
    for entry in entries:
        assert entry.msgid is not None
        ident = (entry.ctxt.text if entry.ctxt is not None else None, entry.msgid.text)
        if ident in seen:
            first = entry.ctxt if entry.ctxt is not None else entry.msgid
            raise ParseError(
                "the entry appears twice", first.line, first.col, rule="duplicate-key"
            )
        seen.add(ident)
    header: Dict[str, str] = {}
    head: Optional[_Entry] = None
    rest = []
    for entry in entries:
        assert entry.msgid is not None
        if entry.ctxt is None and entry.msgid.text == "" and entry.msgstr is not None:
            header = _header(entry.msgstr.text)
            head = entry
        else:
            rest.append(entry)
    return rest, header, head


def _key(entry: _Entry) -> str:
    assert entry.msgid is not None
    if entry.ctxt is None:
        return entry.msgid.text
    return f"{entry.ctxt.text}\x04{entry.msgid.text}"


def parse_catalog(text: str) -> Tuple[List[Entry], Dict[str, str]]:
    """Parse decoded `text` as a PO or POT catalog: its entries and header."""
    entries, header, _ = _catalog(text)
    found = []
    for entry in entries:
        assert entry.msgid is not None
        plurals: Dict[str, str] = {}
        text_value = ""
        if entry.plural is not None:
            plurals = {str(n): s.text for n, s in entry.forms}
        else:
            assert entry.msgstr is not None
            text_value = entry.msgstr.text
        first = entry.ctxt if entry.ctxt is not None else entry.msgid
        note = None
        if entry.comments or entry.tcomments:
            # Transifex's note: the `#.` lines, a newline, the translator lines.
            note = "\n".join(entry.comments) + "\n" + "\n".join(entry.tcomments)
        found.append(
            Entry(
                key=_key(entry),
                text=text_value,
                plurals=plurals,
                line=first.line,
                context=entry.ctxt.text if entry.ctxt is not None else None,
                flags=entry.flags,
                source=entry.msgid.text,
                source_plural=entry.plural.text if entry.plural is not None else None,
                note=note,
            )
        )
    return found, header


def parse_text(text: str) -> List[Entry]:
    return parse_catalog(text)[0]


def parse(path: Union[str, "Path"]) -> List[Entry]:
    return read_and_parse(path, parse_text, declared="po")


def header_nplurals(header: Dict[str, str]) -> Optional[int]:
    """The `nplurals` of a header's `Plural-Forms`, or None when not a number."""
    match = _NPLURALS.search(header.get("Plural-Forms", ""))
    return int(match.group(1)) if match else None
