"""Confirm that only the approved lines of a locale file changed.

No script writes a locale file: the host applies the approved edits and
`verify` compares the file before and after. `Change` is `(1-based line, old
text, new text)`. Lines end at `\\n` only (a `\\r` before it is part of the ending).
`main` reads the changes as JSON on stdin and never writes.
Standard library only; no network access.
"""

from __future__ import annotations

import argparse
import codecs
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from script_result import fail, ok, run  # noqa: E402

Change = Tuple[int, str, str]

MAX_PROBLEMS = 20
MAX_PROBLEM_CHARS = 100


def _lines(data: bytes, encoding: str) -> Tuple[bool, List[str]]:
    bom = data.startswith(codecs.BOM_UTF8)
    text = data[len(codecs.BOM_UTF8) if bom else 0 :].decode(encoding)
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return bom, lines


def _ending(line: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    return "\n" if line.endswith("\n") else ""


def verify(
    before: bytes,
    after: bytes,
    approved: Sequence[Change],
    encoding: str = "utf-8",
) -> List[str]:
    """The problems found; an empty list means only the approved lines changed."""
    try:
        bom_before, old = _lines(before, encoding)
        bom_after, new = _lines(after, encoding)
    except (UnicodeDecodeError, LookupError):
        return [f"the edited file is not valid {encoding}"]
    if bom_before != bom_after:
        return ["the byte-order mark was added or removed"]
    if len(old) != len(new):
        return [f"the file had {len(old)} lines and now has {len(new)}"]
    expected = list(old)
    problems: List[str] = []
    refused: Set[int] = set()
    for line, old_text, new_text in approved:
        if (
            not 1 <= line <= len(old)
            or not old_text
            or old_text not in expected[line - 1]
        ):
            problems.append(f"line {line} does not hold the approved old text")
            refused.add(line)
            continue
        expected[line - 1] = expected[line - 1].replace(old_text, new_text, 1)
    for number, (was, want, got) in enumerate(zip(old, expected, new), 1):
        if number in refused:
            continue
        if _ending(was) != _ending(got):
            problems.append(f"line {number}: the line ending changed")
        elif got != want:
            problems.append(f"line {number}: changed, but not as approved")
    return problems


def _line(value: object) -> int:
    if type(value) is not int:
        raise TypeError("a line number is an integer")
    return value


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Verify an edited locale file.")
    parser.add_argument("--before", required=True, help="the copy kept at check time")
    parser.add_argument("--after", required=True, help="the edited file")
    parser.add_argument("--approved", required=True, help="`-`: JSON changes on stdin")
    args = parser.parse_args(argv)
    if args.approved != "-":
        fail("usage")
    try:
        changes = [
            (_line(a), str(b), str(c))
            for a, b, c in json.loads(sys.stdin.buffer.read().decode("utf-8"))
        ]
        before = Path(args.before).read_bytes()
        after = Path(args.after).read_bytes()
    except (OSError, ValueError, TypeError, OverflowError):
        fail("the files or the approved changes cannot be read")
    problems = verify(before, after, changes)
    if not problems:
        ok({"ok": True})
    shown = [p[:MAX_PROBLEM_CHARS] for p in problems[:MAX_PROBLEMS]]
    fail("the edit does not match the approved changes", ok=False, problems=shown)


if __name__ == "__main__":
    run(main)
