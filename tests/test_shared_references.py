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
