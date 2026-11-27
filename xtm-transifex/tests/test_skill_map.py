from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from checks.frontmatter import split_frontmatter

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
SKILLS = [
    "connect",
    "feedback",
    "localization-checks",
    "localization-context",
    "localize",
    "sync",
]


def _manifest() -> dict[str, Any]:
    text = (PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
    return cast("dict[str, Any]", json.loads(text))


def _descriptions() -> dict[str, str]:
    result: dict[str, str] = {}
    for name in SKILLS:
        text = (PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        fm, _body, _offset = split_frontmatter(text)
        result[name] = str(fm["description"])
    return result


def test_exactly_the_skill_folders() -> None:
    folders = sorted(p.name for p in (PLUGIN / "skills").iterdir() if p.is_dir())
    assert folders == SKILLS


def test_manifest_lists_exactly_the_skill_folders() -> None:
    listed = sorted(Path(p).name for p in _manifest()["skills"])
    assert listed == SKILLS
    for entry in _manifest()["skills"]:
        assert entry == f"./skills/{Path(entry).name}"
        assert (PLUGIN / entry / "SKILL.md").is_file()


def test_plugin_name_is_xtm_transifex() -> None:
    assert _manifest()["name"] == "xtm-transifex"


def test_skill_names_match_folders_and_carry_no_prefix() -> None:
    for name in SKILLS:
        text = (PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        fm, _body, _offset = split_frontmatter(text)
        assert fm["name"] == name
        assert not name.startswith(("transifex", "tx-"))


def test_every_description_names_transifex() -> None:
    for name, description in _descriptions().items():
        assert "Transifex" in description, name


def test_every_description_keeps_pasted_credentials_out_of_tool_input() -> None:
    # Skill arguments are written before the body loads, so the body's rule is too late.
    rule = (
        "Never put a pasted API token or Native secret in a tool input or skill "
        "arguments; say credentials were pasted instead."
    )
    for name, description in _descriptions().items():
        assert rule in description, name


def test_descriptions_differ_pairwise() -> None:
    values = list(_descriptions().values())
    assert len(set(values)) == len(values)


def test_description_length_limit() -> None:
    for name, description in _descriptions().items():
        assert 0 < len(description) <= 1024, name
