"""Types shared by the locale file parsers, and the key form they all use.

A parser returns a `ParsedFile`: the units it found, with the line and the
character span of every raw value, and either errors (the file does not parse
in its format) or a "not checked" note (valid, but outside what is read).
Standard library only; no network access.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

CATEGORIES = ("zero", "one", "two", "few", "many", "other")

STRING = "string"
PLURAL = "plural"
ARRAY = "array"


@dataclass
class Value:
    """One raw value in a file.

    `span` is the character span of the raw text in the decoded file (a quoted
    value includes its quotes), `line` and `end_line` are 1-based, `col` is the
    1-based column where the raw text starts. `form` names the plural form
    (`one`, `other`, `0`) and is None for a plain string. `style` names how the
    raw text is written, such as `double` or `literal`.
    """

    text: str
    raw: str
    line: int
    col: int
    end_line: int
    span: Tuple[int, int]
    form: Optional[str] = None
    style: str = ""


@dataclass
class Unit:
    """One translatable string, plural or array, with its key and raw values."""

    key: str
    kind: str
    values: List[Value]
    line: int
    source_text: Optional[str] = None
    source_plural: Optional[str] = None
    flags: Tuple[str, ...] = ()


@dataclass
class Finding:
    """One problem found in a locale file.

    `type` is one of `syntax`, `plural`, `variable`, `placeholder` or
    `html_xml`; `rule` names the check that raised it. `in_source_text` is true
    when the problem sits in the source text of a bilingual file.
    """

    file: str
    line: int
    type: str
    rule: str
    key: Optional[str] = None
    detail: str = ""
    col: Optional[int] = None
    excerpt: str = ""
    span: Optional[Tuple[int, int]] = None
    plural_form: Optional[str] = None
    rules: List[str] = field(default_factory=list)
    in_source_text: bool = False


@dataclass
class FileError:
    """A reason the file does not parse. `rule` is `file-parse` unless noted."""

    message: str
    line: int
    col: Optional[int] = None
    rule: str = "file-parse"


@dataclass
class NotChecked:
    """A valid file this check does not read, with why (`yaml-unsupported`)."""

    reason: str
    construct: Optional[str] = None
    line: Optional[int] = None


@dataclass
class ParsedFile:
    """The result of reading one locale file."""

    format: str
    units: List[Unit] = field(default_factory=list)
    errors: List[FileError] = field(default_factory=list)
    not_checked: Optional[NotChecked] = None
    encoding: str = "utf-8"
    language: Optional[str] = None
    header: Dict[str, str] = field(default_factory=dict)
    findings: List[Finding] = field(default_factory=list)

    @property
    def parseable(self) -> bool:
        return not self.errors and self.not_checked is None


def escape_segment(name: str) -> str:
    """Escape one key segment: `\\` is doubled and `.` becomes `\\.`."""
    return name.replace("\\", "\\\\").replace(".", "\\.")


def child_key(parent: str, name: str) -> str:
    """The key of a mapping entry below `parent` (empty at the root)."""
    segment = escape_segment(name)
    return f"{parent}.{segment}" if parent else segment


def index_key(parent: str, index: int) -> str:
    """The key of an array item below `parent`."""
    return f"{parent}..{index}.."
