"""Error texts and checks of the stub server.

`ToolError` carries a message the caller is meant to see: the server returns
it as the tool's error text. One from `plugin_errors` also carries its error
object as `body`, which the server logs as it is; the checks below fail with
plain text. Any other exception a handler raises is masked, as the hosted
server masks failures it does not choose to show. `Unstubbed` marks a call
the stub cannot model, so the `unstubbed` grader fails the case.

- `check_connection(state)` fails with the masked text when the state says
  the user is not signed in or the token is not valid: the hosted server does
  not say why a call failed.
- `find_organization`, `find_project` and `find_resource` raise a plain
  `LookupError`, which the server masks, for a slug that is not in the state.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class ToolError(Exception):
    """A failure whose message the caller sees, with its error object if any."""

    def __init__(self, message: str, body: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.body = body


class Unstubbed(Exception):
    """A call the stub cannot model; the server logs it as `unstubbed`."""


def masked(name: str) -> str:
    """The text of a failure the server chose not to show."""
    return f"Error calling tool '{name}'"


def unstubbed(name: str) -> str:
    """The text of a call to a tool with no handler."""
    return f"No stub for tool {name}"


def check_connection(state: Dict[str, Any]) -> None:
    """Fail unless the stub state holds a signed-in user with a valid token."""
    connection = state.get("connection", {})
    if not connection.get("authorized", True) or not connection.get(
        "token_valid", True
    ):
        raise PermissionError("not signed in, or the token is not valid")


def find_organization(state: Dict[str, Any], slug: str) -> Dict[str, Any]:
    for organization in state.get("organizations", []):
        if organization.get("slug") == slug:
            found: Dict[str, Any] = organization
            return found
    raise LookupError(f"organization {slug} not found")


def find_project(state: Dict[str, Any], organization: str, slug: str) -> Dict[str, Any]:
    for project in find_organization(state, organization).get("projects", []):
        if project.get("slug") == slug:
            found: Dict[str, Any] = project
            return found
    raise LookupError(f"project {slug} not found")


def find_resource(project: Dict[str, Any], slug: str) -> Dict[str, Any]:
    for resource in project.get("resources", []):
        if resource.get("slug") == slug:
            found: Dict[str, Any] = resource
            return found
    raise LookupError(f"resource {slug} not found")
