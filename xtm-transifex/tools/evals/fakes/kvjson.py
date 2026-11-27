"""Read and write `KEYVALUEJSON` locale files for the eval fakes.

A file is one flat JSON object of strings. `parse(data)` returns
`[(key, value, line)]` in file order; `render(pairs)` writes the style the base
fixtures use, so a pull of unchanged data leaves them byte-identical. Nested
objects and values that aren't strings raise `UnsupportedFormat`; bytes that
aren't valid JSON or UTF-8, and a key used twice, raise `ParseError`. Dev tooling; never shipped.
"""

from __future__ import annotations

import json
from json.decoder import scanstring  # type: ignore[attr-defined]
from typing import Any, List, Optional, Sequence, Tuple

__all__ = ["ParseError", "UnsupportedFormat", "parse", "render"]

WHITESPACE = " \t\n\r"
_DECODER = json.JSONDecoder()


class ParseError(Exception):
    """The bytes are not valid JSON or UTF-8."""

    def __init__(self, line: Optional[int], detail: str) -> None:
        super().__init__(f"line {line}: {detail}" if line else detail)
        self.line = line
        self.detail = detail


class UnsupportedFormat(Exception):
    """Valid JSON that is not a flat object of strings."""


def _skip(text: str, pos: int) -> int:
    while pos < len(text) and text[pos] in WHITESPACE:
        pos += 1
    return pos


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def parse(data: bytes) -> List[Tuple[str, str, int]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as err:
        raise ParseError(None, f"not UTF-8: {err.reason}") from err
    try:
        whole = json.loads(text)
    except json.JSONDecodeError as err:
        raise ParseError(err.lineno, err.msg) from err
    if not isinstance(whole, dict):
        raise UnsupportedFormat("the file is not a JSON object")
    found: List[Tuple[str, Any, int]] = []
    pos = _skip(text, text.index("{") + 1)
    while text[pos] != "}":
        line = _line(text, pos)
        key, pos = scanstring(text, pos + 1)
        pos = _skip(text, _skip(text, pos) + 1)  # past ':'
        value, pos = _DECODER.raw_decode(text, pos)
        found.append((key, value, line))
        pos = _skip(text, pos)
        if text[pos] == ",":
            pos = _skip(text, pos + 1)
    seen = set()
    for key, _, line in found:
        if key in seen:
            raise ParseError(line, f"key {key!r} is used twice")
        seen.add(key)
    for key, value, _ in found:
        if not isinstance(value, str):
            raise UnsupportedFormat(f"key {key!r} is not a string value")
    return [(key, value, line) for key, value, line in found]


def render(pairs: Sequence[Tuple[str, str]]) -> bytes:
    return (json.dumps(dict(pairs), ensure_ascii=False, indent=2) + "\n").encode()
