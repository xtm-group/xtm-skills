"""Error texts and checks of the stub server.

`ToolError` carries a message the caller is meant to see: the server returns
it as the tool's error text. A text that is a JSON error object comes from
`plugin_errors`; the checks below still fail with plain text. Any other
exception a handler raises is masked, as the hosted server masks failures it
does not choose to show.

- `check_connection(state)` fails with the unauthorized text when the state
  says the user is not signed in or the token is not valid.
- `require_write_access(state, organization, project)` fails with the
  forbidden text when the organization cannot create projects (no `project`)
  or the project has no access; a slug that is not in the state is a plain
  `LookupError`, which the server masks.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

UNAUTHORIZED = "Invalid or missing token"
FORBIDDEN = "Forbidden"


class ToolError(Exception):
    """A failure whose message the caller sees."""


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
        raise ToolError(UNAUTHORIZED)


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


def require_write_access(
    state: Dict[str, Any], organization: str, project: Optional[str] = None
) -> None:
    """Fail with the forbidden text when the state denies the write."""
    check_connection(state)
    org = find_organization(state, organization)
    if project is None:
        if not org.get("can_create_projects", True):
            raise ToolError(FORBIDDEN)
        return
    if not find_project(state, organization, project).get("access", True):
        raise ToolError(FORBIDDEN)
