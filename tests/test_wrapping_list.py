"""The wrapping list is one list: every library the localize skill marks as
wrapping has its reference, its link and its name in each sentence that lists them."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict

import locale_check

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"
CHECKS = PLUGIN / "skills" / "localization-checks"


def _wrapping() -> Dict[str, str]:
    """Each library whose `Wraps` is yes in detection.md, with the title of its
    reference (the name the skill text uses)."""
    text = (PLUGIN / "skills/localize/references/detection.md").read_text("utf-8")
    table = text.split("## i18n libraries", 1)[1].split("\n## ", 1)[0]
    libraries = re.findall(r"^\|[^|]*\| `([\w-]+)` \| yes \|$", table, re.M)
    found = {}
    for library in libraries:
        reference = CHECKS / "references" / f"{library}.md"
        assert reference.is_file(), f"{library} wraps but has no reference"
        found[library] = reference.read_text("utf-8").splitlines()[0].lstrip("# ")
    return found


def _line(text: str, start: str) -> str:
    """The first line of `text` that holds `start`, from `start` on."""
    line = next((line for line in text.splitlines() if start in line), None)
    assert line, f"no line holds {start!r}"
    return line[line.index(start) :]


def test_each_wrapping_library_is_in_every_list() -> None:
    wrapping = _wrapping()
    assert "ngx-translate" in wrapping and len(wrapping) == 6, wrapping
    skill = (CHECKS / "SKILL.md").read_text("utf-8")
    strings = (CHECKS / "references/strings.md").read_text("utf-8")
    readme = (PLUGIN.parent / "README.md").read_text("utf-8")
    lists = {
        "README.md": _line(readme, "can wrap hard-coded strings for"),
        "SKILL.md S1 links": _line(skill, "for the app's framework only"),
        "SKILL.md framework question": _line(skill, "`framework-question`: ask"),
        "strings.md wrapping list": _line(strings, "The wrapping list is"),
        "strings.md needs-framework": _line(strings, "- `needs-framework`:"),
        "strings.md not-in-wrapping-list": _line(strings, "- `not-in-wrapping-list`:"),
    }
    for library, name in wrapping.items():
        reference = (CHECKS / "references" / f"{library}.md").read_text("utf-8")
        assert f"Step 3's `--framework` value: `{library}`" in reference
        assert library in locale_check.FRAMEWORKS, library
        assert f"(references/{library}.md)" in lists["SKILL.md S1 links"], library
        for where, listed in lists.items():
            assert name in listed, f"{name} is missing from {where}"
    question = re.search(r"For one of the (\w+),", lists["SKILL.md framework question"])
    assert question and question.group(1) == "six", "the count no longer matches"


def test_ngx_translate_icu_messages_are_checked_as_icu() -> None:
    """The check reads ngx-translate messages as `generic`, which rejects a plural:
    the reference has to tell the agent to pass `icu` when the app uses ICU."""
    reference = (CHECKS / "references/ngx-translate.md").read_text("utf-8")
    assert "TranslateMessageFormatCompiler" in reference
    assert "`syntax` `icu`" in reference
