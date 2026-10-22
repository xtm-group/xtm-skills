"""Span edits that keep every other byte of a locale file.

An `Edit` replaces the characters at a span of the decoded file with a new raw
text, after checking that the old raw text is still there. `encode_value`
builds the new raw text for a changed value in the style the file already uses
(JSON string, YAML scalar style, PO continuation lines, XML inner text), and
`apply_file` writes the result back with the file's own encoding, byte-order
mark and line endings. Standard library only; no network access.

`new_text` given to `encode_value` is the value as the parsers report it
(`Value.text`). For XML that is the inner XML, so markup and entities pass
through and only a bare `&` outside CDATA sections and comments is escaped. For
a YAML block scalar (`literal` or `folded`) the header is outside the span, so a
value the block cannot hold is refused instead of changing style, and the
trailing line breaks come from the header's chomping and the file.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

from textfile import read_text


class EditError(ValueError):
    """An edit cannot be made as asked. Nothing is written."""


class StaleEdit(EditError):
    """The old raw text of an edit is no longer at its span."""


@dataclass
class Edit:
    """Replace `old_raw` at `span` (character offsets in the decoded file)."""

    span: Tuple[int, int]
    old_raw: str
    new_raw: str


# --- encoding a value in the file's style ------------------------------------

_PIECE = re.compile(
    r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|U[0-9a-fA-F]{8}|[\s\S])|[\s\S]"
)
_JSON_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_YAML_ESCAPES = {
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "t": "\t",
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
    "L": "\u2028",
    "P": "\u2029",
}
_YAML_ESCAPE_OUT = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\t": "\\t", "\r": "\\r"}
_YAML_LINE_BREAKS = {"\x85": "\\N", "\u2028": "\\L", "\u2029": "\\P"}
_PO_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    '"': '"',
    "\\": "\\",
}
_PO_ESCAPE_OUT = {
    "\\": "\\\\",
    '"': '\\"',
    "\n": "\\n",
    "\t": "\\t",
    "\r": "\\r",
    "\a": "\\a",
    "\b": "\\b",
    "\f": "\\f",
    "\v": "\\v",
}
_PO_STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_BARE_AMP = re.compile(r"&(?!(?:#[0-9]+|#x[0-9a-fA-F]+|[A-Za-z_][\w.\-]*);)")
_XML_VERBATIM = re.compile(r"(<!\[CDATA\[[\s\S]*?\]\]>|<!--[\s\S]*?-->)")
_YAML_WORDS = {"true", "false", "null", "~", "yes", "no", "y", "n", "on", "off"}
_YAML_PLAIN_START = set("-?:,[]{}#&*!|>'\"%@`=")
_NUMBERISH = re.compile(r"^[-+.]?\d")

Piece = Tuple[str, str]


def _decode_pieces(
    inner: str, escapes: Dict[str, str], hex_forms: bool
) -> Optional[List[Piece]]:
    """Split a quoted body into (raw, text) pieces, or None when it is unclear."""
    pieces: List[Piece] = []
    for match in _PIECE.finditer(inner):
        raw = match.group()
        if len(raw) == 1:
            pieces.append((raw, raw))
            continue
        code = raw[1]
        if code in "uxU" and len(raw) > 2:
            if code != "u" and not hex_forms:
                return None
            text = chr(int(raw[2:], 16))
        elif code in escapes:
            text = escapes[code]
        else:
            return None
        pieces.append((raw, text))
    merged: List[Piece] = []
    for raw, text in pieces:
        if (
            merged
            and "\ud800" <= merged[-1][1] <= "\udbff"
            and "\udc00" <= text <= "\udfff"
        ):
            before_raw, before_text = merged.pop()
            merged.append(
                (
                    before_raw + raw,
                    chr(
                        0x10000
                        + ((ord(before_text) - 0xD800) << 10)
                        + (ord(text) - 0xDC00)
                    ),
                )
            )
        else:
            merged.append((raw, text))
    return merged


def _reuse(
    old_inner: str,
    new_text: str,
    fresh: Callable[[str], str],
    escapes: Dict[str, str],
    hex_forms: bool,
) -> str:
    """Encode `new_text`, keeping the old escapes of the untouched characters."""
    pieces = _decode_pieces(old_inner, escapes, hex_forms)
    if pieces is None:
        return fresh(new_text)
    start = 0
    head = 0
    while head < len(pieces) and new_text.startswith(pieces[head][1], start):
        start += len(pieces[head][1])
        head += 1
    stop = len(new_text)
    tail = len(pieces)
    while tail > head and stop - len(pieces[tail - 1][1]) >= start:
        if not new_text.endswith(pieces[tail - 1][1], 0, stop):
            break
        stop -= len(pieces[tail - 1][1])
        tail -= 1
    return (
        "".join(raw for raw, _ in pieces[:head])
        + fresh(new_text[start:stop])
        + "".join(raw for raw, _ in pieces[tail:])
    )


def _quoted_body(raw: str, quote: str) -> str:
    if len(raw) < 2 or raw[0] != quote or raw[-1] != quote:
        raise EditError("the old raw text is not a quoted string")
    return raw[1:-1]


def _json_fresh(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)[1:-1]


def _yaml_double_fresh(text: str) -> str:
    out: List[str] = []
    for char in text:
        if char in _YAML_ESCAPE_OUT:
            out.append(_YAML_ESCAPE_OUT[char])
        elif char in _YAML_LINE_BREAKS:
            out.append(_YAML_LINE_BREAKS[char])
        elif ord(char) < 0x20 or char == "\x7f":
            out.append("\\x%02x" % ord(char))
        else:
            out.append(char)
    return "".join(out)


def _has_special(text: str, allow_tab: bool) -> bool:
    for char in text:
        if char == "\t" and allow_tab:
            continue
        if ord(char) < 0x20 or char == "\x7f" or char in _YAML_LINE_BREAKS:
            return True
    return False


def _plain_can_hold(text: str) -> bool:
    if not text or text != text.strip(" ") or _has_special(text, False):
        return False
    if text[0] in _YAML_PLAIN_START or text.startswith("<<"):
        return False
    if text.lower() in _YAML_WORDS or _NUMBERISH.match(text):
        return False
    if ": " in text or " #" in text or text.endswith(":"):
        return False
    return not any(char in text for char in ",[]{}")


def _encode_yaml(style: str, old_raw: str, new_text: str) -> str:
    if style == "double":
        body = _quoted_body(old_raw, '"')
        if "\n" in body or "\r" in body:
            # a raw line break folds to a space, so its piece cannot be reused
            return '"%s"' % _yaml_double_fresh(new_text)
        return '"%s"' % _reuse(
            body,
            new_text,
            _yaml_double_fresh,
            _YAML_ESCAPES,
            True,
        )
    double = '"%s"' % _yaml_double_fresh(new_text)
    if style == "single":
        _quoted_body(old_raw, "'")
        if _has_special(new_text, True):
            return double
        return "'%s'" % new_text.replace("'", "''")
    if style == "plain":
        return new_text if _plain_can_hold(new_text) else double
    if style in ("literal", "folded"):
        return _encode_block(style, old_raw, new_text)
    raise EditError(f"unknown YAML style: {style!r}")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _encode_block(style: str, old_raw: str, new_text: str) -> str:
    """The content lines of a block scalar, without the final line break.

    The pad is the old first line's indent. A first line indented more than a
    later one needs an indentation indicator, so that block is refused. Trailing
    line breaks are dropped: the header's chomping and the file's tail lines
    give them back, so an unchanged keep (`|+`) value stays as it was.
    """
    old_lines = old_raw.replace("\r\n", "\n").split("\n")
    indent = _indent(old_lines[0])
    if not old_raw or indent == 0:
        raise EditError(
            "cannot edit a block scalar with no body to copy the indent from"
        )
    if any(line.strip(" \t") and _indent(line) < indent for line in old_lines):
        raise EditError("cannot edit a block scalar with an indentation indicator")
    body = new_text.rstrip("\n")
    lines = body.split("\n")
    if _has_special(body.replace("\n", ""), True) or not body.strip(" \n"):
        raise EditError("the block scalar cannot hold this value")
    if any(line and not line.strip(" \t") for line in lines):
        raise EditError("the block scalar cannot hold a whitespace-only line")
    if next(line for line in lines if line.strip(" ")).startswith(" "):
        raise EditError("the block scalar cannot hold this value")
    if style == "folded" and (len(lines) > 1 or body.startswith(" ")):
        raise EditError("the folded block scalar cannot hold line breaks")
    pad = " " * indent
    return "\n".join(pad + line if line else "" for line in lines)


def _po_unescape(inner: str) -> str:
    pieces = _decode_pieces(inner, _PO_ESCAPES, False) or []
    return "".join(text for _, text in pieces)


def _po_fresh(text: str) -> str:
    out: List[str] = []
    for char in text:
        if char in _PO_ESCAPE_OUT:
            out.append(_PO_ESCAPE_OUT[char])
        elif ord(char) < 0x20 or char == "\x7f":
            out.append("\\%03o" % ord(char))
        else:
            out.append(char)
    return "".join(out)


def _encode_po(old_raw: str, new_text: str) -> str:
    normal = old_raw.replace("\r\n", "\n")
    matches = list(_PO_STRING.finditer(normal))
    if not matches or not normal.startswith('"') or not normal.endswith('"'):
        raise EditError("the old raw text is not a PO string")
    bodies = [match.group(1) for match in matches]
    lead = len(bodies) > 1 and bodies[0] == ""
    parts = [_po_unescape(body) for body in (bodies[1:] if lead else bodies)]
    per_line = (
        len(bodies) > 1
        and all(part.count("\n") == 1 and part.endswith("\n") for part in parts[:-1])
        and parts[-1].count("\n") <= (1 if parts[-1].endswith("\n") else 0)
    )
    if not per_line:
        return '"%s"' % _po_fresh(new_text)
    between = normal[matches[0].end() : matches[1].start()]
    sep = between if between.strip() == "" else "\n"
    chunks = [chunk for chunk in re.split(r"(?<=\n)", new_text) if chunk] or [""]
    if len(chunks) == 1:
        return '"%s"' % _po_fresh(new_text)
    quoted = ['"%s"' % _po_fresh(chunk) for chunk in chunks]
    if lead:
        quoted.insert(0, '""')
    return sep.join(quoted)


def encode_value(fmt: str, style: str, old_raw: str, new_text: str) -> str:
    """The raw text for `new_text`, written in the style of `old_raw`.

    `fmt` is `json`, `yaml`, `po` or `xml`; `style` is the `Value.style` the
    parser reported. Raises `EditError` when the value cannot be written in
    that format or style.
    """
    if fmt == "json":
        return '"%s"' % _reuse(
            _quoted_body(old_raw, '"'), new_text, _json_fresh, _JSON_ESCAPES, False
        )
    if fmt == "yaml":
        return _encode_yaml(style, old_raw, new_text)
    if fmt == "po":
        return _encode_po(old_raw, new_text)
    if fmt == "xml":
        return "".join(
            part if index % 2 else _BARE_AMP.sub("&amp;", part)
            for index, part in enumerate(_XML_VERBATIM.split(new_text))
        )
    raise EditError(f"unknown format: {fmt!r}")


# --- applying edits ------------------------------------------------------------


def _line_ending(text: str) -> Optional[str]:
    """The file's line ending, `"\\n"` for none, and None when it is mixed."""
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    if crlf and lf:
        return None
    return "\r\n" if crlf else "\n"


def apply_edits(text: str, edits: List[Edit]) -> str:
    """Return `text` with every edit applied; every other character is kept.

    Each old raw text must still be at its span, or `StaleEdit` is raised.
    A `\\n` in a new raw text becomes the file's line ending.
    """
    ending = _line_ending(text)
    ordered: List[Edit] = []
    for edit in edits:
        start, end = edit.span
        if not 0 <= start <= end <= len(text) or text[start:end] != edit.old_raw:
            raise StaleEdit("the old text is no longer at its place in the file")
        new_raw = edit.new_raw.replace("\r\n", "\n")
        if "\n" in new_raw:
            if ending is None:
                raise EditError("the file has mixed line endings")
            new_raw = new_raw.replace("\n", ending)
        ordered.append(Edit(edit.span, edit.old_raw, new_raw))
    ordered.sort(key=lambda item: item.span)
    for before, after in zip(ordered, ordered[1:]):
        if before.span[1] > after.span[0]:
            raise EditError("two edits overlap")
    out = text
    for edit in reversed(ordered):
        out = out[: edit.span[0]] + edit.new_raw + out[edit.span[1] :]
    return out


def apply_file(
    path: Union[str, Path],
    edits: List[Edit],
    declared: Optional[str] = None,
    encoding: Optional[str] = None,
) -> None:
    """Apply `edits` to the file at `path`, keeping its encoding and BOM.

    The file is decoded as `read_text` does (`declared` is `po` or `xml`), or
    with `encoding` when given. Nothing is written unless every edit applies
    and the result can be encoded; the write replaces the file atomically. A
    symlink is followed and the file it points to is replaced; a file with more
    than one hard link is refused, as replacing it would detach the others.
    """
    target = Path(os.path.realpath(str(path)))
    if target.stat().st_nlink > 1:
        raise EditError("the file has other hard links; it is not edited")
    data = target.read_bytes()
    if encoding is None:
        text, used = read_text(target, declared)
    else:
        used = encoding
        try:
            text = data.decode(used)
        except (UnicodeDecodeError, LookupError):
            raise EditError(f"the file cannot be decoded as {used}") from None
    if text.encode(used) != data:
        raise EditError("the file does not round-trip in its encoding")
    result = apply_edits(text, edits)
    try:
        out = result.encode(used)
    except UnicodeEncodeError:
        raise EditError(
            "the new text cannot be written in the file's encoding"
        ) from None
    handle, temp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=".edit-", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(out)
        shutil.copymode(str(target), temp_name)
        os.replace(temp_name, str(target))
    except BaseException:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise
