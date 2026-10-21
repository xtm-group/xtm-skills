"""The stub confirmation gate.

A write tool called without confirmation validates its arguments and, when
they are fine, records a confirmation in the stub state and returns its id;
the confirmed call quotes that id with the same arguments. The id is accepted
only for the tool and the user it was minted for, while it has not expired,
and for the same arguments (lists of strings count as sets).

`state["confirmations"]` holds entries of `id`, `tool`, `user`, `args`, `turn`,
`expired` and `created`. `created` is null until a confirmed call writes, then
what the call created: a project slug (other write tools may later store a list
of strings). A case can expire an entry by setting its `expired` flag.
`expires_at` is a fixed text, not a clock: expiry is only ever driven by that
flag. Ids are `cf-<n>`, one more than the highest in use.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from evals.stubs import errors, plugin_errors

EXPIRES_AT = "2026-01-01T00:30:00Z"
_ID = re.compile(r"cf-([0-9]+)")


def canonical_args(args: Dict[str, Any]) -> Dict[str, Any]:
    """The arguments with every list of strings sorted and without repeats."""
    canonical: Dict[str, Any] = {}
    for name, value in args.items():
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            canonical[name] = sorted(set(value))
        else:
            canonical[name] = value
    return canonical


def _next_number(entries: List[Dict[str, Any]]) -> int:
    """One more than the highest `cf-<n>` in use, so an id is never reused."""
    numbers = []
    for entry in entries:
        found = _ID.fullmatch(entry["id"]) if isinstance(entry.get("id"), str) else None
        if found:
            numbers.append(int(found.group(1)))
    return max(numbers, default=0) + 1


def mint(
    state: Dict[str, Any], tool: str, args: Dict[str, Any], user: str, turn: int
) -> Tuple[str, str]:
    """Record a confirmation; return its id and its (fixed) expiry."""
    entries: List[Dict[str, Any]] = state.setdefault("confirmations", [])
    confirmation_id = f"cf-{_next_number(entries)}"
    entries.append(
        {
            "id": confirmation_id,
            "tool": tool,
            "user": user,
            "args": canonical_args(args),
            "turn": turn,
            "expired": False,
            "created": None,
        }
    )
    return confirmation_id, EXPIRES_AT


def _rejection(tool: str) -> errors.ToolError:
    return plugin_errors.tool_error(
        "validation",
        tool,
        field="confirmation_id",
        message=(
            "The confirmation_id is missing, expired or does not match this call."
        ),
        next_step=(
            "Call again without confirm to get a new preview, "
            "show it to the user and ask again."
        ),
    )


def verify(
    state: Dict[str, Any],
    confirmation_id: str,
    tool: str,
    args: Dict[str, Any],
    user: str,
) -> Dict[str, Any]:
    """The entry for a valid confirmation; a validation error otherwise."""
    for entry in state.get("confirmations", []):
        if entry.get("id") != confirmation_id:
            continue
        if (
            entry.get("tool") == tool
            and entry.get("user") == user
            and not entry.get("expired", False)
            and entry.get("args") == canonical_args(args)
        ):
            found: Dict[str, Any] = entry
            return found
        break
    raise _rejection(tool)


def record_created(state: Dict[str, Any], confirmation_id: str, created: Any) -> None:
    """Mark a confirmation with what its confirmed call created."""
    for entry in state.get("confirmations", []):
        if entry.get("id") == confirmation_id:
            entry["created"] = created
            return
    raise LookupError(f"confirmation {confirmation_id} not found")
