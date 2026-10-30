"""Tests for eval case loading, validation and selection."""

from __future__ import annotations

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


def _place(root: Path, folder: str, names: List[str], spec: str = "001") -> None:
    target = root / "evals" / "cases" / spec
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
    ("bad-id", "id"),
    ("slugged-id", "id"),
    ("spec-mismatch", "spec"),
    ("bad-status", "status"),
    ("bad-frs", "frs"),
    ("empty-developer", "developer"),
    ("bad-when", "developer[1].when"),
    ("reply-no-when", "developer[1].when"),
    ("first-when", "developer[0].when"),
    ("first-approves", "developer[0].approves"),
    ("approves-not-bool", "developer[1].approves"),
    ("text-only", "graders"),
    ("model-grader", "graders[0].type"),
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
    ("first-on-path-stub-set", "developer[0].on_path"),
    ("first-on-path-stub-set", "developer[0].stub_set"),
    ("single-turn-prompt-no-state", "developer[1].graders"),
    ("file-content-no-check", "graders[0]"),
    ("file-content-bad-fields", "graders[0].json[0].query"),
    ("file-content-bad-fields", "graders[0].json[1].matches"),
    ("file-content-bad-fields", "graders[0].json[2].absent"),
    ("file-content-bad-fields", "graders[0].json[3].keys"),
    ("file-content-bad-fields", "graders[0].json[4]"),
    ("file-content-bad-fields", "graders[0].json[6].equalz"),
    ("file-content-bad-fields", "graders[0].json[5].query"),
    ("file-content-bad-fields", "graders[1].path"),
    ("file-content-bad-fields", "graders[1].contains"),
    ("file-content-path-escapes", "graders[0].path"),
    ("file-content-path-escapes", "graders[1].path"),
    ("file-content-path-escapes", "graders[2].path"),
    ("fake-native-grader-bad", "graders[0].prompt"),
    ("grader-typo-key", "graders[0].not_startd"),
    ("fake-tx-credentials", "graders[0].credentials"),
    ("fake-tx-install", "graders[0].install"),
    ("stub-calls-typo-tool", "graders[0].tool"),
    ("stub-calls-unknown-key", "graders[0].arg"),
    ("stub-calls-no-tool", "graders[0].tool"),
    ("log-record-bad", "graders[0].record"),
    ("log-record-bad", "graders[1].record"),
    ("local-browser-absolute", "local_browser.dir"),
    ("local-browser-absolute", "local_browser.playwright"),
    ("local-browser-absolute", "local_browser.browsers[1]"),
    ("local-browser-absolute", "local_browser.extra"),
    ("local-browser-dotdot", "local_browser.dir"),
    ("local-browser-dotdot", "local_browser.browsers"),
    ("fake-installers-unknown", "fake_installers[1]"),
    ("fake-installers-unknown", "fake_installers[2]"),
    ("fake-installers-not-a-list", "fake_installers"),
    ("fake-native-cli-bad-values", "fake_native_cli.cli"),
    ("fake-native-cli-bad-values", "fake_native_cli.project"),
    ("fake-native-cli-bad-values", "fake_native_cli.resource"),
    ("fake-native-cli-bad-values", "fake_native_cli.version"),
    ("fake-native-cli-bad-values", "fake_native_cli.extra"),
    ("fake-native-cli-not-a-map", "fake_native_cli"),
    ("fake-native-cli-no-project", "fake_native_cli.project"),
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


def test_every_bad_fixture_is_listed() -> None:
    listed = {name for name, _ in BAD} | {"duplicate-id-a", "duplicate-id-b"}
    on_disk = {path.stem for path in (FIXTURES / "bad").glob("*.yaml")}
    assert listed == on_disk


def test_duplicate_id_names_the_second_file(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", ["duplicate-id-a", "duplicate-id-b"])
    result = _load(root)
    assert _find(result["problems"], "duplicate-id-b", "id")
    assert _find(result["problems"], "duplicate-id-a", "id") is None


def test_every_problem_is_listed_not_only_the_first(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", ["bad-id", "unknown-fixture", "bad-status"])
    result = _load(root)
    assert len(result["problems"]) == 3


def test_unparseable_yaml_is_a_problem(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    folder = root / "evals" / "cases" / "001"
    folder.mkdir(parents=True)
    (folder / "broken.yaml").write_text("id: [unclosed\n")
    result = _load(root)
    assert _find(result["problems"], "broken", "") is not None


def test_good_cases_load_with_defaults(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["minimal"])
    result = _load(root)
    assert result["problems"] == []
    (case,) = result["cases"]
    assert case["id"] == "EV-001-70"
    assert case["plugins"] == ["plugin"]
    assert case["paths"] == ["-"]
    assert case["single_turn"] is False
    assert case["timeout_s"] is None
    assert case["secrets"] == []
    assert case["file"] == "evals/cases/001/minimal.yaml"


def test_full_case_loads(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["full"])
    expected = root / "evals" / "cases" / "001" / "expected"
    expected.mkdir()
    (expected / "a.txt").write_text("a\n")
    result = _load(root)
    assert result["problems"] == []
    assert result["cases"][0]["timeout_s"] == 120


def test_case_graded_only_by_file_content_loads(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["file-content-only"])
    assert _load(root)["problems"] == []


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


def test_test_only_plugin_must_exist_and_loads_when_present(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "bad", ["unknown-plugin"])
    (root / "evals" / "plugins" / "nope").mkdir(parents=True)
    assert _load(root)["problems"] == []


def _selection_root(tmp_path: Path) -> Path:
    root = _make_root(tmp_path)
    rows = [
        ("001", "EV-001-01", "FR-1", "US-1"),
        ("001", "EV-001-02", "FR-2", "US-2"),
        ("002", "EV-002-01", "FR-1", "US-1"),
        ("002", "EV-002-02", "FR-2", "US-1"),
    ]
    for spec, case_id, fr, story in rows:
        folder = root / "evals" / "cases" / spec
        folder.mkdir(parents=True, exist_ok=True)
        text = (FIXTURES / "good" / "minimal.yaml").read_text()
        text = text.replace("EV-001-70", case_id).replace("'001'", f"'{spec}'")
        text = text.replace("FR-1", fr).replace("US-1", story)
        (folder / f"{case_id}.yaml").write_text(text)
    return root


def _ids(result: Dict[str, Any]) -> List[str]:
    return sorted(case["id"] for case in result["cases"])


def test_no_selector_selects_every_case(tmp_path: Path) -> None:
    result = _load(_selection_root(tmp_path))
    assert result["problems"] == []
    assert len(result["cases"]) == 4


def test_select_by_id_spec_fr_and_story(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    assert _ids(_load(root, ids=["EV-002-02"])) == ["EV-002-02"]
    assert _ids(_load(root, specs=["001"])) == ["EV-001-01", "EV-001-02"]
    assert _ids(_load(root, frs=["002:FR-1"])) == ["EV-002-01"]
    assert _ids(_load(root, stories=["002:US-1"])) == ["EV-002-01", "EV-002-02"]


def test_values_of_one_selector_or(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    assert _ids(_load(root, ids=["EV-001-01", "EV-002-02"])) == [
        "EV-001-01",
        "EV-002-02",
    ]
    assert _ids(_load(root, specs=["001", "002"])) == [
        "EV-001-01",
        "EV-001-02",
        "EV-002-01",
        "EV-002-02",
    ]


def test_different_selectors_and(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    assert _ids(_load(root, specs=["002"], stories=["002:US-1"], frs=["002:FR-2"])) == [
        "EV-002-02"
    ]
    assert _ids(_load(root, specs=["001"], ids=["EV-002-01"])) == []
    assert _ids(_load(root, ids=["EV-001-02"], frs=["001:FR-1"])) == []


def test_unknown_id_is_a_problem(tmp_path: Path) -> None:
    result = _load(_selection_root(tmp_path), ids=["EV-009-09"])
    assert any(
        p["field"] == "ids" and "EV-009-09" in p["message"] for p in result["problems"]
    )


def test_malformed_fr_or_story_selector_is_a_problem(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    assert any(p["field"] == "frs" for p in _load(root, frs=["FR-1"])["problems"])
    assert any(
        p["field"] == "stories" for p in _load(root, stories=["US-1"])["problems"]
    )


def test_fr_or_story_that_selects_no_case_is_a_problem(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    fr = _load(root, frs=["001:FR-9"])
    assert any(
        p["field"] == "frs" and "001:FR-9" in p["message"] for p in fr["problems"]
    )
    story = _load(root, stories=["001:US-9"])
    assert any(p["field"] == "stories" for p in story["problems"])
    assert _load(root, frs=["002:FR-1"])["problems"] == []


def test_every_grader_type_the_validator_accepts_has_a_grader() -> None:
    assert set(cases.GRADER_TYPES) <= set(graders.GRADERS)
    assert set(cases.GRADER_KEYS) <= set(cases.GRADER_TYPES)


def test_spec_with_no_cases_is_a_warning(tmp_path: Path) -> None:
    result = _load(_selection_root(tmp_path), specs=["009"])
    assert result["problems"] == []
    assert result["cases"] == []
    assert any("009" in warning for warning in result["warnings"])


def test_selection_validates_only_the_selected_specs(tmp_path: Path) -> None:
    root = _selection_root(tmp_path)
    _place(root, "bad", ["bad-id"], spec="002")
    assert _load(root, specs=["001"])["problems"] == []
    assert _load(root, specs=["002"])["problems"] != []


def test_spec_1_cases_in_their_current_format_only_fail_on_renamed_fields() -> None:
    result = cases.load({"specs": ["001"]})
    allowed = {"developer", "graders"}
    for problem in result["problems"]:
        assert problem["field"].split("[")[0].split(".")[0] in allowed, problem


def test_the_repo_cases_load_clean_and_are_active() -> None:
    result = cases.load({})
    assert result["problems"] == []
    by_id = {case["id"]: case for case in result["cases"]}
    assert by_id["EV-001-01"]["status"] == "active"
    assert by_id["EV-001-05"]["status"] == "active"
    prompts = by_id["EV-001-05"]["developer"]
    assert len(prompts) == 5
    assert all(
        prompt["graders"][0]["type"] == "skills" and "first" in prompt["graders"][0]
        for prompt in prompts
    )
    assert {"type": "plugins", "loaded": ["transifex"], "only": True} in by_id[
        "EV-001-01"
    ]["graders"]
