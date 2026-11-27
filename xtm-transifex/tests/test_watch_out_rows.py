"""The localize skill's Watch out rows copy lists that other skills own."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Set

import locale_check

SKILLS = Path(__file__).resolve().parent.parent / "plugin" / "skills"
PLAN = (SKILLS / "localize/references/plan.md").read_text("utf-8").splitlines()


def _text(path: str) -> List[str]:
    return (SKILLS / path).read_text("utf-8").splitlines()


def _row(start: str) -> str:
    return next(line for line in PLAN if line.startswith(start))


def _none_transifex(path: str, note_column: int) -> Set[str]:
    rows = [line.split("|")[1:-1] for line in _text(path) if line.startswith("| `")]
    return {
        name
        for cells in rows
        if cells[note_column].strip() == "none: Transifex"
        for name in re.findall(r"`([A-Z_]+)`", cells[0])
    }


def test_the_uncovered_languages_are_the_ones_strings_md_names() -> None:
    line = next(
        line
        for line in _text("localization-checks/references/strings.md")
        if line.startswith("- **Not covered:**")
    )
    row = _row("- An app's stack is ")
    listed = row.split("stack is ", 1)[1].split(", whatever")[0]
    names = set(re.findall(r"`\.\w+` ([A-Z][\w-]*)", line))
    assert names and names == set(re.findall(r"\b[A-Z][\w-]*", listed))


def test_the_formats_without_a_note_field_are_the_ones_the_tables_name() -> None:
    names = _none_transifex("localization-checks/references/other-formats.md", 5)
    names |= _none_transifex("localization-context/references/notes.md", 1)
    row = _row("- A group's format is `KEYVALUEJSON`")
    assert {"KEYVALUEJSON", "PROPERTIES"} <= names
    assert set(re.findall(r"`([A-Z_]+)`", row.split(":")[0])) == names


def test_the_chrome_row_and_the_notes_cap_match_their_owners() -> None:
    chrome = next(
        line
        for line in _text("localization-checks/references/other-formats.md")
        if line.startswith("| `CHROME`")
    )
    assert "never written here" in chrome
    assert "`description`" in _row("- A group's format is `CHROME`")
    assert "200 per run" in _row("- The `strings` of the groups")
    assert locale_check.MAX_NOTES_KEYS == 200


def _entries(lines: List[str], heading: str) -> List[str]:
    start = next(i for i, line in enumerate(lines) if line.startswith(heading)) + 1
    found = []
    for line in lines[start:]:
        if not line.startswith("  - `"):
            break
        found.append(line)
    return found


def test_the_keys_not_found_are_the_same_list_in_plan_md_and_notes_md() -> None:
    owned = _entries(
        _text("localization-context/references/notes.md"), "- **Not found**"
    )
    assert owned
    assert owned == _entries(PLAN, "- An app's library has an entry below")
