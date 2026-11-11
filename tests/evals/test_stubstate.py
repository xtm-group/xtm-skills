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
BROWSER = ROOT / "tests" / "fixtures" / "evals" / "stub-states" / "browser.json"
PUSH_STATE = ROOT / "evals" / "stub-states" / "native-sync-push.json"


def _state(path: Path = ONE_PROJECT) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _fields(state: Any) -> List[str]:
    return [problem["field"] for problem in stubstate.validate(state)]


# Schema


@pytest.mark.parametrize("path", [EMPTY, ONE_PROJECT, BROWSER])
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


@pytest.mark.parametrize(
    "value, fields",
    [
        ([], []),
        (["fr", "de"], []),
        ("fr", ["user.can_review"]),
        ({"fr": True}, ["user.can_review"]),
        (["fr", 3], ["user.can_review[1]"]),
    ],
    ids=["empty", "languages", "a string", "a map", "a number in the list"],
)
def test_user_can_review_is_a_list_of_language_codes(
    value: Any, fields: List[str]
) -> None:
    state = _state()
    state["user"]["can_review"] = value
    assert _fields(state) == fields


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
    [
        "",
        "a..b",
        "a[",
        "a[]",
        "a[x]",
        "a[-1]",
        "a[slug=]",
        "[0]",
        "a.",
        ".a",
        "a[0]b",
        'a.["b"]',
        '["a"',
        '["a"]b',
        '["a"b"]',
    ],
)
def test_malformed_query_is_an_error(path: str) -> None:
    with pytest.raises(stubstate.QueryError):
        stubstate.query(_state(), path)


def test_quoted_key_reaches_a_key_with_dots_or_brackets() -> None:
    state = {"a.b": 1, "x": {"c]d": [{"e": 2}]}, "": 3}
    assert stubstate.query(state, '["a.b"]') == 1
    assert stubstate.query(state, 'x["c]d"][0].e') == 2
    assert stubstate.query(state, '[""]') == 3


def test_selector_works_on_any_scalar_field() -> None:
    state = _state()
    assert stubstate.query(state, f"{PROJECT}.resources[name=en.json].slug") == (
        "en-json"
    )
    strings = f"{PROJECT}.resources[slug=en-json].strings"
    assert stubstate.query(state, f"{strings}[key=hello].source") == "Hello"
    assert stubstate.query(state, "organizations[can_create_projects=true].slug") == (
        "eval-org"
    )
    assert stubstate.query(state, f"{PROJECT}.languages[0]") == "fr"
    assert stubstate.query({"a": [{"n": 2, "x": 1}, {"n": 3}]}, "a[n=3]") == {"n": 3}
    assert stubstate.query({"a": [{"n": None}]}, "a[n=null]") == {"n": None}


def test_selector_on_null_does_not_match_an_element_without_the_field() -> None:
    state = {"l": [{"k": 1}, {"j": 2}]}
    with pytest.raises(stubstate.QueryError, match="no element"):
        stubstate.query(state, "l[k=null]")


@pytest.mark.parametrize(
    "path",
    [
        "organizations[Slug=eval-org]",  # field names are case sensitive
        "organizations[slug=EVAL-ORG]",
        f"{PROJECT}[languages=fr]",  # a list is not a scalar
        f"{PROJECT}[settings=tm_fillup]",
        "organizations[projects=x]",
    ],
)
def test_selector_does_not_match_a_value_that_is_not_a_scalar_equal_to_it(
    path: str,
) -> None:
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.query(_state(), path)
    assert path in str(error.value)


@pytest.mark.parametrize(
    ("written", "value"),
    [
        ("true", True),
        ('"true"', "true"),
        ("1", 1),
        ('"1"', "1"),
        ("null", None),
        ('"null"', "null"),
    ],
)
def test_selector_matches_a_value_of_the_same_json_type_only(
    written: str, value: Any
) -> None:
    state = {"a": [{"k": v} for v in (True, "true", 1, "1", None, "null")]}
    assert stubstate.query(state, f"a[k={written}]") == {"k": value}


def test_selector_does_not_match_a_float_for_an_integer() -> None:
    with pytest.raises(stubstate.QueryError, match="no element"):
        stubstate.query({"a": [{"k": 1.0}]}, "a[k=1]")


def test_selector_on_a_field_two_elements_share_fails_naming_the_path() -> None:
    state = {"strings": [{"key": "a", "t": "x"}, {"key": "b", "t": "x"}, {"key": 1}]}
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.query(state, "strings[t=x].key")
    assert "strings[t=x].key" in str(error.value) and "matches 2" in str(error.value)


def test_an_index_made_of_non_ascii_digits_is_an_error_not_a_crash() -> None:
    with pytest.raises(stubstate.QueryError):
        stubstate.query(_state(), "organizations[\u00b2]")


# Setting a path (stub_set, stub_state.set)

STRINGS = f"{PROJECT}.resources[slug=en-json].strings"


@pytest.mark.parametrize(
    ("field", "value"),
    [("source", "Hi"), ("translations.de", {"text": "Hallo"})],
)
def test_set_changes_or_adds_a_field_inside_an_array_element(
    field: str, value: Any
) -> None:
    path = f"{STRINGS}[key=hello].{field}"
    after = stubstate.set_path(_state(), path, value)
    assert stubstate.query(after, path) == value
    assert stubstate.validate(after) == []


def test_set_creates_the_missing_objects_on_the_way() -> None:
    assert stubstate.set_path({"a": {}}, "a.b.c", 1) == {"a": {"b": {"c": 1}}}
    assert stubstate.set_path({}, "a", 0) == {"a": 0}


def test_set_with_null_deletes_the_field_and_a_missing_field_stays_missing() -> None:
    state = {"a": {"b": 1, "c": 2}}
    assert stubstate.set_path(state, "a.b", None) == {"a": {"c": 2}}
    assert stubstate.set_path(state, "a.z", None) == state
    assert stubstate.set_path(state, "x.y.z", None) == state
    assert stubstate.set_path({"a": {"b": 1}}, "a.b", False) == {"a": {"b": False}}


def test_set_through_a_null_field_fails_naming_what_is_there() -> None:
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.set_path({"a": None}, "a.b.c", 1)
    assert error.value.message == "no object to hold b, found null"


def test_set_with_an_index_last_replaces_that_element() -> None:
    after = stubstate.set_path(_state(), f"{PROJECT}.languages[1]", "es")
    assert stubstate.query(after, f"{PROJECT}.languages") == ["fr", "es"]


@pytest.mark.parametrize(
    "path",
    [
        "organizations[slug=nope].name",  # a selector that matches nothing
        "organizations[4].name",  # an index past the end
        "organizations[4]",
        "organizations[0].projects[0].nope[0].x",  # a list that is missing
        "user[0]",  # an index on an object
        "user.username.deeper",  # a field of a string
        "organizations.slug",  # a field of a list
        "organizations[slug=eval-org]",  # a selector last
        "organizations[0].slug.",
        "",
    ],
)
def test_set_on_a_path_that_does_not_resolve_names_the_path(path: str) -> None:
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.set_path(_state(), path, 1)
    assert error.value.path == path


def test_set_does_not_change_its_input() -> None:
    state = _state()
    before = copy.deepcopy(state)
    stubstate.set_path(state, f"{PROJECT}.name", "x")
    assert state == before


def test_set_with_null_on_an_index_is_refused_not_guessed() -> None:
    with pytest.raises(stubstate.QueryError) as error:
        stubstate.set_path({"a": [1, 2]}, "a[0]", None)
    assert error.value.path == "a[0]"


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


def test_resolve_applies_set_after_patch(tmp_path: Path) -> None:
    root = _root(tmp_path)
    state, problems = stubstate.resolve(
        {
            "base": "empty",
            "patch": {"user": {"username": "first"}},
            "set": [{"path": "user.username", "value": "second"}],
        },
        root,
    )
    assert problems == [] and state["user"]["username"] == "second"


def test_resolve_reports_a_set_that_does_not_resolve_naming_its_field(
    tmp_path: Path,
) -> None:
    root = _root(tmp_path)
    _, problems = stubstate.resolve(
        {
            "base": "empty",
            "set": [{"path": "user.a", "value": 1}, {"path": "x[0].y", "value": 1}],
        },
        root,
    )
    assert [p["field"] for p in problems] == ["stub_state.set[1].path"]
    assert problems[0]["message"] == "no field x"


def test_resolve_reports_a_set_that_breaks_the_schema(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _, problems = stubstate.resolve(
        {"base": "empty", "set": [{"path": "connection.authorized", "value": "yes"}]},
        root,
    )
    assert [p["field"] for p in problems] == ["stub_state.connection.authorized"]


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


def test_project_type_may_be_null() -> None:
    state = _state()
    state["organizations"][0]["projects"][0]["type"] = None
    assert stubstate.validate(state) == []
    state["organizations"][0]["projects"][0]["type"] = 3
    assert _fields(state) == ["organizations[0].projects[0].type"]


def test_has_resource_finds_a_resource_by_organization_project_and_slug() -> None:
    state = _state(PUSH_STATE)
    assert stubstate.has_resource(state, "eval-org", "native-app", "native-app")
    assert not stubstate.has_resource(state, "eval-org", "native-app", "other")
    assert not stubstate.has_resource(state, "eval-org", "other", "native-app")
    assert not stubstate.has_resource(state, "other", "native-app", "native-app")
    assert not stubstate.has_resource({}, "eval-org", "native-app", "native-app")


def test_ai_fillup_may_be_null() -> None:
    state = _state()
    state["organizations"][0]["projects"][0]["settings"]["ai_fillup"] = None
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


# Transfer fields


def _transfer_state() -> Dict[str, Any]:
    state = _state()
    state["connection"]["auth"] = "api_token"
    state["limits"] = {"upload_bytes": 100, "download_bytes": 200}
    resource = state["organizations"][0]["projects"][0]["resources"][0]
    resource["stub_upload"] = {
        "status": "failed",
        "parse_errors": [{"line": 3, "detail": "Unexpected token"}],
    }
    resource["stub_download"] = {"status": "processing"}
    state["transfers"] = [
        {
            "transfer_id": "tr_1",
            "kind": "source",
            "status": "awaiting_bytes",
            "caller": "eval-user",
            "organization": "eval-org",
            "project": "eval-project",
            "resource": "en-json",
            "expires_at": "2026-10-01T00:10:00Z",
            "bytes": 5,
            "sha256": "0" * 64,
        }
    ]
    state["tickets"] = [
        {"ticket_id": "t", "kind": "source", "transfer_id": "tr_1", "used": False}
    ]
    return state


def test_transfer_fields_are_accepted() -> None:
    assert stubstate.validate(_transfer_state()) == []


@pytest.mark.parametrize("kind", ["screenshot", "texts"])
def test_a_screenshot_or_texts_transfer_has_a_name_and_no_resource(kind: str) -> None:
    state = _transfer_state()
    state["transfers"][0].update(kind=kind, name="Home")
    del state["transfers"][0]["resource"]
    assert stubstate.validate(state) == []
    del state["transfers"][0]["name"]
    assert _fields(state) == ["transfers[0].name"]


def test_a_ticket_must_name_a_transfer_of_the_state() -> None:
    state = stubstate.set_path(_transfer_state(), "tickets[0].transfer_id", "tr_9")
    assert _fields(state) == ["tickets[0].transfer_id"]
    del state["transfers"]
    assert _fields(state) == ["tickets[0].transfer_id"]


RESOURCE = "organizations[0].projects[0].resources[0]"


@pytest.mark.parametrize(
    "path, value, field",
    [
        ("connection.auth", "cookie", "connection.auth"),
        ("limits.upload_bytes", "100", "limits.upload_bytes"),
        ("limits", [], "limits"),
        (f"{RESOURCE}.stub_upload.status", "done", f"{RESOURCE}.stub_upload.status"),
        (
            f"{RESOURCE}.stub_upload.parse_errors[0].line",
            "3",
            f"{RESOURCE}.stub_upload.parse_errors[0].line",
        ),
        (
            f"{RESOURCE}.stub_download.status",
            "ready",
            f"{RESOURCE}.stub_download.status",
        ),
        ("transfers[0].kind", "upload", "transfers[0].kind"),
        ("transfers[0].status", "sent", "transfers[0].status"),
        ("transfers[0].transfer_id", None, "transfers[0].transfer_id"),
        ("transfers[0].caller", None, "transfers[0].caller"),
        ("transfers[0].sha256", None, "transfers[0].sha256"),
        ("tickets[0].kind", "screen", "tickets[0].kind"),
        ("tickets[0].used", "no", "tickets[0].used"),
        ("tickets[0].expired", 1, "tickets[0].expired"),
        ("tickets[0].transfer_id", None, "tickets[0].transfer_id"),
    ],
)
def test_transfer_fields_name_the_field_they_break(
    path: str, value: Any, field: str
) -> None:
    state = stubstate.set_path(_transfer_state(), path, value)
    assert _fields(state) == [field]


# Browser section

PAGE = "browser.pages[0]"


@pytest.mark.parametrize(
    "path, value, field",
    [
        (f"{PAGE}.items[2].id", "who", f"{PAGE}.items[2].id"),
        (f"{PAGE}.late_items[0].id", "i1", f"{PAGE}.late_items[0].id"),
        (f"{PAGE}.unlocatable[1]", "gone", f"{PAGE}.unlocatable[1]"),
        (f"{PAGE}.unlocatable[1]", {}, f"{PAGE}.unlocatable[1]"),
        (f"{PAGE}.items[1].id", ["who"], f"{PAGE}.items[1].id"),
        (f"{PAGE}.items[1].kind", "video", f"{PAGE}.items[1].kind"),
        (f"{PAGE}.items[2].value", None, f"{PAGE}.items[2].value"),
        (f"{PAGE}.items[1].split", ["Signed in"], f"{PAGE}.items[1].split"),
        (f"{PAGE}.items[1].split", [1], f"{PAGE}.items[1].split[0]"),
        (f"{PAGE}.items[1].frame", 0, f"{PAGE}.items[1].frame"),
        (f"{PAGE}.items[1].frame", "1", f"{PAGE}.items[1].frame"),
        (f"{PAGE}.png", 3, f"{PAGE}.png"),
        (f"{PAGE}.items[1].shown", "no", f"{PAGE}.items[1].shown"),
        (f"{PAGE}.moves_to", 1, f"{PAGE}.moves_to"),
        ("browser.pages[1].path", "/", "browser.pages[1].path"),
        ("browser.base_url", None, "browser.base_url"),
    ],
)
def test_a_bad_browser_page_names_the_field(path: str, value: Any, field: str) -> None:
    assert _fields(stubstate.set_path(_state(BROWSER), path, value)) == [field]


# Screenshot fields

PROJECT = "organizations[0].projects[0]"
STRINGS = f"{PROJECT}.resources[0].strings"


def _screenshot_state() -> Dict[str, Any]:
    state = _state()
    project = state["organizations"][0]["projects"][0]
    project["screenshots"] = [
        {
            "id": "ss-home",
            "name": "Home",
            "format": "PNG",
            "bytes": 67,
            "maps": [{"resource": "en-json", "key": "hello"}],
        }
    ]
    project["screenshots_enabled"] = False
    project["stub_map_lost"] = [{"name": "Home", "key": "hello"}]
    strings = project["resources"][0]["strings"]
    strings += [
        {"key": "open", "source": "Open", "context": "verb"},
        {"key": "open", "source": "Open", "context": "adjective"},
    ]
    state["limits"] = {"image_bytes": 100}
    state["image_formats"] = ["PNG"]
    return state


def test_screenshot_fields_are_accepted() -> None:
    assert stubstate.validate(_screenshot_state()) == []


@pytest.mark.parametrize(
    "path, value, field",
    [
        (f"{PROJECT}.screenshots_enabled", "no", f"{PROJECT}.screenshots_enabled"),
        (f"{PROJECT}.screenshots[0].id", None, f"{PROJECT}.screenshots[0].id"),
        (f"{PROJECT}.screenshots[0].name", 1, f"{PROJECT}.screenshots[0].name"),
        (f"{PROJECT}.screenshots[0].bytes", "67", f"{PROJECT}.screenshots[0].bytes"),
        (
            f"{PROJECT}.screenshots[0].maps[0].key",
            None,
            f"{PROJECT}.screenshots[0].maps[0].key",
        ),
        (
            f"{PROJECT}.stub_map_lost[0].name",
            None,
            f"{PROJECT}.stub_map_lost[0].name",
        ),
        (f"{PROJECT}.stub_map_lost", {}, f"{PROJECT}.stub_map_lost"),
        (
            f"{STRINGS}[1].context",
            1,
            f"{STRINGS}[1].context",
        ),
        (f"{STRINGS}[0].pluralized", "yes", f"{STRINGS}[0].pluralized"),
        ("limits.image_bytes", "100", "limits.image_bytes"),
        ("image_formats", "PNG", "image_formats"),
        ("image_formats[0]", 1, "image_formats[0]"),
    ],
)
def test_a_bad_screenshot_field_names_the_field(
    path: str, value: Any, field: str
) -> None:
    assert _fields(stubstate.set_path(_screenshot_state(), path, value)) == [field]


def test_two_screenshots_may_not_share_an_id() -> None:
    state = _screenshot_state()
    shots = state["organizations"][0]["projects"][0]["screenshots"]
    shots.append({**shots[0], "name": "Other"})
    assert _fields(state) == [f"{PROJECT}.screenshots[1].id"]


def test_two_strings_may_share_a_key_only_with_different_contexts() -> None:
    state = _screenshot_state()
    strings = state["organizations"][0]["projects"][0]["resources"][0]["strings"]
    strings[-1]["context"] = "verb"
    assert _fields(state) == [f"{STRINGS}[2].key"]
    strings.append({"key": "hello", "source": "Hello again"})
    # No context is the context "".
    assert _fields(state) == [f"{STRINGS}[2].key", f"{STRINGS}[3].key"]


def test_a_string_may_carry_instructions_and_a_limit_or_a_null_limit() -> None:
    state = _state()
    strings = state["organizations"][0]["projects"][0]["resources"][0]["strings"]
    strings[0].update({"instructions": "A greeting", "character_limit": 20})
    strings.append({"key": "bye", "source": "Bye", "character_limit": None})
    assert stubstate.validate(state) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [("instructions", 5), ("character_limit", "20"), ("character_limit", True)],
)
def test_bad_instructions_or_limit_names_the_field(field: str, value: Any) -> None:
    state = stubstate.set_path(_state(), f"{STRINGS}[0].{field}", value)
    assert _fields(state) == [f"{STRINGS}[0].{field}"]
