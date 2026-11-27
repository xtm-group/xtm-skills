"""Tests for the skill check.

Every bad tree is built in `tmp_path` at test time; nothing is committed under
`tests/fixtures/skills/`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from checks.script_contract import check_script_output
from checks.skills import check_skills

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugin"
SKILLS_SCRIPT = REPO / "tools" / "checks" / "skills.py"

Finding = Dict[str, Any]


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _skill_text(
    name: str = "sync",
    description: str = "Does a thing.",
    body: Optional[str] = None,
) -> str:
    if body is None:
        body = "# Title\n\n## Rules\n\n1. Be careful.\n"
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}"


def _plugin(base: Path, text: Optional[str] = None) -> Path:
    root = base / "plugin"
    _write(root / "skills" / "sync" / "SKILL.md", text or _skill_text())
    return root


def _findings(root: Path) -> List[Finding]:
    result = check_skills(root)
    assert list(result) == ["skills", "findings"]
    return list(result["findings"])


def _only(findings: List[Finding], rule: str) -> Finding:
    hits = [f for f in findings if f["rule"] == rule]
    assert len(hits) == 1, findings
    assert len(findings) == 1, findings
    return hits[0]


def test_real_plugin_is_clean() -> None:
    result = check_skills(PLUGIN)
    assert result["findings"] == []
    assert result["skills"] == 6


def test_clean_tree(tmp_path: Path) -> None:
    result = check_skills(_plugin(tmp_path))
    assert result == {"skills": 1, "findings": []}


def _body_of(lines: int) -> str:
    head = "## Rules\n"
    return head + "x\n" * (lines - 1)


def test_body_500_lines_passes_501_fails(tmp_path: Path) -> None:
    root = _plugin(tmp_path, _skill_text(body=_body_of(500)))
    assert _findings(root) == []
    _write(root / "skills" / "sync" / "SKILL.md", _skill_text(body=_body_of(501)))
    found = _only(_findings(root), "body-too-long")
    assert found["skill"] == "sync"
    assert found["path"] == "plugin/skills/sync/SKILL.md"


def test_rules_heading_missing(tmp_path: Path) -> None:
    root = _plugin(tmp_path, _skill_text(body="# Title\n\n## Steps\n"))
    found = _only(_findings(root), "rules-section-missing")
    assert found["skill"] == "sync"
    assert found["path"] == "plugin/skills/sync/SKILL.md"


def test_rules_heading_only_in_code_fence(tmp_path: Path) -> None:
    body = "# Title\n\n```\n## Rules\n```\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    _only(_findings(root), "rules-section-missing")


def test_link_to_missing_file(tmp_path: Path) -> None:
    body = "## Rules\n\nSee [x](references/missing.md).\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    found = _only(_findings(root), "link-unresolved")
    assert found["skill"] == "sync"
    assert found["path"] == "plugin/skills/sync/SKILL.md"
    assert found["line"] > 0


def test_link_to_existing_file_and_anchor_pass(tmp_path: Path) -> None:
    body = "## Rules\n\n[a](references/a.md) [b](references/a.md#top) [c](#rules)\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    _write(root / "skills" / "sync" / "references" / "a.md", "# A\n")
    assert _findings(root) == []


def test_link_escaping_the_plugin_fails(tmp_path: Path) -> None:
    body = "## Rules\n\n[x](../../../outside.md)\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    _write(tmp_path / "outside.md", "x\n")
    _only(_findings(root), "link-unresolved")


def test_absolute_url_fails(tmp_path: Path) -> None:
    body = "## Rules\n\n[x](https://example.com/a)\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    _only(_findings(root), "link-unresolved")


def test_link_in_code_fence_is_ignored(tmp_path: Path) -> None:
    body = "## Rules\n\n```\n[x](nowhere.md)\n```\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    assert _findings(root) == []


def test_reference_links_reference(tmp_path: Path) -> None:
    root = _plugin(tmp_path)
    refs = root / "skills" / "sync" / "references"
    _write(refs / "a.md", "See [b](b.md).\n")
    _write(refs / "b.md", "# B\n")
    found = _only(_findings(root), "reference-links-reference")
    assert found["skill"] == "sync"
    assert found["path"] == "plugin/skills/sync/references/a.md"
    assert found["line"] == 1


def test_reference_link_to_other_file_passes(tmp_path: Path) -> None:
    root = _plugin(tmp_path)
    _write(root / "scripts" / "util.py", "x = 1\n")
    _write(
        root / "skills" / "sync" / "references" / "a.md",
        "See [s](../../../scripts/util.py).\n",
    )
    assert _findings(root) == []


def test_reference_style_link_to_a_file_outside_the_plugin_is_found(
    tmp_path: Path,
) -> None:
    body = "## Rules\n\nSee [t][ref].\n\n[ref]: ../../../x.md\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    (root.parent / "x.md").write_text("x\n")
    found = _only(_findings(root), "link-unresolved")
    assert found["line"] == 9  # 4 frontmatter lines, definition on body line 5


def test_reference_style_definition_in_a_fence_is_ignored(tmp_path: Path) -> None:
    body = "## Rules\n\n```\n[ref]: nowhere.md\n```\n"
    root = _plugin(tmp_path, _skill_text(body=body))
    assert _findings(root) == []


def test_reference_file_with_bad_frontmatter_is_still_scanned(tmp_path: Path) -> None:
    root = _plugin(tmp_path)
    refs = root / "skills" / "sync" / "references"
    _write(refs / "a.md", "---\nname: [unclosed\n---\nSee [b](b.md).\n")
    _write(refs / "b.md", "# B\n")
    _write(refs / "c.md", "---\nnever closed\nSee [b](b.md).\n")
    hits = [f for f in _findings(root) if f["rule"] == "reference-links-reference"]
    assert sorted(f["path"] for f in hits) == [
        "plugin/skills/sync/references/a.md",
        "plugin/skills/sync/references/c.md",
    ]


def test_description_empty(tmp_path: Path) -> None:
    root = _plugin(tmp_path, _skill_text(description="'   '"))
    found = _only(_findings(root), "description-empty")
    assert found["skill"] == "sync"
    assert found["path"] == "plugin/skills/sync/SKILL.md"


def test_description_missing(tmp_path: Path) -> None:
    text = "---\nname: sync\n---\n## Rules\n"
    root = _plugin(tmp_path, text)
    _only(_findings(root), "description-empty")


def test_description_length_in_code_points(tmp_path: Path) -> None:
    root = _plugin(tmp_path, _skill_text(description="'" + "é" * 1024 + "'"))
    assert _findings(root) == []
    _write(
        root / "skills" / "sync" / "SKILL.md",
        _skill_text(description="'" + "é" * 1025 + "'"),
    )
    found = _only(_findings(root), "description-too-long")
    assert found["skill"] == "sync"


def test_description_is_trimmed_before_counting(tmp_path: Path) -> None:
    padded = "'  " + "a" * 1024 + "  '"
    root = _plugin(tmp_path, _skill_text(description=padded))
    assert _findings(root) == []


def test_astral_characters_count_as_one(tmp_path: Path) -> None:
    root = _plugin(tmp_path, _skill_text(description="'" + "\U0001f600" * 1024 + "'"))
    assert _findings(root) == []


def test_name_mismatch(tmp_path: Path) -> None:
    root = _plugin(tmp_path, _skill_text(name="other"))
    found = _only(_findings(root), "name-mismatch")
    assert found["skill"] == "sync"
    assert found["path"] == "plugin/skills/sync/SKILL.md"


def test_invalid_frontmatter_is_reported(tmp_path: Path) -> None:
    root = _plugin(tmp_path, "---\nname: sync\n")
    _only(_findings(root), "frontmatter-invalid")


def test_skill_without_frontmatter_is_one_finding(tmp_path: Path) -> None:
    root = _plugin(tmp_path, "# Title\n\n## Rules\n\nx\n")
    found = _only(_findings(root), "frontmatter-invalid")
    assert "---" in found["message"]


def test_skill_with_a_byte_order_mark_is_accepted(tmp_path: Path) -> None:
    root = _plugin(tmp_path)
    path = root / "skills" / "sync" / "SKILL.md"
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert _findings(root) == []


def test_cli_prints_compact_json_and_exit_code(tmp_path: Path) -> None:
    ok = subprocess.run(
        [sys.executable, str(SKILLS_SCRIPT), str(PLUGIN)],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert ok.returncode == 0
    assert json.loads(ok.stdout) == {"skills": 6, "findings": []}
    assert ok.stdout.count("\n") == 1 and ": " not in ok.stdout

    root = _plugin(tmp_path, _skill_text(name="other"))
    bad = subprocess.run(
        [sys.executable, str(SKILLS_SCRIPT), str(root)],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert bad.returncode == 1
    value = json.loads(bad.stdout)
    assert value["error"] == "findings"
    assert value["findings"][0]["rule"] == "name-mismatch"
    assert check_script_output(bad.stdout.encode(), 1) == {"ok": True}
