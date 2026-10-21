"""Tests for the stub confirmation gate."""

from __future__ import annotations

import copy
import json
from typing import Any, Dict, Optional

import pytest
from evals.stubs import errors, gate

ARGS = {
    "organization": "eval-org",
    "name": "Shop App",
    "slug": "shop-app",
    "source_language": "en",
    "target_languages": ["fr", "de"],
}


def _state() -> Dict[str, Any]:
    return {"user": {"username": "eval-user"}, "organizations": []}


def _verify(
    state: Dict[str, Any],
    confirmation_id: str,
    *,
    tool: str = "create_project",
    args: Optional[Dict[str, Any]] = None,
    user: str = "eval-user",
) -> Dict[str, Any]:
    return gate.verify(
        state, confirmation_id, tool, ARGS if args is None else args, user
    )


def _rejection(state: Dict[str, Any], confirmation_id: str, **kwargs: Any) -> Any:
    with pytest.raises(errors.ToolError) as caught:
        _verify(state, confirmation_id, **kwargs)
    return json.loads(str(caught.value))["error"]


def test_mint_appends_one_entry_and_returns_its_id_and_a_fixed_expiry() -> None:
    state = _state()

    first, expires_at = gate.mint(state, "create_project", ARGS, "eval-user", 2)
    second, again = gate.mint(state, "create_project", ARGS, "eval-user", 3)

    assert (first, second) == ("cf-1", "cf-2")
    assert expires_at == again == gate.EXPIRES_AT
    assert state["confirmations"][0] == {
        "id": "cf-1",
        "tool": "create_project",
        "user": "eval-user",
        "args": gate.canonical_args(ARGS),
        "turn": 2,
        "expired": False,
        "created": None,
    }
    assert len(state["confirmations"]) == 2


def test_mint_changes_nothing_but_the_confirmations() -> None:
    state = _state()
    before = copy.deepcopy(state)

    gate.mint(state, "create_project", ARGS, "eval-user", 0)

    state.pop("confirmations")
    assert state == before


def test_verify_accepts_the_minted_id_and_returns_its_entry() -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)

    entry = _verify(state, confirmation_id)

    assert entry is state["confirmations"][0]


def test_reordered_and_repeated_targets_are_accepted() -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)
    reordered = dict(ARGS, target_languages=["de", "fr", "de"])

    assert _verify(state, confirmation_id, args=reordered)["id"] == confirmation_id


@pytest.mark.parametrize(
    "unknown", ["", "cf-9", "garbage", "CF-1"], ids=["empty", "absent", "junk", "case"]
)
def test_an_unknown_id_is_a_validation_error_naming_confirmation_id(
    unknown: str,
) -> None:
    state = _state()
    gate.mint(state, "create_project", ARGS, "eval-user", 0)

    error = _rejection(state, unknown)

    assert error["category"] == "validation"
    assert error["field"] == "confirmation_id"
    assert error["operation"] == "create_project"
    assert error["next_step"]


def test_a_state_with_no_confirmations_rejects_every_id() -> None:
    assert _rejection(_state(), "cf-1")["field"] == "confirmation_id"


def test_an_id_for_another_tool_is_rejected() -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "upload_strings", ARGS, "eval-user", 0)

    assert _rejection(state, confirmation_id)["field"] == "confirmation_id"


def test_an_id_minted_for_another_user_is_rejected() -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "someone-else", 0)

    assert _rejection(state, confirmation_id)["field"] == "confirmation_id"


def test_an_expired_id_is_rejected() -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)
    state["confirmations"][0]["expired"] = True

    assert _rejection(state, confirmation_id)["field"] == "confirmation_id"


@pytest.mark.parametrize(
    "changed",
    [
        {"name": "Other App"},
        {"slug": "other"},
        {"source_language": "es"},
        {"target_languages": ["fr"]},
        {"organization": "other-org"},
    ],
)
def test_changed_arguments_are_rejected(changed: Dict[str, Any]) -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)

    error = _rejection(state, confirmation_id, args=dict(ARGS, **changed))

    assert error["field"] == "confirmation_id"


def test_a_rejection_changes_nothing() -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)
    before = copy.deepcopy(state)

    _rejection(state, confirmation_id, args=dict(ARGS, name="Other App"))

    assert state == before


def test_record_created_marks_the_confirmation_with_what_it_created() -> None:
    state = _state()
    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)

    gate.record_created(state, confirmation_id, "shop-app")

    assert state["confirmations"][0]["created"] == "shop-app"


def test_record_created_for_an_unknown_id_raises_lookup_error() -> None:
    with pytest.raises(LookupError):
        gate.record_created(_state(), "cf-1", "shop-app")


def test_an_id_that_is_not_a_cf_number_does_not_count_when_minting() -> None:
    state = _state()
    state["confirmations"] = [
        {"id": "x-7"},
        {"id": "cf-abc"},
        {"id": "cf-²"},
        {"id": None},
    ]

    confirmation_id, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)

    assert confirmation_id == "cf-1"


def test_canonical_args_sort_and_deduplicate_lists_of_strings_only() -> None:
    canonical = gate.canonical_args(
        {"targets": ["b", "a", "b"], "order": [3, 1], "name": "x"}
    )

    assert canonical == {"targets": ["a", "b"], "order": [3, 1], "name": "x"}


def test_an_id_is_never_reused_after_an_entry_is_removed() -> None:
    state = _state()
    first, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)
    second, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)
    state["confirmations"].pop(0)

    third, _ = gate.mint(state, "create_project", ARGS, "eval-user", 0)

    assert (first, second, third) == ("cf-1", "cf-2", "cf-3")
    assert [entry["id"] for entry in state["confirmations"]] == ["cf-2", "cf-3"]
