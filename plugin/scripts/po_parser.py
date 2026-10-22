"""Parser for gettext catalogs (`.po` and `.pot`).

Reads entries with `msgctxt`, `msgid`, `msgid_plural`, `msgstr` and
`msgstr[n]`, continuation lines, flags, the header entry and obsolete entries.
Every raw `msgstr` keeps its line and character span. The first problem in the
file is returned as a parse error with its line.
Standard library only; no network access.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from locale_model import (
    PLURAL,
    STRING,
    FileError,
    ParsedFile,
    Unit,
    Value,
)
from textfile import TextDecodeError, read_text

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
    "'": "'",
    "?": "?",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
}
_OCTAL = "01234567"
_HEX = "0123456789abcdefABCDEF"


class _Stop(Exception):
    def __init__(self, message: str, line: int, col: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col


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
    ctxt: Optional[_Str] = None
    msgid: Optional[_Str] = None
    plural: Optional[_Str] = None
    msgstr: Optional[_Str] = None
    forms: List[Tuple[int, _Str]] = field(default_factory=list)


def _unquote(content: str, line: int, col: int) -> Tuple[str, int]:
    """Decode a quoted string at the start of `content`; return it and its length."""
    if not content.startswith('"'):
        raise _Stop("a string must start with a quote", line, col)
    out: List[str] = []
    i = 1
    while True:
        if i >= len(content):
            raise _Stop("the string is not closed", line, col)
        char = content[i]
        if char == '"':
            return "".join(out), i + 1
        if char != "\\":
            out.append(char)
            i += 1
            continue
        i += 1
        if i >= len(content):
            raise _Stop("the string is not closed", line, col)
        esc = content[i]
        if esc in _SIMPLE_ESCAPES:
            out.append(_SIMPLE_ESCAPES[esc])
            i += 1
        elif esc in _OCTAL:
            j = i
            while j < len(content) and j < i + 3 and content[j] in _OCTAL:
                j += 1
            out.append(chr(int(content[i:j], 8)))
            i = j
        elif esc == "x":
            j = i + 1
            while j < len(content) and content[j] in _HEX:
                j += 1
            if j == i + 1:
                raise _Stop("the escape \\x has no digits", line, col + i - 1)
            try:
                out.append(chr(int(content[i + 1 : j], 16)))
            except (ValueError, OverflowError):
                raise _Stop(
                    "the escape \\x is out of range", line, col + i - 1
                ) from None
            i = j
        else:
            raise _Stop(f"unknown escape \\{esc}", line, col + i - 1)


class _Reader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = text.split("\n")
        offsets = [0]
        for line in self.lines:
            offsets.append(offsets[-1] + len(line) + 1)
        self.offsets = offsets
        self.entries: List[_Entry] = []
        self.current: Optional[_Entry] = None
        self.last: Optional[str] = None  # last keyword of the current entry
        self.last_str: Optional[_Str] = None
        self.flags: Tuple[str, ...] = ()
        self.last_target: Tuple[str, Optional[int]] = ("", None)

    def _string(self, content: str, index: int, indent: int) -> _Str:
        line_no = index + 1
        col = indent + 1
        text, length = _unquote(content, line_no, col)
        if content[length:].strip():
            raise _Stop("unexpected text after the string", line_no, col + length)
        base = self.offsets[index] + indent
        return _Str(text, base, base + length, line_no, col, line_no)

    def _finish(self) -> None:
        entry = self.current
        if entry is None:
            return
        if entry.msgid is None:
            raise _Stop("the entry has no msgid", entry.line)
        if entry.plural is None and entry.msgstr is None:
            raise _Stop("the entry has no msgstr", entry.line)
        if entry.plural is not None and not entry.forms:
            raise _Stop("the plural entry has no msgstr[n]", entry.line)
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
            entry = _Entry(line, self.flags)
            self.flags = ()
            self.current = entry
        if word == "msgctxt":
            if entry.ctxt is not None or entry.msgid is not None:
                raise _Stop("msgctxt is out of order", line)
            entry.ctxt = string
        elif word == "msgid":
            if entry.msgid is not None or entry.plural is not None:
                raise _Stop("msgid is out of order", line)
            entry.msgid = string
        elif word == "msgid_plural":
            if (
                entry.msgid is None
                or entry.plural is not None
                or entry.msgstr is not None
                or entry.forms
            ):
                raise _Stop("msgid_plural is out of order", line)
            entry.plural = string
        elif index is None:
            if (
                entry.msgid is None
                or entry.plural is not None
                or entry.msgstr is not None
            ):
                raise _Stop("msgstr is out of order", line)
            entry.msgstr = string
        else:
            if entry.msgid is None or entry.plural is None or entry.msgstr is not None:
                raise _Stop("msgstr[n] needs a msgid_plural before it", line)
            if any(n == index for n, _ in entry.forms):
                raise _Stop(f"msgstr[{index}] appears twice", line)
            entry.forms.append((index, string))
        self.last = word
        self.last_str = string
        self.last_target = (word, index)

    def _continue(self, content: str, index: int, indent: int) -> None:
        if self.last_str is None or self.current is None:
            raise _Stop("a string has no keyword before it", index + 1)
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
                self._finish()
                self.flags = ()
                continue
            if stripped.startswith("#"):
                if stripped.startswith("#~"):
                    self._finish()
                    self.flags = ()
                    continue
                if self.current is not None and self.last is not None:
                    self._finish()
                if stripped.startswith("#,"):
                    names = tuple(
                        name.strip() for name in stripped[2:].split(",") if name.strip()
                    )
                    self.flags = self.flags + names
                continue
            if stripped.startswith('"'):
                self._continue(stripped, index, indent)
                continue
            match = _KEYWORD.match(stripped)
            if match is None:
                raise _Stop("this line is not part of a PO entry", line_no, indent + 1)
            word, number = match.group(1), match.group(2)
            if number is not None and word != "msgstr":
                raise _Stop("this line is not part of a PO entry", line_no, indent + 1)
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


def _value(string: _Str, text: str, form: Optional[str]) -> Value:
    return Value(
        text=string.text,
        raw=text[string.start : string.end],
        line=string.line,
        col=string.col,
        end_line=string.end_line,
        span=(string.start, string.end),
        form=form,
        style="double",
    )


def parse_text(text: str, encoding: str = "utf-8") -> ParsedFile:
    """Parse decoded `text` as a PO or POT catalog."""
    parsed = ParsedFile(FORMAT, encoding=encoding)
    try:
        entries = _Reader(text).run()
    except _Stop as stop:
        return ParsedFile(
            FORMAT,
            errors=[FileError(stop.message, stop.line, stop.col)],
            encoding=encoding,
        )
    seen = set()
    for entry in entries:
        assert entry.msgid is not None
        ident = (entry.ctxt.text if entry.ctxt is not None else None, entry.msgid.text)
        if ident in seen:
            first = entry.ctxt if entry.ctxt is not None else entry.msgid
            return ParsedFile(
                FORMAT,
                errors=[FileError("the entry appears twice", first.line, first.col)],
                encoding=encoding,
            )
        seen.add(ident)
    for entry in entries:
        assert entry.msgid is not None
        if entry.ctxt is None and entry.msgid.text == "" and entry.msgstr is not None:
            parsed.header = _header(entry.msgstr.text)
            language = parsed.header.get("Language", "")
            parsed.language = language or None
            continue
        key = entry.msgid.text
        if entry.ctxt is not None:
            key = f"{entry.ctxt.text}\x04{key}"
        if entry.plural is not None:
            values = [_value(s, text, str(n)) for n, s in entry.forms]
            kind = PLURAL
        else:
            assert entry.msgstr is not None
            values = [_value(entry.msgstr, text, None)]
            kind = STRING
        parsed.units.append(
            Unit(
                key,
                kind,
                values,
                entry.msgid.line,
                source_text=entry.msgid.text,
                source_plural=entry.plural.text if entry.plural is not None else None,
                flags=entry.flags,
            )
        )
    return parsed


def parse(path: Union[str, "Path"]) -> ParsedFile:
    """Read and parse the file at `path`. A decoding error is a parse failure."""
    try:
        text, encoding = read_text(path, declared="po")
    except TextDecodeError as exc:
        return ParsedFile(
            FORMAT,
            errors=[FileError(f"the file is not valid {exc.encoding}", exc.line)],
            encoding=exc.encoding,
        )
    return parse_text(text, encoding)


def nplurals(parsed: ParsedFile) -> Optional[int]:
    """The `nplurals` of the header's `Plural-Forms`, or None when not a number."""
    match = _NPLURALS.search(parsed.header.get("Plural-Forms", ""))
    return int(match.group(1)) if match else None


def is_untranslated(unit: Unit) -> bool:
    """A fuzzy entry, or one whose `msgstr` texts are all empty, has no translation."""
    return "fuzzy" in unit.flags or all(value.text == "" for value in unit.values)
