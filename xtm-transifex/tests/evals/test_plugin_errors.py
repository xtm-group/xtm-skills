"""Tests for the error object the stub tools return."""

from __future__ import annotations

import json
from typing import Any, Dict

import pytest
from evals.stubs import errors, plugin_errors

ALWAYS = {"category", "operation", "field", "retryable", "message", "next_step"}
CATEGORIES = {
    "authentication": False,
    "permission": False,
    "not_found": False,
    "conflict": False,
    "validation": False,
    "size_limit": False,
    "rate_limit": True,
    "server": True,
}


def _build(category: str, **extra: Any) -> Dict[str, Any]:
    return plugin_errors.error_object(
        category,
        "create_project",
        message="One sentence.",
        next_step="Do one thing.",
        **extra,
    )


@pytest.mark.parametrize(("category", "retryable"), sorted(CATEGORIES.items()))
def test_each_category_has_the_same_field_set_and_its_retryable_flag(
    category: str, retryable: bool
) -> None:
    error = _build(category)

    assert set(error) == ALWAYS
    assert error["category"] == category
    assert error["operation"] == "create_project"
    assert error["field"] is None
    assert error["retryable"] is retryable


def test_the_categories_are_exactly_the_eight_known_ones() -> None:
    assert set(plugin_errors.CATEGORIES) == set(CATEGORIES)


def test_an_unknown_category_is_rejected() -> None:
    with pytest.raises(ValueError, match="category"):
        _build("teapot")


def test_retryable_can_be_overridden() -> None:
    assert _build("server", retryable=False)["retryable"] is False


def test_optional_keys_appear_only_when_given() -> None:
    error = _build(
        "conflict",
        field="name",
        value="Shop App",
        existing_project="shop",
        created_by_this_confirmation=False,
        required_access="organization administrator",
        suggestions=["pt_BR"],
    )

    assert set(error) == ALWAYS | {
        "value",
        "existing_project",
        "created_by_this_confirmation",
        "required_access",
        "suggestions",
    }
    assert error["field"] == "name"
    assert error["created_by_this_confirmation"] is False
    assert error["suggestions"] == ["pt_BR"]


def test_a_none_extra_is_left_out_but_false_and_empty_are_kept() -> None:
    error = _build(
        "validation",
        value=None,
        created_by_this_confirmation=False,
        suggestions=[],
    )

    assert "value" not in error
    assert error["created_by_this_confirmation"] is False
    assert error["suggestions"] == []


def test_an_unknown_extra_key_is_rejected() -> None:
    with pytest.raises(TypeError):
        _build("validation", stack_trace="boom")


def test_the_tool_error_text_is_compact_json_under_one_error_key() -> None:
    error = plugin_errors.tool_error(
        "not_found",
        "get_project",
        field="project",
        message="Project nope was not found.",
        next_step="Check the slug.",
    )

    assert isinstance(error, errors.ToolError)
    text = str(error)
    assert text == json.dumps(json.loads(text), separators=(",", ":"))
    body = json.loads(text)
    assert error.body == body
    assert list(body) == ["error"]
    assert body["error"]["category"] == "not_found"
    assert body["error"]["field"] == "project"


def test_the_required_access_values_are_the_closed_list() -> None:
    assert plugin_errors.REQUIRED_ACCESS_MEMBERSHIP == "organization membership"
    assert plugin_errors.REQUIRED_ACCESS_ORG_ADMIN == "organization administrator"
    assert plugin_errors.REQUIRED_ACCESS_PROJECT == (
        "project access (team member, project maintainer or organization administrator)"
    )
    assert plugin_errors.REQUIRED_ACCESS_ORG_PLAN == "organization plan"
    assert plugin_errors.REQUIRED_ACCESS_MAINTAINER == (
        "project maintainer, team manager or organization administrator"
    )
