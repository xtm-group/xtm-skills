"""Tests for eval case loading, validation and selection."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

from evals import cases, graders

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "evals" / "cases"

Problem = Dict[str, str]


def _make_root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    fixtures = root / "evals" / "fixtures"
    for name in ("empty", "ignored", "open"):
        (fixtures / name).mkdir(parents=True)
        (fixtures / name / "README.md").write_text("fixture\n")
    (fixtures / "ignored" / ".gitignore").write_text(".env\n")
    states = root / "evals" / "stub-states"
    states.mkdir(parents=True)
    shutil.copy(ROOT / "evals" / "stub-states" / "empty.json", states / "empty.json")
    (root / "plugin").mkdir()
    return root


def _place(root: Path, folder: str, names: List[str], skill: str = "sync") -> None:
    target = root / "evals" / "cases" / skill
    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copy(FIXTURES / folder / f"{name}.yaml", target / f"{name}.yaml")


def _load(root: Path, **selection: Any) -> Dict[str, Any]:
    return cases.load(selection, root=root)


def _find(problems: List[Problem], file: str, field: str) -> Optional[Problem]:
    for problem in problems:
        if problem["file"].endswith(f"/{file}.yaml") and problem["field"] == field:
            return problem
    return None


BAD: List[Tuple[str, str]] = [
    ("missing-field", "fixture"),
    ("unknown-field", "flavour"),
    ("optional-field", "developer[1].optional"),
    ("kind-field", "kind"),
    ("checks-field", "checks"),
    ("unknown-fixture", "fixture"),
    ("unknown-stub-state", "stub_state"),
    ("stub-state-bad-base", "stub_state.base"),
    ("unknown-plugin", "plugins[1]"),
    ("old-fields", "id"),
    ("old-fields", "spec"),
    ("old-fields", "frs"),
    ("old-fields", "user_story"),
    ("bad-status", "status"),
    ("empty-developer", "developer"),
    ("bad-when", "developer[1].when"),
    ("reply-no-when", "developer[1].when"),
    ("first-when", "developer[0].when"),
    ("first-approves", "developer[0].approves"),
    ("approves-not-bool", "developer[1].approves"),
    ("text-only", "graders"),
    ("model-grader", "graders[0].rubric"),
    ("model-no-question", "graders[0].question"),
    ("unknown-grader", "graders[0].type"),
    ("files-two-modes", "graders[0]"),
    ("files-expected-missing", "graders[0].exact.a.txt"),
    ("env-not-ignored", "secrets[0].file"),
    ("secret-line-no-value", "secrets[0].line"),
    ("message-graders-outside-single-turn", "developer[0].graders"),
    ("single-turn-when", "developer[1].when"),
    ("single-turn-approves", "developer[1].approves"),
    ("single-turn-first-approves", "developer[0].approves"),
    ("single-turn-stub-change", "developer[1].stub_change"),
    ("stub-state-set-unresolved", "stub_state.set[0].path"),
    ("stub-set-no-value", "developer[1].stub_set[0].value"),
    ("stub-set-null-index", "developer[1].stub_set[0].path"),
    ("stub-set-not-in-state", "developer[1].stub_set[0].path"),
    ("stub-set-other-path", "developer[2].stub_set[0].path"),
    ("stub-set-bad-type", "developer[1]"),
    ("first-on-path-stub-set", "developer[0].on_path"),
    ("first-on-path-stub-set", "developer[0].stub_set"),
    ("single-turn-prompt-no-state", "developer[1].graders"),
    ("grader-file-content-no-check", "graders[0]"),
    ("grader-file-content-bad-pattern", "graders[0].matches"),
    ("grader-file-content-bad-options", "graders[0].file"),
    ("grader-file-content-bad-options", "graders[1].file"),
    ("grader-file-content-bad-options", "graders[2].keys"),
    ("grader-file-content-bad-options", "graders[3].path"),
    ("grader-file-content-bad-options", "graders[4].contains"),
    ("grader-fake-native", "graders[0].type"),
    ("grader-typo-key", "graders[0].not_startd"),
    ("fake-tx-credentials", "graders[0].credentials"),
    ("fake-tx-install", "graders[0].install"),
    ("stub-calls-typo-tool", "graders[0].tool"),
    ("stub-calls-unknown-key", "graders[0].arg"),
    ("stub-calls-no-tool", "graders[0].tool"),
    ("log-record-bad", "graders[0].record"),
    ("log-record-bad", "graders[1].record"),
    ("grader-bad-turn", "graders[0].turn"),
    ("grader-bad-turn", "graders[1].turn"),
    ("grader-bad-turn", "graders[2].turn"),
    ("grader-bad-turn", "graders[3].turn"),
    ("grader-bad-turn", "graders[6].turn"),
]


@pytest.mark.parametrize(("name", "field"), BAD)
def test_bad_case_is_rejected_naming_file_and_field(
    tmp_path: Path, name: str, field: str
) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", [name])
    result = _load(root)
    assert _find(result["problems"], name, field), result["problems"]
    assert result["cases"] == []


def test_a_text_grader_may_grade_the_last_turn(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", ["grader-bad-turn"])
    assert _find(_load(root)["problems"], "grader-bad-turn", "graders[4].turn") is None


def test_a_turn_on_a_grader_that_takes_none_is_reported_once(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", ["grader-bad-turn"])
    found = [
        p
        for p in _load(root)["problems"]
        if p["file"].endswith("/grader-bad-turn.yaml")
        and p["field"] == "graders[5].turn"
    ]
    assert [p["message"] for p in found] == ["unknown option for a stub_state grader"]


def test_every_bad_fixture_is_listed() -> None:
    listed = {name for name, _ in BAD}
    on_disk = {path.stem for path in (FIXTURES / "bad").glob("*.yaml")}
    assert listed == on_disk


def test_every_problem_is_listed_not_only_the_first(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", ["old-fields", "unknown-fixture", "bad-status"])
    result = _load(root)
    assert len(result["problems"]) == 6


def test_unparseable_yaml_is_a_problem(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    folder = root / "evals" / "cases" / "sync"
    folder.mkdir(parents=True)
    (folder / "broken.yaml").write_text("status: [unclosed\n")
    result = _load(root)
    assert _find(result["problems"], "broken", "") is not None


def test_good_cases_load_with_defaults(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["minimal"])
    result = _load(root)
    assert result["problems"] == []
    (case,) = result["cases"]
    assert case["name"] == "sync/minimal"
    assert case["plugins"] == ["plugin"]
    assert case["paths"] == ["-"]
    assert case["single_turn"] is False
    assert case["timeout_s"] is None
    assert case["secrets"] == []
    assert case["file"] == "evals/cases/sync/minimal.yaml"


def test_full_case_loads(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["full"])
    expected = root / "evals" / "cases" / "sync" / "expected"
    expected.mkdir()
    (expected / "a.txt").write_text("a\n")
    result = _load(root)
    assert result["problems"] == []
    assert result["cases"][0]["timeout_s"] == 120
    assert result["cases"][0]["local_browser"]["browsers"] == ["chromium-1223"]


def test_single_turn_case_with_five_prompts_and_own_graders_loads(
    tmp_path: Path,
) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["single-turn-five"])
    result = _load(root)
    assert result["problems"] == []
    (case,) = result["cases"]
    assert len(case["developer"]) == 5
    assert case["graders"] == []


def test_case_graded_by_file_content_alone_loads(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["file-content-only"])
    assert _load(root)["problems"] == []


def test_test_only_plugin_must_exist_and_loads_when_present(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", ["unknown-plugin"])
    (root / "evals" / "plugins" / "nope").mkdir(parents=True)
    assert _load(root)["problems"] == []


def _selection_root(tmp_path: Path) -> Path:
    root = _make_root(tmp_path)
    for skill, behaviour in [
        ("connect", "signs-in"),
        ("connect", "uses-a-token"),
        ("sync", "pulls"),
        ("sync", "pushes"),
    ]:
        folder = root / "evals" / "cases" / skill
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(FIXTURES / "good" / "minimal.yaml", folder / f"{behaviour}.yaml")
    return root


def _names(result: Dict[str, Any]) -> List[str]:
    return sorted(case["name"] for case in result["cases"])


def test_no_selector_selects_every_case(tmp_path: Path) -> None:
    result = _load(_selection_root(tmp_path))
    assert result["problems"] == []
    assert len(result["cases"]) == 4


def test_select_by_case_name_and_by_skill(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    assert _names(_load(root, cases=["sync/pushes"])) == ["sync/pushes"]
    assert _names(_load(root, skills=["connect"])) == [
        "connect/signs-in",
        "connect/uses-a-token",
    ]


def test_values_of_one_selector_or(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    assert _names(_load(root, cases=["connect/signs-in", "sync/pulls"])) == [
        "connect/signs-in",
        "sync/pulls",
    ]
    assert len(_load(root, skills=["connect", "sync"])["cases"]) == 4


def test_different_selectors_and(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    assert _names(_load(root, skills=["sync"], cases=["sync/pulls"])) == ["sync/pulls"]
    assert _names(_load(root, skills=["sync"], cases=["connect/signs-in"])) == []


def test_unknown_case_name_is_a_problem(tmp_path: Path) -> None:
    result = _load(_selection_root(tmp_path), cases=["sync/nothing"])
    assert any(
        p["field"] == "cases" and "sync/nothing" in p["message"]
        for p in result["problems"]
    )


def test_a_name_must_be_lowercase_kebab_case(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    folder = root / "evals" / "cases" / "sync"
    folder.mkdir(parents=True)
    shutil.copy(FIXTURES / "good" / "minimal.yaml", folder / "Pull_Again.yaml")
    result = _load(root)
    assert _find(result["problems"], "Pull_Again", "") is not None
    nested = folder / "deeper"
    nested.mkdir()
    shutil.copy(FIXTURES / "good" / "minimal.yaml", nested / "pull-again.yaml")
    assert _find(_load(root)["problems"], "pull-again", "") is not None


def test_every_grader_type_the_validator_accepts_has_a_grader() -> None:
    assert set(cases.GRADER_TYPES) <= set(graders.GRADERS)
    assert set(cases.GRADER_KEYS) <= set(cases.GRADER_TYPES)


def test_skill_with_no_cases_is_a_warning(tmp_path: Path) -> None:
    result = _load(_selection_root(tmp_path), skills=["localize"])
    assert result["problems"] == []
    assert result["cases"] == []
    assert any("localize" in warning for warning in result["warnings"])


def test_selection_validates_only_the_selected_skills(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    _place(root, "bad", ["bad-status"], skill="connect")
    assert _load(root, skills=["sync"])["problems"] == []
    assert _load(root, skills=["connect"])["problems"] != []


def test_the_repo_cases_load_clean_and_are_named_by_skill_and_behaviour() -> None:
    result = cases.load({})
    assert result["problems"] == []
    by_name = {case["name"]: case for case in result["cases"]}
    for name, case in by_name.items():
        assert case["file"] == f"evals/cases/{name}.yaml"
        assert "EV-" not in name
        assert len(name.split("/")) == 2
    assert by_name["plugin/lists-what-the-plugin-can-do"]["status"] == "active"
    prompts = by_name["localize/routes-five-requests-to-their-skills"]["developer"]
    assert len(prompts) == 5
    assert {"type": "plugins", "loaded": ["xtm-transifex"], "only": True} in by_name[
        "plugin/lists-what-the-plugin-can-do"
    ]["graders"]


def test_plugin_script_calls_are_graded_on_the_python3_log_not_on_bash_text() -> None:
    names = {path.stem for path in (ROOT / "plugin").rglob("*.py")}
    script = re.compile(r"\b(" + "|".join(sorted(names)) + r")\b")
    for case in cases.load({})["cases"]:
        graders = list(case["graders"])
        for message in case["developer"]:
            graders += message.get("graders") or []
        for grader in graders:
            log = grader.get("log", grader.get("source", "any"))
            if grader["type"] in ("log", "commands") and log in ("bash", "any"):
                assert not script.search(str(grader.get("pattern", ""))), (
                    case["name"],
                    grader,
                )


def test_a_case_that_starts_a_chaining_skill_never_forbids_connect() -> None:
    # these skills start connect or run its check, so no case may forbid connect
    chaining = {
        "xtm-transifex:sync",
        "xtm-transifex:localize",
        "xtm-transifex:localization-context",
    }
    for case in cases.load({})["cases"]:
        graders = list(case["graders"])
        for message in case["developer"]:
            graders += message.get("graders") or []
        skills = [g for g in graders if g["type"] == "skills"]
        starts = [g.get("first") or (g.get("order") or [None])[0] for g in skills]
        if chaining.intersection(starts):
            assert not any(
                "xtm-transifex:connect" in g.get("not_started", []) for g in skills
            ), case["name"]


def test_no_case_file_carries_an_id_a_spec_or_a_story() -> None:
    for path in (ROOT / "evals" / "cases").rglob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        for field in ("id", "spec", "frs", "user_story"):
            assert not text.startswith(f"{field}:") and f"\n{field}:" not in text, path


def test_every_gate_case_exists() -> None:
    gate = json.loads((ROOT / "evals/harness.json").read_text(encoding="utf-8"))
    names = {c["name"] for c in cases.load({}, root=ROOT)["cases"]}
    assert gate["gate_cases"] and set(gate["gate_cases"]) <= names


def test_every_result_names_an_existing_case() -> None:
    # nothing prunes results: a deleted or renamed case would leave one behind
    results = ROOT / "evals" / "results"
    orphans = [
        str(p.relative_to(results))
        for p in results.rglob("*.json")
        if not (ROOT / "evals" / "cases" / p.relative_to(results))
        .with_suffix(".yaml")
        .is_file()
    ]
    assert orphans == []
