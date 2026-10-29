"""Tests for the stub state model: schema, merge patch and path queries."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from evals import cases, stubstate

ROOT = Path(__file__).resolve().parents[2]
EMPTY = ROOT / "evals" / "stub-states" / "empty.json"
ONE_PROJECT = ROOT / "tests" / "fixtures" / "evals" / "stub-states" / "one-project.json"


def _state(path: Path = ONE_PROJECT) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _fields(state: Any) -> List[str]:
    return [problem["field"] for problem in stubstate.validate(state)]


# Schema


@pytest.mark.parametrize("path", [EMPTY, ONE_PROJECT])
def test_shipped_states_validate(path: Path) -> None:
    assert stubstate.validate(_state(path)) == []


def test_state_missing_connection_names_the_field() -> None:
    state = _state(EMPTY)
    del state["connection"]
    problems = stubstate.validate(state)
    assert [p["field"] for p in problems] == ["connection"]
    assert "missing" in problems[0]["message"]


@pytest.mark.parametrize("key", ["user", "organizations"])
def test_other_top_level_fields_are_required(key: str) -> None:
    state = _state(EMPTY)
    del state[key]
    assert _fields(state) == [key]


def test_wrong_type_names_the_field() -> None:
    state = _state(EMPTY)
    state["connection"]["authorized"] = "yes"
    problems = stubstate.validate(state)
    assert [p["field"] for p in problems] == ["connection.authorized"]
    assert "boolean" in problems[0]["message"]


def test_missing_connection_key_names_the_field() -> None:
    state = _state(EMPTY)
    del state["connection"]["token_valid"]
    assert _fields(state) == ["connection.token_valid"]


@pytest.mark.parametrize(
    "change, fields",
    [
        ({"reachable": False, "server": "developer"}, []),
        ({"server": "plugin"}, []),
        ({"reachable": "no"}, ["connection.reachable"]),
        ({"server": "elsewhere"}, ["connection.server"]),
        ({"server": 1}, ["connection.server"]),
    ],
)
def test_optional_connection_fields(change: Any, fields: List[str]) -> None:
    state = _state(EMPTY)
    state["connection"].update(change)
    assert _fields(state) == fields


def test_nested_wrong_type_names_the_full_path() -> None:
    state = _state()
    state["organizations"][0]["projects"][0]["resources"][0]["strings"][0][
        "translations"
    ]["fr"]["reviewed"] = "true"
    assert _fields(state) == [
        "organizations[0].projects[0].resources[0].strings[0].translations.fr.reviewed"
    ]


def test_edit_and_change_time_fields_are_accepted() -> None:
    state = _state()
    entry = state["organizations"][0]["projects"][0]["resources"][0]["strings"][0]
    entry["source_edited"] = True
    entry["translations"]["fr"]["updated"] = "2026-01-01T00:00:00Z"
    assert stubstate.validate(state) == []


def test_edit_and_change_time_fields_need_their_types() -> None:
    state = _state()
    entry = state["organizations"][0]["projects"][0]["resources"][0]["strings"][0]
    entry["source_edited"] = "yes"
    entry["translations"]["fr"]["updated"] = 5
    base = "organizations[0].projects[0].resources[0].strings[0]"
    assert _fields(state) == [
        f"{base}.source_edited",
        f"{base}.translations.fr.updated",
    ]


def test_project_languages_must_be_strings() -> None:
    state = _state()
    state["organizations"][0]["projects"][0]["languages"] = ["fr", 3]
    assert _fields(state) == ["organizations[0].projects[0].languages[1]"]


def test_state_must_be_a_map() -> None:
    assert _fields([]) == [""]


def test_unknown_fields_are_allowed_for_later_specs() -> None:
    state = _state()
    state["tickets"] = []
    state["organizations"][0]["projects"][0]["extra"] = {"a": 1}
    assert stubstate.validate(state) == []


def test_every_problem_is_listed() -> None:
    state = _state(EMPTY)
    state["connection"]["configured"] = 1
    state["user"]["username"] = 2
    assert len(stubstate.validate(state)) == 2


def test_booleans_are_not_strings_or_numbers() -> None:
    state = _state(EMPTY)
    state["user"]["username"] = True
    assert _fields(state) == ["user.username"]


# JSON merge patch (RFC 7386, appendix A)

RFC_EXAMPLES = [
    ({"a": "b"}, {"a": "c"}, {"a": "c"}),
    ({"a": "b"}, {"b": "c"}, {"a": "b", "b": "c"}),
    ({"a": "b"}, {"a": None}, {}),
    ({"a": "b", "b": "c"}, {"a": None}, {"b": "c"}),
    ({"a": ["b"]}, {"a": "c"}, {"a": "c"}),
    ({"a": "c"}, {"a": ["b"]}, {"a": ["b"]}),
    ({"a": {"b": "c"}}, {"a": {"b": "d", "c": None}}, {"a": {"b": "d"}}),
    ({"a": [{"b": "c"}]}, {"a": [1]}, {"a": [1]}),
    (["a", "b"], ["c", "d"], ["c", "d"]),
    ({"a": "b"}, ["c"], ["c"]),
    ({"a": "foo"}, None, None),
    ({"a": "foo"}, "bar", "bar"),
    ({"e": None}, {"a": 1}, {"e": None, "a": 1}),
    ([1, 2], {"a": "b", "c": None}, {"a": "b"}),
    ({}, {"a": {"bb": {"ccc": None}}}, {"a": {"bb": {}}}),
]


@pytest.mark.parametrize(("target", "patch", "expected"), RFC_EXAMPLES)
def test_rfc_7386_examples(target: Any, patch: Any, expected: Any) -> None:
    assert stubstate.merge_patch(target, patch) == expected


def test_merge_patch_does_not_change_its_inputs() -> None:
    target = {"a": {"b": "c"}}
    patch = {"a": {"b": None, "d": {"e": 1}}}
    before = (copy.deepcopy(target), copy.deepcopy(patch))
    result = stubstate.merge_patch(target, patch)
    result["a"]["d"]["e"] = 2
    assert (target, patch) == before


def test_merge_patch_on_a_state_flips_one_field() -> None:
    state = stubstate.merge_patch(_state(EMPTY), {"connection": {"authorized": False}})
    assert state["connection"]["authorized"] is False
    assert state["connection"]["configured"] is True
    assert stubstate.validate(state) == []


# Queries

PROJECT = "organizations[slug=eval-org].projects[slug=eval-project]"


def test_query_with_index_and_slug_selectors() -> None:
    state = _state()
    assert stubstate.query(state, "user.username") == "eval-user"
    assert stubstate.query(state, "organizations[0].slug") == "eval-org"
    assert stubstate.query(state, f"{PROJECT}.source_language") == "en"
    assert stubstate.query(state, f"{PROJECT}.languages[1]") == "de"
    assert (
        stubstate.query(state, f"{PROJECT}.resources[slug=en-json].name") == "en.json"
    )
    assert (
        stubstate.query(state, "organizations[slug=eval-org]")
        == (state["organizations"][0])
    )


def test_query_returns_lists_and_false_values() -> None:
    state = _state()
    assert stubstate.query(state, "organizations") == state["organizations"]
    assert stubstate.query(state, "connection.configured") is True
    assert stubstate.query(state, f"{PROJECT}.settings.mt_fillup") is False


@pytest.mark.parametrize(
    "path",
    [
        "organizations[slug=nope].slug",
        "organizations[3]",
        "organizations[0].nope",
        "user.username.deeper",
        "user[0]",
        "organizations.slug",
        "connection[slug=x]",
        f"{PROJECT}.languages[slug=fr]",
    ],
)
def test_unresolvable_query_names_the_path(path: str) -> None:
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.query(_state(), path)
    assert path in str(error.value)
    assert error.value.path == path


def test_selector_matching_two_elements_fails_naming_the_path() -> None:
    state = _state()
    org = copy.deepcopy(state["organizations"][0])
    state["organizations"].append(org)
    path = "organizations[slug=eval-org].name"
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.query(state, path)
    assert path in str(error.value)
    assert "matches 2" in str(error.value)


@pytest.mark.parametrize(
    "path",
    ["", "a..b", "a[", "a[]", "a[x]", "a[-1]", "a[slug=]", "[0]", "a.", ".a", "a[0]b"],
)
def test_malformed_query_is_an_error(path: str) -> None:
    with pytest.raises(stubstate.QueryError):
        stubstate.query(_state(), path)


def test_selector_on_another_field_is_not_supported_yet() -> None:
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.query(_state(), f"{PROJECT}.resources[name=en.json]")
    assert "slug" in str(error.value)


# Resolving a case's stub state


def _root(tmp_path: Path) -> Path:
    states = tmp_path / "evals" / "stub-states"
    states.mkdir(parents=True)
    (states / "empty.json").write_text(EMPTY.read_text(encoding="utf-8"))
    return tmp_path


def test_resolve_a_name_and_a_base_with_patch(tmp_path: Path) -> None:
    root = _root(tmp_path)
    state, problems = stubstate.resolve("empty", root)
    assert problems == [] and state == _state(EMPTY)
    state, problems = stubstate.resolve(
        {"base": "empty", "patch": {"connection": {"authorized": False}}}, root
    )
    assert problems == [] and state["connection"]["authorized"] is False


def test_resolve_reports_a_broken_state_file(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "evals" / "stub-states" / "broken.json").write_text("{not json")
    _, problems = stubstate.resolve("broken", root)
    assert problems and problems[0]["field"] == "stub_state"


def test_resolve_reports_a_patch_that_breaks_the_schema(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _, problems = stubstate.resolve(
        {"base": "empty", "patch": {"connection": None}}, root
    )
    assert [p["field"] for p in problems] == ["stub_state.connection"]


# Case loading


def _write_case(root: Path, stub_state: str) -> None:
    (root / "evals" / "fixtures" / "empty").mkdir(parents=True)
    (root / "evals" / "fixtures" / "empty" / "README.md").write_text("x\n")
    folder = root / "evals" / "cases" / "001"
    folder.mkdir(parents=True)
    (folder / "case.yaml").write_text(
        "id: EV-001-01\n"
        "spec: '001'\n"
        "frs: [FR-1]\n"
        "user_story: US-1\n"
        "status: active\n"
        "fixture: empty\n"
        f"stub_state: {stub_state}\n"
        "developer:\n- {say: hello}\n"
        "graders:\n- {type: files, none: true}\n"
    )


def _problem_fields(root: Path) -> List[str]:
    result = cases.load({}, root=root)
    assert all(p["file"] == "evals/cases/001/case.yaml" for p in result["problems"])
    return [p["field"] for p in result["problems"]]


def test_case_with_a_valid_state_file_loads(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_case(root, "empty")
    result = cases.load({}, root=root)
    assert result["problems"] == [] and len(result["cases"]) == 1


def test_case_whose_state_file_fails_the_schema_is_rejected(tmp_path: Path) -> None:
    root = _root(tmp_path)
    state = _state(EMPTY)
    del state["connection"]
    (root / "evals" / "stub-states" / "bad.json").write_text(json.dumps(state))
    _write_case(root, "bad")
    result = cases.load({}, root=root)
    assert result["cases"] == []
    assert _problem_fields(root) == ["stub_state.connection"]
    assert "missing" in result["problems"][0]["message"]


def test_case_whose_patched_state_fails_the_schema_is_rejected(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_case(root, "{base: empty, patch: {connection: {authorized: 'yes'}}}")
    result = cases.load({}, root=root)
    assert result["cases"] == []
    assert _problem_fields(root) == ["stub_state.connection.authorized"]


def test_missing_state_file_is_still_one_problem(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_case(root, "nope")
    assert _problem_fields(root) == ["stub_state"]


# Writing


def test_write_replaces_the_file_and_leaves_no_temporary_file(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{}", encoding="utf-8")
    stubstate.write(path, {"connection": {}})
    assert path.read_text(encoding="utf-8") == '{\n  "connection": {}\n}\n'
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


# Fields the project tools use


def _confirmation(**fields: Any) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "id": "cf-1",
        "tool": "create_project",
        "user": "eval-user",
        "args": {"name": "Shop App", "target_languages": ["de", "fr"]},
        "turn": 1,
        "expired": False,
        "created": None,
    }
    entry.update(fields)
    return entry


def test_project_type_private_and_ai_fillup_are_accepted() -> None:
    state = _state()
    project = state["organizations"][0]["projects"][0]
    project.update({"type": "native", "private": False})
    project["settings"]["ai_fillup"] = True
    assert stubstate.validate(state) == []


def test_known_languages_and_confirmations_are_accepted() -> None:
    state = _state()
    state["known_languages"] = ["en", "fr", "pt_BR"]
    state["confirmations"] = [_confirmation()]
    assert stubstate.validate(state) == []


@pytest.mark.parametrize(
    "created",
    [None, "shop-app", ["tr-1", "tr-2"], []],
    ids=["null", "slug", "transfer ids", "empty list"],
)
def test_created_may_be_null_a_slug_or_a_list_of_transfer_ids(created: Any) -> None:
    state = _state()
    state["confirmations"] = [_confirmation(created=created)]
    assert stubstate.validate(state) == []


@pytest.mark.parametrize(
    "created",
    [3, 1.5, True, {"slug": "shop-app"}, [1], ["tr-1", None]],
    ids=["number", "float", "boolean", "map", "list of numbers", "list with null"],
)
def test_created_rejects_any_other_type(created: Any) -> None:
    state = _state()
    state["confirmations"] = [_confirmation(created=created)]
    assert _fields(state) == ["confirmations[0].created"]


def test_known_languages_must_be_a_list_of_strings() -> None:
    state = _state()
    state["known_languages"] = ["en", 5]
    assert _fields(state) == ["known_languages[1]"]
    state["known_languages"] = "en"
    assert _fields(state) == ["known_languages"]


def test_confirmations_must_be_a_list_of_maps_with_typed_fields() -> None:
    state = _state()
    state["confirmations"] = [
        _confirmation(turn="1", expired="no", user=4, args=[]),
        "cf-2",
    ]
    assert sorted(_fields(state)) == [
        "confirmations[0].args",
        "confirmations[0].expired",
        "confirmations[0].turn",
        "confirmations[0].user",
        "confirmations[1]",
    ]


def test_a_confirmation_needs_an_id_and_a_tool() -> None:
    state = _state()
    entry = _confirmation()
    del entry["id"], entry["tool"]
    state["confirmations"] = [entry]
    assert sorted(_fields(state)) == ["confirmations[0].id", "confirmations[0].tool"]


def test_a_turn_is_an_integer_not_a_boolean() -> None:
    state = _state()
    state["confirmations"] = [_confirmation(turn=True)]
    assert _fields(state) == ["confirmations[0].turn"]


def test_two_confirmations_may_not_share_an_id() -> None:
    state = _state()
    state["confirmations"] = [_confirmation(), _confirmation(tool="other")]
    assert _fields(state) == ["confirmations[1].id"]
