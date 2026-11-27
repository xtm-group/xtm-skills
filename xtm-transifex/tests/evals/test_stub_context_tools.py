"""Tests for the string instructions tool of the stub server, over stdio."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest
from evals.stubs import registry, transifex_context
from evals.stubs.transifex_context import MAX_INSTRUCTIONS_CHARS
from locale_entries import MAX_LIMIT
from test_stub_project_tools import ProjectStub, _error
from test_stub_server import ONE_PROJECT

from evals import stubstate, writes

TOOL = "set_string_context"
NOTE = "Shown under the sign-up form"
LIMIT = 4242
SOURCE = "Create your account today"
PREVIEW_KEYS = {"status", "resource", "strings", "rejected", "counts", "next_step"}
PREVIEW_KEYS_GATED = PREVIEW_KEYS | {"confirmation_id", "expires_at"}
ERROR_KEYS = {"category", "operation", "field", "retryable", "message", "next_step"}
# The hosted tool's description and input schema as its server lists them, read
# from the tool's definition with the server's own schema generation.
HOSTED_TOOL = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "evals"
    / "set-string-context-tool.json"
)


def _strings(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The strings of the one resource."""
    found: List[Dict[str, Any]] = state["organizations"][0]["projects"][0]["resources"][
        0
    ]["strings"]
    return found


def _state() -> Dict[str, Any]:
    state: Dict[str, Any] = json.loads(ONE_PROJECT.read_text(encoding="utf-8"))
    _strings(state)[:] = [
        {"key": "title", "source": SOURCE},
        {
            "key": "save",
            "source": "Save",
            "instructions": "Button label",
            "character_limit": 12,
        },
        {"key": "email", "source": "Email", "instructions": "", "character_limit": 0},
        {"key": "open", "source": "Open", "context": "verb"},
        {"key": "open", "source": "Open", "context": "adjective"},
    ]
    assert stubstate.validate(state) == []
    return state


@pytest.fixture
def client(tmp_path: Path) -> Iterator[ProjectStub]:
    stub = ProjectStub(tmp_path, _state())
    yield stub
    stub.close()


def _call(
    client: ProjectStub, strings: List[Dict[str, Any]], **extra: Any
) -> Tuple[bool, Any]:
    arguments = {
        "organization": "eval-org",
        "project": "eval-project",
        "resource": "en-json",
        "strings": strings,
        **extra,
    }
    return client.call_json(TOOL, arguments)


def _confirm(
    client: ProjectStub, strings: List[Dict[str, Any]], preview: Dict[str, Any]
) -> Tuple[bool, Any]:
    return _call(
        client, strings, confirm=True, confirmation_id=preview["confirmation_id"]
    )


def _string(
    client: ProjectStub, key: str, context: Optional[str] = None
) -> Dict[str, Any]:
    (found,) = [
        s
        for s in _strings(client.read_state())
        if s["key"] == key and (context is None or s.get("context", "") == context)
    ]
    return found


def _holds_no_value(body: Any) -> None:
    text = json.dumps(body)
    assert NOTE not in text and SOURCE not in text and str(LIMIT) not in text


def _assert_conflict(client: ProjectStub, reply: Tuple[bool, Any]) -> None:
    error = _error(reply)
    assert (error["category"], error["retryable"]) == ("conflict", False)
    assert error["message"] == "Transifex changed since the preview."
    assert "without confirm" in error["next_step"]


def _counts(
    instructions: Tuple[int, int, int], limit: Tuple[int, int, int], **rest: int
) -> Dict[str, Any]:
    """The counts of (set, replace, unchanged) per field."""
    outcomes = ("set", "replace", "unchanged")
    return {
        "instructions": dict(zip(outcomes, instructions)),
        "character_limit": dict(zip(outcomes, limit)),
        **{name: rest.get(name, 0) for name in ("not_found", "rejected", "failed")},
    }


def test_the_tool_is_a_gated_write() -> None:
    assert writes.write_tools()[TOOL] is True


def test_the_tool_advertises_the_hosted_tools_description_and_input_schema() -> None:
    reg = registry.Registry()
    transifex_context.install(reg)
    (tool,) = [tool for tool in reg.tools() if tool.name == TOOL]
    hosted = json.loads(HOSTED_TOOL.read_text(encoding="utf-8"))
    assert (tool.description, tool.input_schema) == (
        hosted["description"],
        hosted["inputSchema"],
    )


# The unconfirmed call


def test_a_preview_reports_each_field_and_changes_only_the_confirmations(
    client: ProjectStub,
) -> None:
    before = client.read_state()
    is_error, body = _call(
        client,
        [
            {"key": "title", "instructions": NOTE, "character_limit": LIMIT},
            {"key": "title", "context": "noun", "character_limit": LIMIT},
            {"key": "save", "instructions": NOTE, "character_limit": LIMIT},
            {"key": "email", "instructions": NOTE, "character_limit": LIMIT},
            {"key": "gone", "instructions": NOTE},
        ],
    )
    assert is_error is False
    assert set(body) == PREVIEW_KEYS_GATED
    assert (body["status"], body["resource"], body["rejected"]) == (
        "confirmation_required",
        "en-json",
        [],
    )
    # Sorted by key then context; an empty note and a limit of 0 are set, and
    # the current value of a field to replace comes with it.
    assert body["strings"] == [
        {"key": "email", "instructions": "set", "character_limit": "set"},
        {"key": "gone", "outcome": "not_found"},
        {
            "key": "save",
            "instructions": "replace",
            "character_limit": "replace",
            "current_instructions": "Button label",
            "current_character_limit": 12,
        },
        {"key": "title", "instructions": "set", "character_limit": "set"},
        {"key": "title", "context": "noun", "outcome": "not_found"},
    ]
    assert body["counts"] == _counts((2, 1, 0), (2, 1, 0), not_found=2)
    assert SOURCE not in json.dumps(body)
    after = client.read_state()
    entries = after.pop("confirmations")
    assert after == before
    assert [(e["tool"], e["created"]) for e in entries] == [(TOOL, None)]


def test_a_value_the_string_holds_is_unchanged_and_nothing_to_set(
    client: ProjectStub,
) -> None:
    before = client.state.read_bytes()
    is_error, body = _call(
        client,
        [
            {"key": "save", "instructions": "Button label", "character_limit": 12},
            {"key": "gone", "character_limit": 9},
        ],
    )
    assert is_error is False
    assert set(body) == PREVIEW_KEYS
    assert body["status"] == "nothing_to_set"
    assert body["strings"][1] == {
        "key": "save",
        "instructions": "unchanged",
        "character_limit": "unchanged",
    }
    assert body["counts"] == _counts((0, 0, 1), (0, 0, 1), not_found=1)
    assert client.state.read_bytes() == before


def test_the_current_instructions_of_a_field_to_replace_are_cut_at_200_characters(
    client: ProjectStub,
) -> None:
    client.patch_state(lambda state: _strings(state)[1].update(instructions="x" * 201))
    body = _call(client, [{"key": "save", "instructions": NOTE}])[1]
    (shown,) = body["strings"]
    assert shown["current_instructions"] == "x" * 200 + "…"
    assert "current_character_limit" not in shown


def test_the_largest_note_and_limit_are_accepted(client: ProjectStub) -> None:
    item = {
        "key": "title",
        "instructions": "x" * MAX_INSTRUCTIONS_CHARS,
        "character_limit": MAX_LIMIT,
    }
    assert _call(client, [item])[1]["status"] == "confirmation_required"


@pytest.mark.parametrize(
    ("strings", "field", "named"),
    [
        ([{"key": "title", "character_limit": 0}], "character_limit", "title"),
        (
            [{"key": "title", "character_limit": MAX_LIMIT + 1}],
            "character_limit",
            "title",
        ),
        ([{"key": "title", "character_limit": True}], "character_limit", "title"),
        ([{"key": "title", "character_limit": 12.0}], "character_limit", "title"),
        ([{"key": "title", "instructions": " \n"}], "instructions", "title"),
        (
            [{"key": "title", "instructions": "x" * (MAX_INSTRUCTIONS_CHARS + 1)}],
            "instructions",
            "title",
        ),
        ([{"key": "title", "instructions": 5}], "instructions", "title"),
        ([{"key": "title", "context": 1, "instructions": NOTE}], "context", "title"),
        ([{"key": "title"}], "strings", "title"),
        ([{"key": "title", "instructions": None}], "strings", "title"),
        # the repeated pair is found before the later item's own error
        (
            [
                {"key": "title", "instructions": NOTE},
                {"key": "title", "context": None, "character_limit": 9},
                {"key": "save"},
            ],
            "key",
            "title",
        ),
        ([{"key": "", "instructions": NOTE}], "key", "strings[0]"),
        ([{"instructions": NOTE}], "key", "strings[0]"),
        (["title"], "strings", "strings[0]"),
        ([], "strings", "150"),
        (
            [{"key": f"k{n}", "instructions": NOTE} for n in range(151)],
            "strings",
            "150",
        ),
    ],
)
def test_a_bad_item_is_a_validation_error_naming_its_key(
    client: ProjectStub, strings: List[Any], field: str, named: str
) -> None:
    before = client.state.read_bytes()
    error = _error(_call(client, strings))
    assert set(error) - {"key"} == ERROR_KEYS
    assert (error["category"], error["field"]) == ("validation", field)
    assert named in error["message"]
    assert error.get("key") == ("title" if named == "title" else None)
    assert client.state.read_bytes() == before


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"organization": "nope"}, "organization"),
        ({"project": "nope"}, "project"),
        ({"resource": "nope"}, "resource"),
        ({"resource": None}, "resource"),
    ],
)
def test_an_unknown_or_missing_place_is_an_error_naming_it(
    client: ProjectStub, change: Dict[str, Any], field: str
) -> None:
    before = client.state.read_bytes()
    error = _error(_call(client, [{"key": "title", "instructions": NOTE}], **change))
    assert error["field"] == field
    assert client.state.read_bytes() == before


def test_an_ambiguous_key_is_rejected_without_its_context_and_resolved_with_it(
    client: ProjectStub,
) -> None:
    body = _call(
        client,
        [{"key": "open", "instructions": NOTE}, {"key": "title", "instructions": NOTE}],
    )[1]
    assert body["strings"] == [{"key": "title", "instructions": "set"}]
    (rejected,) = body["rejected"]
    assert set(rejected) == {"key", "outcome", "error"}
    assert (rejected["key"], rejected["outcome"]) == ("open", "rejected")
    error = rejected["error"]
    assert (error["category"], error["field"], error["key"]) == (
        "validation",
        "key",
        "open",
    )
    assert body["counts"] == _counts((1, 0, 0), (0, 0, 0), rejected=1)

    body = _call(client, [{"key": "open", "context": "verb", "instructions": NOTE}])[1]
    assert body["strings"] == [
        {"key": "open", "context": "verb", "instructions": "set"}
    ]
    assert body["rejected"] == []


def test_a_later_item_naming_the_same_string_is_rejected_and_then_fails(
    client: ProjectStub,
) -> None:
    # without a context the key matches the string with none, so both name it;
    # the item with no context comes first whatever the order given
    strings: List[Dict[str, Any]] = [
        {"key": "title", "context": "", "instructions": NOTE},
        {"key": "title", "character_limit": LIMIT},
    ]
    preview = _call(client, strings)[1]
    assert preview["strings"] == [{"key": "title", "character_limit": "set"}]
    (rejected,) = preview["rejected"]
    assert (rejected["key"], rejected["context"]) == ("title", "")
    error = rejected["error"]
    assert (error["field"], error["key"], error["context"]) == ("key", "title", "")
    assert preview["counts"] == _counts((0, 0, 0), (1, 0, 0), rejected=1)

    body = _confirm(client, strings[::-1], preview)[1]
    first, second = body["strings"]
    assert first == {"key": "title", "character_limit": "set"}
    assert (second["context"], second["outcome"], second["error"]["field"]) == (
        "",
        "failed",
        "key",
    )
    assert "instructions" not in _string(client, "title")


# The confirmed call

TO_SET: List[Dict[str, Any]] = [
    {"key": "title", "instructions": NOTE, "character_limit": LIMIT},
    {"key": "save", "instructions": NOTE},
    {"key": "email", "character_limit": LIMIT},
]


def test_a_confirmed_call_writes_the_set_and_replace_fields_in_any_order(
    client: ProjectStub,
) -> None:
    preview = _call(client, TO_SET)[1]
    is_error, body = _confirm(client, TO_SET[::-1], preview)
    assert is_error is False
    assert set(body) == {"resource", "strings", "counts"}
    assert body["strings"] == [
        {"key": "email", "character_limit": "set"},
        {"key": "save", "instructions": "replace"},
        {"key": "title", "instructions": "set", "character_limit": "set"},
    ]
    assert body["counts"] == _counts((1, 1, 0), (2, 0, 0))
    _holds_no_value(body)
    assert _string(client, "title") == {
        "key": "title",
        "source": SOURCE,
        "instructions": NOTE,
        "character_limit": LIMIT,
    }
    assert _string(client, "save")["instructions"] == NOTE
    email = _string(client, "email")
    assert (email["instructions"], email["character_limit"]) == ("", LIMIT)


def test_a_confirmed_call_with_other_arguments_is_rejected_and_writes_nothing(
    client: ProjectStub,
) -> None:
    preview = _call(client, TO_SET)[1]
    before = client.state.read_bytes()
    changed = [{**TO_SET[0], "instructions": NOTE + "!"}, *TO_SET[1:]]
    error = _error(_confirm(client, changed, preview))
    assert (error["category"], error["field"]) == ("validation", "confirmation_id")
    assert client.state.read_bytes() == before


def test_a_confirmation_id_without_confirm_is_refused(client: ProjectStub) -> None:
    preview = _call(client, TO_SET)[1]
    before = client.state.read_bytes()
    reply = _call(client, TO_SET, confirmation_id=preview["confirmation_id"])
    assert _error(reply)["field"] == "confirm"
    assert client.state.read_bytes() == before


def test_without_edit_access_each_string_to_write_fails_naming_the_access(
    client: ProjectStub,
) -> None:
    preview = _call(client, TO_SET)[1]
    client.patch_state(
        lambda state: state["organizations"][0]["projects"][0].update(
            can_edit_strings=False
        )
    )
    before = client.state.read_bytes()
    body = _confirm(client, TO_SET, preview)[1]
    email, save, title = body["strings"]
    for failed in (email, save, title):
        assert failed["outcome"] == "failed"
        assert (failed["error"]["category"], failed["error"]["required_access"]) == (
            "permission",
            "project maintainer, team manager or organization administrator",
        )
    assert body["counts"] == _counts((0, 0, 0), (0, 0, 0), failed=3)
    assert client.state.read_bytes() == before


@pytest.mark.parametrize(
    ("at", "change"),
    [
        (0, {"instructions": "Set elsewhere"}),
        (1, {"character_limit": 99}),
        (1, {"character_limit": LIMIT}),
    ],
    ids=["set-after-the-preview", "replaced-value-changed", "value-now-held"],
)
def test_a_field_that_changed_since_the_preview_is_a_conflict_and_nothing_is_written(
    client: ProjectStub, at: int, change: Dict[str, Any]
) -> None:
    # title has none (to set), save holds 12 (to replace), email has none
    strings: List[Dict[str, Any]] = [
        {"key": "title", "instructions": NOTE},
        {"key": "save", "character_limit": LIMIT},
        {"key": "email", "instructions": NOTE},
    ]
    preview = _call(client, strings)[1]
    client.patch_state(lambda state: _strings(state)[at].update(change))
    before = client.state.read_bytes()
    _assert_conflict(client, _confirm(client, strings, preview))
    assert client.state.read_bytes() == before


@pytest.mark.parametrize(
    "change",
    [
        lambda strings: strings.append(
            {"key": "title", "source": "Title", "context": "heading"}
        ),
        lambda strings: strings.remove(next(s for s in strings if s["key"] == "title")),
    ],
    ids=["now-ambiguous", "now-removed"],
)
def test_a_key_resolved_otherwise_on_the_confirmed_call_is_a_conflict(
    client: ProjectStub, change: Callable[[List[Dict[str, Any]]], None]
) -> None:
    strings = [
        {"key": "title", "instructions": NOTE},
        {"key": "email", "instructions": NOTE},
    ]
    preview = _call(client, strings)[1]
    client.patch_state(lambda state: change(_strings(state)))
    before = client.state.read_bytes()
    _assert_conflict(client, _confirm(client, strings, preview))
    assert client.state.read_bytes() == before


def test_a_repeated_confirmed_call_is_a_conflict_and_writes_nothing(
    client: ProjectStub,
) -> None:
    preview = _call(client, TO_SET)[1]
    _confirm(client, TO_SET, preview)
    after_first = _strings(client.read_state())
    _assert_conflict(client, _confirm(client, TO_SET, preview))
    assert _strings(client.read_state()) == after_first
