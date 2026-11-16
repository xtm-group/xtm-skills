"""Tests for the affected-specs mapper."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Set

import pytest
from affected_specs import affected_specs, glob_match, specs_for

from evals import cases

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "affected_specs.py"

SPEC_MAP: Dict[str, List[str]] = {
    "001": ["plugin/.claude-plugin/**", "plugin/skills/*/SKILL.md"],
    "011": ["plugin/skills/sync/scripts/**"],
}


def test_mapped_file() -> None:
    result = affected_specs(["plugin/.claude-plugin/plugin.json"], SPEC_MAP)
    assert result == {"specs": ["001"], "files": 1, "unmapped": 0}


def test_unmapped_file_is_counted() -> None:
    result = affected_specs(["plugin/.claude-plugin/plugin.json", "x.txt"], SPEC_MAP)
    assert result == {"specs": ["001"], "files": 2, "unmapped": 1}


def test_docs_only_change_has_no_specs() -> None:
    result = affected_specs(["README.md", "docs/a.md"], SPEC_MAP)
    assert result == {"specs": [], "files": 2, "unmapped": 2}


def test_multi_spec_sorted_and_unique() -> None:
    files = [
        "plugin/skills/sync/scripts/a/b.py",
        "plugin/skills/sync/SKILL.md",
        "plugin/skills/other/SKILL.md",
    ]
    result = affected_specs(files, SPEC_MAP)
    assert result == {"specs": ["001", "011"], "files": 3, "unmapped": 0}


def test_file_in_two_specs_counts_for_both() -> None:
    spec_map = {"002": ["a/*.py"], "001": ["a/x.py"]}
    assert affected_specs(["a/x.py"], spec_map)["specs"] == ["001", "002"]


def test_empty_files() -> None:
    assert affected_specs([], SPEC_MAP) == {"specs": [], "files": 0, "unmapped": 0}


def test_star_does_not_cross_slash() -> None:
    assert glob_match("plugin/skills/*/SKILL.md", "plugin/skills/sync/SKILL.md")
    assert not glob_match("plugin/skills/*/SKILL.md", "plugin/skills/a/b/SKILL.md")
    assert not glob_match("a/*", "a/b/c")
    assert glob_match("a/*.py", "a/x.py")
    assert not glob_match("a/*.py", "a/xpy")


def test_double_star_crosses_slash() -> None:
    assert glob_match("evals/cases/001/**", "evals/cases/001/EV.yaml")
    assert glob_match("evals/cases/001/**", "evals/cases/001/a/b/EV.yaml")
    assert not glob_match("evals/cases/001/**", "evals/cases/002/EV.yaml")
    assert glob_match("a/**/c.py", "a/b/d/c.py")
    assert glob_match("a/**/c.py", "a/c.py")


def test_exact_and_special_characters() -> None:
    assert glob_match("plugin/scripts/textfile.py", "plugin/scripts/textfile.py")
    assert not glob_match("plugin/scripts/textfile.py", "plugin/scripts/textfileXpy")
    assert glob_match("a/b+c(1).md", "a/b+c(1).md")


def test_windows_separators_normalized() -> None:
    result = affected_specs(["plugin\\skills\\sync\\SKILL.md"], SPEC_MAP)
    assert result["specs"] == ["001"]
    assert glob_match("plugin\\skills\\*\\SKILL.md", "plugin/skills/sync/SKILL.md")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


def test_cli_with_base_prints_one_json_value(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "spec-paths.json").write_text(json.dumps(SPEC_MAP))
    (tmp_path / "README.md").write_text("x")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "topic")
    skill = tmp_path / "plugin" / "skills" / "sync"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("x")
    (tmp_path / "NOTES.md").write_text("x")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "change")

    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--base", "main"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.count("\n") == 1
    assert json.loads(proc.stdout) == {"specs": ["001"], "files": 2, "unmapped": 1}


def test_specs_for_reads_the_diff_of_the_given_root(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "spec-paths.json").write_text(json.dumps(SPEC_MAP))
    (tmp_path / "README.md").write_text("x")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "topic")
    skill = tmp_path / "plugin" / "skills" / "sync"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("x")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "change")

    assert specs_for("main", tmp_path) == ["001"]
    with pytest.raises(subprocess.CalledProcessError):
        specs_for("no-such-ref", tmp_path)


def test_cli_reads_non_ascii_names_and_renames(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "spec-paths.json").write_text(
        json.dumps({"001": ["docs/ünï/**"], "002": ["new/**"]})
    )
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "a.txt").write_text("rename me, same content\n" * 5)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    _git(tmp_path, "checkout", "-q", "-b", "topic")
    (tmp_path / "docs" / "ünï").mkdir(parents=True)
    (tmp_path / "docs" / "ünï" / "日本.md").write_text("x")
    (tmp_path / "new").mkdir()
    _git(tmp_path, "mv", "old/a.txt", "new/a.txt")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "change")

    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--base", "main"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    # the rename counts as a delete plus an add: both paths, none unmapped
    # except the deleted `old/a.txt`
    assert json.loads(proc.stdout) == {
        "specs": ["001", "002"],
        "files": 3,
        "unmapped": 1,
    }


def test_cli_without_base_fails(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=tmp_path, capture_output=True, text=True
    )
    assert proc.returncode != 0


def test_real_map_maps_spec_001_files() -> None:
    spec_map = json.loads((ROOT / "evals" / "spec-paths.json").read_text())
    result = affected_specs(["evals/cases/001/EV-001-01.yaml"], spec_map)
    assert result["specs"] == ["001"]


def test_real_map_runs_the_evals_when_what_they_exercise_changes() -> None:
    spec_map = json.loads((ROOT / "evals" / "spec-paths.json").read_text())
    for changed in (
        ".github/workflows/ci.yml",
        "tools/checks/layout.py",
    ):
        assert affected_specs([changed], spec_map)["specs"] == ["001"], changed
    for changed in (
        "plugin/skills/sync/references/notes.md",
        "plugin/skills/sync/scripts/push.py",
    ):
        assert affected_specs([changed], spec_map)["specs"] == [
            "001",
            "011",
            "012",
            "015",
            "018",
        ], changed
    for changed in (
        "plugin/scripts/textfile.py",
        "plugin/.claude-plugin/plugin.json",
        "plugin/.mcp.json",
    ):
        specs = affected_specs([changed], spec_map)["specs"]
        assert isinstance(specs, list) and "003" in specs, changed
    assert affected_specs(["README.md"], spec_map)["specs"] == []


@pytest.mark.parametrize(
    "changed",
    [
        "plugin/scripts/json_parser.py",
        "plugin/scripts/tx_config.py",
        "plugin/skills/connect/SKILL.md",
        "plugin/skills/sync/references/push-translations.md",
        "plugin/skills/sync/references/pull-source.md",
        "tools/evals/stubstate.py",
        "tools/evals/session.py",
        "tools/evals/graders/stub_state.py",
        "evals/harness.json",
    ],
)
def test_real_map_runs_the_sync_evals_on_what_both_sync_specs_share(
    changed: str,
) -> None:
    spec_map = json.loads((ROOT / "evals" / "spec-paths.json").read_text())
    specs = affected_specs([changed], spec_map)["specs"]
    assert isinstance(specs, list) and {"011", "012"} <= set(specs), changed


@pytest.mark.parametrize(
    "changed",
    ["tools/evals/events.py", "tools/run_evals.py", "evals/harness.json"],
)
def test_a_harness_change_runs_every_spec(changed: str) -> None:
    result = affected_specs([changed], SPEC_MAP)
    assert result["specs"] == sorted(SPEC_MAP) and result["unmapped"] == 0


@pytest.mark.parametrize("spec", ["012", "018"])
def test_real_map_gives_the_shared_paths_spec_011_lists(spec: str) -> None:
    spec_map = json.loads((ROOT / "evals" / "spec-paths.json").read_text())
    own = ("evals/cases/", "evals/fixtures/", "evals/stub-states/")
    shared = {p for p in spec_map["011"] if not p.startswith(own)}
    assert shared <= set(spec_map[spec])


def test_real_map_gives_each_spec_the_skill_its_cases_start_with() -> None:
    spec_map = json.loads((ROOT / "evals" / "spec-paths.json").read_text())
    for case in cases.load({})["cases"]:
        for grader in case["graders"]:
            if grader["type"] == "skills" and "first" in grader:
                skill = grader["first"].split(":")[-1]
                path = f"plugin/skills/{skill}/SKILL.md"
                patterns = spec_map[case["spec"]]
                assert any(glob_match(p, path) for p in patterns), case["id"]


def test_real_map_gives_each_case_its_fixture_and_stub_state() -> None:
    spec_map = json.loads((ROOT / "evals" / "spec-paths.json").read_text())
    for case in cases.load({})["cases"]:
        patterns = spec_map[case["spec"]]
        state = case["stub_state"]  # a name, or a map built on a base state
        state = state if isinstance(state, str) else state["base"]
        for path in (
            f"evals/fixtures/{case['fixture']}/_fixture.json",
            f"evals/stub-states/{state}.json",
        ):
            assert any(glob_match(p, path) for p in patterns), (case["id"], path)


@pytest.mark.parametrize("bad", ["", "**"])
def test_degenerate_patterns_do_not_crash(bad: str) -> None:
    glob_match(bad, "a/b")


def _shared_scripts(skill: Path, shared: Dict[str, Path]) -> Set[str]:
    """The plugin/scripts a skill names in its text or reaches through imports."""
    text = "".join(p.read_text(encoding="utf-8") for p in skill.rglob("*.md"))
    used = set(re.findall(r"([a-z_]+)\.py", text)) & shared.keys()
    todo = [shared[name] for name in used] + sorted(skill.rglob("*.py"))
    while todo:
        for node in ast.walk(ast.parse(todo.pop().read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in set(names) & shared.keys() - used:
                used.add(name)
                todo.append(shared[name])
    return used


def test_real_map_lists_every_shared_script_a_specs_skills_use() -> None:
    spec_map = json.loads((ROOT / "evals" / "spec-paths.json").read_text())
    shared = {p.stem: p for p in (ROOT / "plugin" / "scripts").glob("*.py")}
    for spec, patterns in spec_map.items():
        for skill in sorted((ROOT / "plugin" / "skills").iterdir()):
            if f"plugin/skills/{skill.name}/**" not in patterns:
                continue
            for name in sorted(_shared_scripts(skill, shared)):
                path = f"plugin/scripts/{name}.py"
                assert any(glob_match(p, path) for p in patterns), (spec, path)
