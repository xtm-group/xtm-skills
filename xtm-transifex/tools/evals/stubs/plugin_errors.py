"""The error object the stub tools return.

The error object of the stub project tools, shaped like the errors planned for
the Transifex server's project tools: a failed call is an error whose text is the compact JSON
`{"error": {...}}`, so a skill can read the category and the offending field
instead of parsing prose.

Always present: `category`, `operation` (the tool name), `field` (or null),
`retryable`, `message` and `next_step`. Present only when they apply: `value`,
`existing_project`, `created_by_this_confirmation`, `required_access`,
`suggestions`, and the `key` and `context` of the string an error is about. An optional key given as `None` is left out; `False` and an
empty list are kept.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from evals.stubs import errors

CATEGORIES = (
    "authentication",
    "permission",
    "not_found",
    "conflict",
    "validation",
    "size_limit",
    "rate_limit",
    "server",
)
RETRYABLE = ("rate_limit", "server")

REQUIRED_ACCESS_MEMBERSHIP = "organization membership"
REQUIRED_ACCESS_ORG_ADMIN = "organization administrator"
REQUIRED_ACCESS_PROJECT = (
    "project access (team member, project maintainer or organization administrator)"
)
REQUIRED_ACCESS_ORG_PLAN = "organization plan"
# editing strings also allows a team manager
REQUIRED_ACCESS_MAINTAINER = (
    "project maintainer, team manager or organization administrator"
)


def error_object(
    category: str,
    operation: str,
    *,
    message: str,
    next_step: str,
    field: Optional[str] = None,
    retryable: Optional[bool] = None,
    value: Any = None,
    existing_project: Optional[str] = None,
    created_by_this_confirmation: Optional[bool] = None,
    required_access: Optional[str] = None,
    suggestions: Optional[List[str]] = None,
    key: Optional[str] = None,
    context: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the error object of one failed call."""
    if category not in CATEGORIES:
        raise ValueError(f"unknown error category {category!r}")
    error: Dict[str, Any] = {
        "category": category,
        "operation": operation,
        "field": field,
        "retryable": category in RETRYABLE if retryable is None else retryable,
        "message": message,
        "next_step": next_step,
    }
    optional = {
        "value": value,
        "existing_project": existing_project,
        "created_by_this_confirmation": created_by_this_confirmation,
        "required_access": required_access,
        "suggestions": suggestions,
        "key": key,
        "context": context,
    }
    error.update({key: item for key, item in optional.items() if item is not None})
    return error


def tool_error(category: str, operation: str, **kwargs: Any) -> errors.ToolError:
    """A `ToolError` whose text is the error object as compact JSON, and whose
    `body` is the object itself."""
    body = {"error": error_object(category, operation, **kwargs)}
    return errors.ToolError(json.dumps(body, separators=(",", ":")), body=body)


def resource_not_found(operation: str, field: str, slug: str) -> errors.ToolError:
    """The `not_found` error for a resource slug that is not in the project."""
    return tool_error(
        "not_found",
        operation,
        field=field,
        value=slug,
        message=f"The resource {slug} was not found in the project.",
        next_step="Check the resource slug with the user.",
    )
