"""Tests for the references two skills ship under one name, such as `cli.md`."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"


def test_a_reference_two_skills_share_is_one_text() -> None:
    copies: Dict[str, List[bytes]] = defaultdict(list)
    for path in PLUGIN.glob("skills/*/references/*.md"):
        copies[path.name].append(path.read_bytes())
    shared = {name: texts for name, texts in copies.items() if len(texts) > 1}
    assert shared, "no reference is shared"
    for name, texts in shared.items():
        assert len(set(texts)) == 1, f"the copies of {name} differ"


def test_a_reference_names_only_references_that_exist() -> None:
    missing = [
        f"{path.relative_to(PLUGIN)}: {name}"
        for path in PLUGIN.glob("skills/*/references/*.md")
        for name in sorted(set(re.findall(r"[\w-]+\.md\b", path.read_text("utf-8"))))
        if not any((d / name).is_file() for d in (path.parent, path.parent.parent))
    ]
    assert missing == []


def test_a_skill_names_only_scripts_that_exist() -> None:
    missing = {
        name
        for skill in PLUGIN.glob("skills/*")
        for path in [skill / "SKILL.md", *skill.glob("references/*.md")]
        for name in re.findall(
            r"(?:\.\./\.\./)?scripts/\w+\.py", path.read_text("utf-8")
        )
        if not (skill / name).is_file()
    }
    assert missing == set()


def _paragraphs(start: str, stop: str) -> Dict[str, str]:
    """Each SKILL.md's paragraph from `start` up to `stop`, its number dropped."""
    found: Dict[str, str] = {}
    for path in PLUGIN.glob("skills/*/SKILL.md"):
        for line in path.read_text("utf-8").splitlines():
            text = re.sub(r"^\d+\. ", "", line)
            if text.startswith(start):
                found[path.parent.name] = text.split(stop)[0]
    return found


def test_a_rule_several_skills_repeat_is_one_text() -> None:
    reading = _paragraphs("**Reading and searching files.**", "\0")
    hand_off = _paragraphs("**Workflow hand-off.**", " Asked for alone")
    assert len(reading) == 5 and len(set(reading.values())) == 1, reading
    assert len(hand_off) == 4 and len(set(hand_off.values())) == 1, hand_off
    asking = _paragraphs("**Asking questions.**", " Start questions")
    again = _paragraphs("**Every new request starts the skill again.**", "\0")
    several = _paragraphs("**Several skills in one request.**", " On a repo with")
    assert len(asking) == 6 and len(set(asking.values())) == 1, asking
    assert len(again) == 5 and len(set(again.values())) == 1, again
    assert len(several) == 3 and len(set(several.values())) == 1, several
