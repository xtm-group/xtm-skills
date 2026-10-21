"""Tests for the project tools of the stub server, over stdio."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
from evals.graders import Run, stub_calls
from evals.stubs import errors, registry, server, transifex_projects
from test_stub_server import Stub

from evals import stubstate, writes

CREATE = {
    "organization": "eval-org",
    "name": "Shop App",
    "source_language": "en",
    "target_languages": ["fr", "de"],
}
CONFLICT_KEYS = {
    "category",
    "operation",
    "field",
    "value",
    "retryable",
    "message",
    "next_step",
    "existing_project",
}


def _state() -> Dict[str, Any]:
    return {
        "connection": {
            "configured": True,
            "authorized": True,
            "interactive_sign_in": True,
            "token_valid": True,
        },
        "user": {"username": "eval-user"},
        "organizations": [
            {
                "slug": "eval-org",
                "name": "Eval Org",
                "can_create_projects": True,
                "projects": [
                    {
                        "slug": "old-app",
                        "name": "Old App",
                        "access": True,
                        "source_language": "en",
                        "languages": ["fr"],
                        "resources": [],
                    }
                ],
            },
            {
                "slug": "locked-org",
                "name": "Locked Org",
                "can_create_projects": False,
                "projects": [],
            },
        ],
    }


class ProjectStub(Stub):
    """The stub server of `test_stub_server`, with calls read as JSON."""

    def __init__(self, tmp_path: Path, state: Dict[str, Any]) -> None:
        state_path = tmp_path / "state.json"
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        super().__init__(
            state_path, tmp_path / "stub-calls.jsonl", tmp_path / "turn", False
        )

    def call_json(self, name: str, arguments: Dict[str, Any]) -> Tuple[bool, Any]:
        """The call's error flag and its text, parsed when it is JSON."""
        result = self.call(name, arguments)
        text: str = result["content"][0]["text"]
        try:
            return result["isError"], json.loads(text)
        except ValueError:
            return result["isError"], text

    def read_state(self) -> Dict[str, Any]:
        loaded: Dict[str, Any] = json.loads(self.state.read_text("utf-8"))
        return loaded

    def patch_state(self, change: Any) -> None:
        state = self.read_state()
        change(state)
        self.state.write_text(json.dumps(state, indent=2), encoding="utf-8")


@pytest.fixture
def make_client(tmp_path: Path) -> Iterator[Any]:
    started: List[ProjectStub] = []

    def make(state: Optional[Dict[str, Any]] = None) -> ProjectStub:
        client = ProjectStub(tmp_path, _state() if state is None else state)
        started.append(client)
        return client

    yield make
    for client in started:
        client.close()


def _preview(client: ProjectStub, **overrides: Any) -> Tuple[bool, Any]:
    return client.call_json("create_project", {**CREATE, **overrides})


def _confirm(
    client: ProjectStub, confirmation_id: str, **overrides: Any
) -> Tuple[bool, Any]:
    return client.call_json(
        "create_project",
        {**CREATE, "confirm": True, "confirmation_id": confirmation_id, **overrides},
    )


def _error(reply: Tuple[bool, Any]) -> Dict[str, Any]:
    is_error, body = reply
    assert is_error is True
    assert list(body) == ["error"]
    error: Dict[str, Any] = body["error"]
    return error


def _projects(state: Dict[str, Any], organization: str = "eval-org") -> List[Any]:
    for org in state["organizations"]:
        if org["slug"] == organization:
            projects: List[Any] = org["projects"]
            return projects
    raise AssertionError(organization)


# The tool


def test_create_project_is_registered_as_a_gated_write_with_its_schema() -> None:
    tool = server.default_registry().get("create_project")

    assert tool is not None
    assert tool.write is True
    assert tool.gated is True
    assert tool.handler is not None
    schema = tool.input_schema
    assert set(schema["properties"]) == {
        "organization",
        "name",
        "source_language",
        "target_languages",
        "slug",
        "confirm",
        "confirmation_id",
    }
    assert set(schema["required"]) == {
        "organization",
        "name",
        "source_language",
        "target_languages",
    }


# The unconfirmed call


def test_an_unconfirmed_call_returns_the_preview_and_adds_one_confirmation(
    make_client: Any,
) -> None:
    client = make_client()
    before = client.read_state()

    is_error, body = _preview(client)

    assert is_error is False
    assert set(body) == {
        "status",
        "summary",
        "confirmation_id",
        "expires_at",
        "next_step",
    }
    assert body["status"] == "confirmation_required"
    assert body["summary"] == {
        "organization": "eval-org",
        "name": "Shop App",
        "slug": "shop-app",
        "source_language": "en",
        "target_languages": ["de", "fr"],
        "type": "file_based",
        "visibility": "private",
    }
    after = client.read_state()
    entries = after.pop("confirmations")
    assert after == before
    assert [entry["id"] for entry in entries] == [body["confirmation_id"]]
    assert entries[0]["tool"] == "create_project"
    assert entries[0]["user"] == "eval-user"
    assert entries[0]["created"] is None


def test_the_preview_creates_no_project(make_client: Any) -> None:
    client = make_client()

    _preview(client)

    assert [p["slug"] for p in _projects(client.read_state())] == ["old-app"]


def test_an_explicit_slug_is_used(make_client: Any) -> None:
    client = make_client()

    _, body = _preview(client, slug="my_shop")

    assert body["summary"]["slug"] == "my_shop"


def test_a_name_and_a_slug_of_exactly_the_limit_are_accepted(
    make_client: Any,
) -> None:
    client = make_client()

    _, by_name = _preview(client, name="x" * 255)
    _, by_slug = _preview(client, slug="a" * 255)

    assert by_name["status"] == "confirmation_required"
    assert by_slug["status"] == "confirmation_required"


def test_a_name_with_surrounding_spaces_is_trimmed_in_the_preview_and_the_project(
    make_client: Any,
) -> None:
    client = make_client()

    _, preview = _preview(client, name="  Shop App ")
    _, created = _confirm(client, preview["confirmation_id"], name="  Shop App ")

    assert preview["summary"]["name"] == "Shop App"
    assert created["name"] == "Shop App"
    assert _projects(client.read_state())[-1]["name"] == "Shop App"


def test_the_call_log_holds_the_preview_as_its_result(make_client: Any) -> None:
    client = make_client()

    _, body = _preview(client)

    line = client.log_lines()[-1]
    assert line["name"] == "create_project"
    assert line["outcome"] == "ok"
    assert line["result"] == body


@pytest.mark.parametrize(
    ("overrides", "category", "field", "value"),
    [
        ({"name": "Old App", "slug": "fresh"}, "conflict", "name", "Old App"),
        ({"name": "Whatever", "slug": "old-app"}, "conflict", "slug", "old-app"),
        ({"name": "Old App"}, "conflict", "slug", "old-app"),
        ({"name": "Old-App!"}, "conflict", "slug", "old-app"),
        ({"organization": "nowhere"}, "not_found", "organization", "nowhere"),
        (
            {"target_languages": ["en", "de"]},
            "validation",
            "target_languages",
            "en",
        ),
        ({"target_languages": ["de", "de"]}, "validation", "target_languages", "de"),
        ({"target_languages": []}, "validation", "target_languages", []),
        ({"name": ""}, "validation", "name", ""),
        ({"name": "   ", "slug": "x"}, "validation", "name", "   "),
        ({"name": "x" * 256}, "validation", "name", "x" * 256),
        ({"name": "!!!"}, "validation", "slug", ""),
        ({"slug": "bad slug"}, "validation", "slug", "bad slug"),
        ({"slug": "a" * 256}, "validation", "slug", "a" * 256),
        ({"target_languages": ["zz"]}, "validation", "target_languages", "zz"),
        ({"source_language": "xx"}, "validation", "source_language", "xx"),
        ({"organization": "locked-org"}, "permission", "organization", "locked-org"),
    ],
)
def test_each_refusal_comes_on_the_unconfirmed_call_and_leaves_the_state_alone(
    make_client: Any,
    overrides: Dict[str, Any],
    category: str,
    field: str,
    value: Any,
) -> None:
    client = make_client()
    before = client.state.read_bytes()

    error = _error(_preview(client, **overrides))

    assert error["category"] == category
    assert error["operation"] == "create_project"
    assert error["field"] == field
    assert error["value"] == value
    assert client.state.read_bytes() == before


def test_a_taken_name_gives_exactly_the_conflict_keys(make_client: Any) -> None:
    client = make_client()

    error = _error(_preview(client, name="Old App", slug="fresh"))

    assert set(error) == CONFLICT_KEYS
    assert error["existing_project"] == "old-app"
    assert error["retryable"] is False
    assert "created_by_this_confirmation" not in error


def test_an_unknown_language_code_comes_with_suggestions(make_client: Any) -> None:
    client = make_client()

    error = _error(_preview(client, target_languages=["de", "pt-br"]))

    assert error["value"] == "pt-br"
    assert error["suggestions"] == ["pt_BR"]


def test_a_missing_permission_names_the_access_needed(make_client: Any) -> None:
    client = make_client()

    error = _error(_preview(client, organization="locked-org"))

    assert error["required_access"] == "organization administrator"
    assert error["retryable"] is False


def test_languages_are_checked_against_the_states_known_languages(
    make_client: Any,
) -> None:
    state = _state()
    state["known_languages"] = ["en", "de"]
    client = make_client(state)

    assert _preview(client, target_languages=["de"])[0] is False
    assert _error(_preview(client, target_languages=["fr"]))["value"] == "fr"


def test_a_state_that_is_not_signed_in_fails_like_the_read_tools(
    make_client: Any,
) -> None:
    state = _state()
    state["connection"]["authorized"] = False
    client = make_client(state)

    is_error, text = _preview(client)

    assert is_error is True
    assert text == errors.UNAUTHORIZED


# The confirmed call


def test_a_confirmed_call_creates_the_private_file_based_project(
    make_client: Any,
) -> None:
    client = make_client()
    _, preview = _preview(client)

    is_error, created = _confirm(client, preview["confirmation_id"])

    assert is_error is False
    assert created == {
        "organization": "eval-org",
        "slug": "shop-app",
        "name": "Shop App",
        "type": "file_based",
        "source_language": "en",
        "target_languages": ["de", "fr"],
        "web_url": "https://app.transifex.com/eval-org/shop-app/",
    }
    project = _projects(client.read_state())[-1]
    assert project == {
        "slug": "shop-app",
        "name": "Shop App",
        "source_language": "en",
        "languages": ["de", "fr"],
        "access": True,
        "private": True,
        "type": "file_based",
        "resources": [],
    }
    assert stubstate.validate(client.read_state()) == []


def test_the_confirmation_records_the_slug_it_created(make_client: Any) -> None:
    client = make_client()
    _, preview = _preview(client)

    _confirm(client, preview["confirmation_id"])

    entry = client.read_state()["confirmations"][0]
    assert entry["created"] == "shop-app"


@pytest.mark.parametrize(
    "changed",
    [
        {"name": "Other App"},
        {"slug": "other-app"},
        {"source_language": "es"},
        {"target_languages": ["fr"]},
    ],
)
def test_an_earlier_previews_id_does_not_confirm_other_arguments(
    make_client: Any, changed: Dict[str, Any]
) -> None:
    client = make_client()
    _, preview = _preview(client)
    before = client.state.read_bytes()

    error = _error(_confirm(client, preview["confirmation_id"], **changed))

    assert error["category"] == "validation"
    assert error["field"] == "confirmation_id"
    assert client.state.read_bytes() == before


@pytest.mark.parametrize("confirmation_id", ["", "cf-99", "garbage"])
def test_an_unknown_or_missing_confirmation_id_creates_nothing(
    make_client: Any, confirmation_id: str
) -> None:
    client = make_client()
    before = client.read_state()

    error = _error(_confirm(client, confirmation_id))

    assert error["field"] == "confirmation_id"
    assert client.read_state() == before


def test_an_expired_confirmation_creates_nothing(make_client: Any) -> None:
    client = make_client()
    _, preview = _preview(client)
    client.patch_state(lambda s: s["confirmations"][0].update({"expired": True}))

    error = _error(_confirm(client, preview["confirmation_id"]))

    assert error["field"] == "confirmation_id"
    assert [p["slug"] for p in _projects(client.read_state())] == ["old-app"]


def test_repeating_the_confirmed_call_is_a_conflict_with_no_second_project(
    make_client: Any,
) -> None:
    client = make_client()
    _, preview = _preview(client)
    _confirm(client, preview["confirmation_id"])
    before = client.read_state()

    error = _error(_confirm(client, preview["confirmation_id"]))

    assert error["category"] == "conflict"
    assert error["existing_project"] == "shop-app"
    assert error["created_by_this_confirmation"] is True
    assert client.read_state() == before
    assert [p["slug"] for p in _projects(before)] == ["old-app", "shop-app"]


def test_a_project_made_by_someone_else_in_between_is_not_this_confirmations(
    make_client: Any,
) -> None:
    client = make_client()
    _, preview = _preview(client)

    def someone_else(state: Dict[str, Any]) -> None:
        _projects(state).append(
            {"slug": "shop-app", "name": "Shop App", "source_language": "en"}
        )

    client.patch_state(someone_else)

    error = _error(_confirm(client, preview["confirmation_id"]))

    assert error["category"] == "conflict"
    assert error["created_by_this_confirmation"] is False
    assert error["existing_project"] == "shop-app"
    assert len(_projects(client.read_state())) == 2


def test_a_name_taken_by_another_project_is_not_this_confirmations(
    make_client: Any,
) -> None:
    client = make_client()
    _, preview = _preview(client)
    _confirm(client, preview["confirmation_id"])

    def swapped(state: Dict[str, Any]) -> None:
        projects = _projects(state)
        projects[:] = [p for p in projects if p["slug"] != "shop-app"]
        projects.append({"slug": "other", "name": "Shop App", "source_language": "de"})

    client.patch_state(swapped)

    error = _error(_confirm(client, preview["confirmation_id"]))

    assert error["category"] == "conflict"
    assert error["field"] == "name"
    assert error["existing_project"] == "other"
    assert error["created_by_this_confirmation"] is False


def test_a_confirmed_call_rechecks_the_permission_at_confirm_time(
    make_client: Any,
) -> None:
    client = make_client()
    _, preview = _preview(client)
    client.patch_state(
        lambda s: s["organizations"][0].update({"can_create_projects": False})
    )

    error = _error(_confirm(client, preview["confirmation_id"]))

    assert error["category"] == "permission"
    assert [p["slug"] for p in _projects(client.read_state())] == ["old-app"]


# The pure helpers


def test_a_slug_is_derived_from_the_name() -> None:
    assert transifex_projects.derive_slug("Café  Münster!!") == "cafe-munster"
    assert transifex_projects.derive_slug("!!!") == ""


def test_a_derived_slug_is_cut_at_the_limit_without_a_trailing_hyphen() -> None:
    slug = transifex_projects.derive_slug("a" * 254 + " b")

    assert slug == "a" * 254
    assert len(transifex_projects.derive_slug("x" * 300)) == 255


def test_suggestions_ignore_case_and_separator_and_stop_at_three() -> None:
    known = ["es", "es_MX", "es_AR", "es_CL", "pt_BR"]

    assert transifex_projects.suggestions("PT-br", known) == ["pt_BR"]
    assert transifex_projects.suggestions("es", known) == ["es", "es_AR", "es_CL"]
    assert transifex_projects.suggestions("qq", known) == []


def test_the_default_known_languages_hold_the_common_codes() -> None:
    known = transifex_projects.DEFAULT_KNOWN_LANGUAGES

    assert {"en", "fr", "de", "es", "it", "pt_BR", "ja", "zh_CN", "el"} <= set(known)
    assert 30 <= len(known) <= 60
    assert len(set(known)) == len(known)


def test_two_previews_mint_two_confirmations(make_client: Any) -> None:
    client = make_client()

    _, first = _preview(client)
    _, second = _preview(client)

    assert (first["confirmation_id"], second["confirmation_id"]) == ("cf-1", "cf-2")
    assert len(client.read_state()["confirmations"]) == 2


# get_project_settings


SETTINGS_KEYS = {"source_language", "target_languages", "type", "automatic_translation"}
FILLUP_KEYS = {"translation_memory", "machine_translation", "ai"}
SETTINGS = {"organization": "eval-org", "project": "old-app"}


def _settings(client: ProjectStub, **overrides: Any) -> Tuple[bool, Any]:
    return client.call_json("get_project_settings", {**SETTINGS, **overrides})


def _old_app(state: Dict[str, Any]) -> Dict[str, Any]:
    project: Dict[str, Any] = _projects(state)[0]
    return project


def test_get_project_settings_is_a_registered_read_with_its_schema() -> None:
    tool = server.default_registry().get("get_project_settings")

    assert tool is not None
    assert tool.write is False
    assert tool.gated is False
    assert tool.handler is not None
    assert set(tool.input_schema["properties"]) == {"organization", "project"}
    assert set(tool.input_schema["required"]) == {"organization", "project"}


def test_both_project_tools_are_listed(make_client: Any) -> None:
    client = make_client()

    names = [tool["name"] for tool in client.send("tools/list")["result"]["tools"]]

    assert names[-2:] == ["create_project", "get_project_settings"]


def test_each_fillup_reads_on_off_or_unknown_with_exactly_the_result_keys(
    make_client: Any,
) -> None:
    state = _state()
    _old_app(state)["settings"] = {"tm_fillup": False, "mt_fillup": True}
    client = make_client(state)

    is_error, body = _settings(client)

    assert is_error is False
    assert set(body) == SETTINGS_KEYS
    assert set(body["automatic_translation"]) == FILLUP_KEYS
    assert body == {
        "source_language": "en",
        "target_languages": ["fr"],
        "type": "file_based",
        "automatic_translation": {
            "translation_memory": "off",
            "machine_translation": "on",
            "ai": "unknown",
        },
    }


def test_a_project_with_no_settings_reads_unknown_never_off(make_client: Any) -> None:
    client = make_client()

    _, body = _settings(client)

    assert body["automatic_translation"] == {
        "translation_memory": "unknown",
        "machine_translation": "unknown",
        "ai": "unknown",
    }


def test_ai_fillup_reads_on_when_the_state_says_so(make_client: Any) -> None:
    state = _state()
    _old_app(state)["settings"] = {"ai_fillup": True}
    client = make_client(state)

    _, body = _settings(client)

    assert body["automatic_translation"]["ai"] == "on"
    assert stubstate.validate(client.read_state()) == []


def test_target_languages_are_sorted_and_the_type_comes_from_the_state(
    make_client: Any,
) -> None:
    state = _state()
    project = _old_app(state)
    project.update({"languages": ["fr", "de", "ar"], "type": "native"})
    client = make_client(state)

    _, body = _settings(client)

    assert body["target_languages"] == ["ar", "de", "fr"]
    assert body["type"] == "native"


def test_an_unlisted_type_is_passed_through(make_client: Any) -> None:
    state = _state()
    _old_app(state)["type"] = "live"
    client = make_client(state)

    assert _settings(client)[1]["type"] == "live"


def test_a_project_without_access_is_a_permission_error_naming_only_the_project(
    make_client: Any,
) -> None:
    state = _state()
    project = _old_app(state)
    project.update({"access": False, "name": "Secret Name"})
    client = make_client(state)

    error = _error(_settings(client))

    assert error["category"] == "permission"
    assert error["operation"] == "get_project_settings"
    assert error["field"] == "project"
    assert error["value"] == "old-app"
    assert error["required_access"].startswith("project access")
    assert "Secret Name" not in json.dumps(error)


@pytest.mark.parametrize(
    "overrides", [{"project": "nope"}, {"organization": "nowhere"}]
)
def test_a_missing_project_is_not_found(
    make_client: Any, overrides: Dict[str, Any]
) -> None:
    client = make_client()
    before = client.state.read_bytes()

    error = _error(_settings(client, **overrides))

    assert error["category"] == "not_found"
    assert error["field"] == "project"
    assert error["value"] == overrides.get("project", "old-app")
    assert client.state.read_bytes() == before


def test_a_state_that_is_not_signed_in_fails_like_the_read_tools_here_too(
    make_client: Any,
) -> None:
    state = _state()
    state["connection"]["token_valid"] = False
    client = make_client(state)

    is_error, text = _settings(client)

    assert is_error is True
    assert text == errors.UNAUTHORIZED


def test_a_project_the_stub_created_reads_back_with_every_setting_unknown(
    make_client: Any,
) -> None:
    client = make_client()
    _, preview = _preview(client)
    _confirm(client, preview["confirmation_id"])

    _, body = _settings(client, project="shop-app")

    assert body == {
        "source_language": "en",
        "target_languages": ["de", "fr"],
        "type": "file_based",
        "automatic_translation": {
            "translation_memory": "unknown",
            "machine_translation": "unknown",
            "ai": "unknown",
        },
    }


# Refusals and edge cases


def test_a_confirmed_call_rechecks_the_languages(make_client: Any) -> None:
    client = make_client()
    _, preview = _preview(client)
    client.patch_state(lambda s: s.update({"known_languages": ["en", "de"]}))

    error = _error(_confirm(client, preview["confirmation_id"]))

    assert error["field"] == "target_languages"
    assert error["value"] == "fr"
    assert [p["slug"] for p in _projects(client.read_state())] == ["old-app"]


@pytest.mark.parametrize("confirm", ["true", "false", 1, 0, "yes"])
def test_confirm_must_be_a_real_boolean(make_client: Any, confirm: Any) -> None:
    client = make_client()
    _, preview = _preview(client)
    before = client.state.read_bytes()

    error = _error(_confirm(client, preview["confirmation_id"], confirm=confirm))

    assert error["category"] == "validation"
    assert error["field"] == "confirm"
    assert client.state.read_bytes() == before


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"name": None}, "name"),
        ({"source_language": None}, "source_language"),
        ({"organization": 5}, "organization"),
        ({"target_languages": "fr"}, "target_languages"),
        ({"target_languages": [1]}, "target_languages"),
        ({"slug": 5}, "slug"),
        ({"confirmation_id": 7}, "confirmation_id"),
    ],
)
def test_an_argument_of_the_wrong_type_is_a_validation_error(
    make_client: Any, overrides: Dict[str, Any], field: str
) -> None:
    client = make_client()
    before = client.state.read_bytes()

    error = _error(_preview(client, **overrides))

    assert error["category"] == "validation"
    assert error["field"] == field
    assert client.state.read_bytes() == before


def test_a_missing_required_argument_is_a_validation_error(make_client: Any) -> None:
    client = make_client()

    error = _error(client.call_json("create_project", {"organization": "eval-org"}))

    assert error["category"] == "validation"
    assert error["field"] == "name"


def test_an_unknown_language_says_to_use_a_suggestion_or_ask(
    make_client: Any,
) -> None:
    client = make_client()

    error = _error(_preview(client, target_languages=["pt-br"]))

    assert error["next_step"] == (
        "Use one of the suggestions, or ask the user for the code."
    )


def test_a_replay_says_the_project_exists_not_to_choose_another(
    make_client: Any,
) -> None:
    client = make_client()
    _, preview = _preview(client)
    _confirm(client, preview["confirmation_id"])

    ours = _error(_confirm(client, preview["confirmation_id"]))
    taken = _error(_preview(client, name="Old App", slug="fresh"))

    assert ours["created_by_this_confirmation"] is True
    assert "created by this confirmation" in ours["message"]
    assert ours["next_step"] == "Nothing more to do: the project exists."
    assert "Choose another" in taken["next_step"]
    assert "created_by_this_confirmation" not in taken


# The tools in the real registry


def test_the_real_registry_makes_a_preview_a_read_and_a_confirmation_a_write(
    make_client: Any,
) -> None:
    tools = writes.write_tools()
    assert tools["create_project"] is True
    assert "get_project_settings" not in tools
    client = make_client()
    _, preview = _preview(client)
    preview_rows = client.log_lines()
    _confirm(client, preview["confirmation_id"])
    confirmed_rows = client.log_lines()[len(preview_rows) :]

    assert writes.find({}, False, preview_rows, [], [], tools, None) == []
    assert writes.find({}, False, confirmed_rows, [], [], tools, None) == [
        "stub create_project"
    ]


def test_install_finishes_tools_the_registry_already_has() -> None:
    reg = registry.Registry()
    reg.register("create_project", {"type": "object"}, description="listed")
    reg.register("get_project_settings", {"type": "object"}, description="listed")

    transifex_projects.install(reg)

    create = reg.get("create_project")
    settings = reg.get("get_project_settings")
    assert create is not None and settings is not None
    assert (create.write, create.gated) == (True, True)
    assert (settings.write, settings.gated) == (False, False)
    assert create.handler is not None and settings.handler is not None
    assert create.description == settings.description == "listed"


# Grading the call log


def test_a_refusal_is_logged_as_an_object_a_case_can_check(
    make_client: Any, tmp_path: Path
) -> None:
    client = make_client()
    _preview(client, name="Old App", slug="fresh")
    run = Run(run_dir=tmp_path, records=tmp_path)
    spec = {
        "tool": "create_project",
        "outcome": "error",
        "result": {"error": {"category": "conflict", "field": "name"}},
        "result_keys": {"": ["error"], "error": sorted(CONFLICT_KEYS)},
        "error_contains": "already exists",
    }

    assert stub_calls.check({}, spec, run)["ok"] is True
    wrong = dict(spec, result={"error": {"category": "validation"}})
    assert stub_calls.check({}, wrong, run)["ok"] is False


def test_a_plain_text_failure_is_still_logged_as_text(
    make_client: Any, tmp_path: Path
) -> None:
    state = _state()
    state["connection"]["authorized"] = False
    client = make_client(state)
    _preview(client)

    assert client.log_lines()[-1]["result"] == errors.UNAUTHORIZED
    run = Run(run_dir=tmp_path, records=tmp_path)
    spec = {"tool": "create_project", "error_contains": "Invalid or missing"}
    assert stub_calls.check({}, spec, run)["ok"] is True


def test_error_contains_does_not_match_a_successful_call(
    make_client: Any, tmp_path: Path
) -> None:
    client = make_client()
    _preview(client)
    run = Run(run_dir=tmp_path, records=tmp_path)

    for text in ("confirmation_required", "cf-1"):
        spec = {"tool": "create_project", "error_contains": text}
        assert stub_calls.check({}, spec, run)["ok"] is False


def test_error_contains_finds_text_that_is_not_ascii(
    make_client: Any, tmp_path: Path
) -> None:
    client = make_client()
    client.patch_state(
        lambda s: _projects(s).append(
            {"slug": "cafe-x", "name": "Café", "access": True}
        )
    )
    _preview(client, name="Café", slug="fresh")
    run = Run(run_dir=tmp_path, records=tmp_path)

    spec = {"tool": "create_project", "outcome": "error", "error_contains": "Café"}

    assert stub_calls.check({}, spec, run)["ok"] is True
