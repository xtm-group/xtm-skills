"""Tests for the references two skills ship under one name, such as `cli.md`."""

from __future__ import annotations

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
