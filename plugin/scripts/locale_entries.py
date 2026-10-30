"""What every locale parser returns (`Entry` or `ParseError`), the `Finding` a check
reports, and the helpers that share their key form.
Standard library only; no network access.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

CATEGORIES = ("zero", "one", "two", "few", "many", "other")
UNTRANSLATED_FLAGS = ("fuzzy", "new", "needs-translation", "initial")

STRING = "string"
PLURAL = "plural"


@dataclass
class Finding:
    """One problem a check found; `in_source_text` marks one in a bilingual file's source text."""

    file: str
    line: int
    type: str
    rule: str
    key: Optional[str] = None
    detail: str = ""
    col: Optional[int] = None
    excerpt: str = ""
    plural_form: Optional[str] = None
    rules: List[str] = field(default_factory=list)
    in_source_text: bool = False


@dataclass
class Entry:
    """One string as Transifex stores it: `text` for a plain string, `plurals` (category
    to text) for a plural. `source` and `source_plural` are the source texts of a
    bilingual entry (PO, XLIFF). `note` is the developer note written for the
    string, None when it has none.
    """

    key: str
    text: str = ""
    plurals: Dict[str, str] = field(default_factory=dict)
    line: int = 1
    context: Optional[str] = None
    flags: Tuple[str, ...] = ()
    source: Optional[str] = None
    source_plural: Optional[str] = None
    note: Optional[str] = None

    @property
    def untranslated(self) -> bool:
        if any(flag.lower() in UNTRANSLATED_FLAGS for flag in self.flags):
            return True
        return not self.text and not any(self.plurals.values())


class ParseError(Exception):
    """The file does not parse in its format; `rule` is `file-parse` unless noted."""

    def __init__(
        self,
        message: str,
        line: int,
        col: Optional[int] = None,
        rule: str = "file-parse",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col
        self.rule = rule

    def finding(self, file: str) -> Finding:
        return Finding(
            file=file,
            line=self.line,
            type="syntax",
            rule=self.rule,
            detail=self.message,
            col=self.col,
        )


class LineIndex:
    """The 1-based line and column of a character offset; only `\\n` ends a line."""

    def __init__(self, text: str) -> None:
        self.starts = [0]
        index = text.find("\n")
        while index != -1:
            self.starts.append(index + 1)
            index = text.find("\n", index + 1)

    def line(self, offset: int) -> int:
        return bisect.bisect_right(self.starts, max(offset, 0))

    def line_col(self, offset: int) -> Tuple[int, int]:
        offset = max(offset, 0)
        line = self.line(offset)
        return line, offset - self.starts[line - 1] + 1


_NAMES = "|".join(CATEGORIES)
_ORDINAL_KEY = re.compile(r"^(.+)_ordinal_(%s)$" % _NAMES)
_CARDINAL_KEY = re.compile(r"^(.+)_(%s)$" % _NAMES)

Group = Tuple[str, bool]  # (base, ordinal)


def suffix_groups(
    entries: Sequence[Entry], need_other: bool = True
) -> Dict[Group, List[Tuple[str, Entry]]]:
    """i18next plural keys (`base_<cat>`, `base_ordinal_<cat>`) by group, in file order;
    `need_other` keeps only the groups that hold an `other` key.
    """
    groups: Dict[Group, List[Tuple[str, Entry]]] = {}
    for entry in entries:
        if entry.plurals:
            continue
        match = _ORDINAL_KEY.match(entry.key)
        ordinal = match is not None
        match = match or _CARDINAL_KEY.match(entry.key)
        if match:
            groups.setdefault((match.group(1), ordinal), []).append(
                (match.group(2), entry)
            )
    if need_other:
        groups = {
            group: members
            for group, members in groups.items()
            if any(category == "other" for category, _ in members)
        }
    return groups


def escape_segment(name: str) -> str:
    """Double a `\\` and escape a `.` as `\\.` in one key segment."""
    return name.replace("\\", "\\\\").replace(".", "\\.")


def child_key(parent: str, name: str) -> str:
    segment = escape_segment(name)
    return f"{parent}.{segment}" if parent else segment


def index_key(parent: str, index: int) -> str:
    return f"{parent}..{index}.."
