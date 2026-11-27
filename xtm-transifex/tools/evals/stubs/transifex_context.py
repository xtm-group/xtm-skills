"""String instructions tool of the stub Transifex server.

`install(registry)` registers `set_string_context`, which mirrors the
hosted Transifex MCP server tool. It sets the instructions and the character
limit of strings of one resource, found by key, and by context when the call
gives one. A field's outcome is `set` when the string has none (empty
instructions, a limit of null or 0), `replace` when it holds another value and
`unchanged` when it holds exactly the value given, which is not written.

It is a gated write. Called without `confirm` it reports each requested field
with its outcome, a key no string has as `not_found`, and a key that several
strings share, with no context given, in `rejected`. For a `replace` field it
also gives `current_instructions` (cut to 200 characters with an ellipsis) or
`current_character_limit`. It changes nothing but the one confirmation it
records, and with no field to set or replace it records nothing and the status
is `nothing_to_set`. The confirmation also records, as the hosted tool's
snapshot does, each item's outcome (`not_found` and `rejected` included), its
fields' outcomes and the current value of each field to replace. Called with
`confirm` and the confirmation id it resolves the strings again; if that record
differs in anything from the preview's, it writes nothing and returns a
`conflict` error. Otherwise it writes
the `set` and `replace` fields; a key several strings now share is `failed`, and
so is each string to write in a project whose `can_edit_strings` is false, with
a `permission` error. A `confirmation_id` without `confirm` is refused. A
confirmation may be used again, as the hosted server's can: the repeated call
finds the values written, so it is a `conflict`. The confirmation fits the call
with its strings in any order. No result holds a string's text, and only a
preview holds instructions or a limit, as the current value of a `replace` field.

Like the hosted tool, it resolves the strings sorted by key, then context, a
missing context before an empty one, and returns them in that order; an item
that names the same string as an earlier one is rejected (or `failed`), and
the same key and context given twice refuse the whole call, checked item by
item in the order given. Its input schema is the hosted tool's, which states
the bounds in its descriptions only and leaves them to the checks.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from evals.stubs import errors, gate, plugin_errors
from evals.stubs.registry import Context, Registry
from evals.stubs.transifex_transfers import (
    _check_fields,
    _confirmed_entry,
    _find_project,
    _invalid,
)

_SCRIPTS = Path(__file__).resolve().parents[3] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from locale_entries import MAX_LIMIT  # noqa: E402

OPERATION = "set_string_context"
MAX_STRINGS_PER_CALL = 150
MAX_INSTRUCTIONS_CHARS = 1000
FIELDS = ("instructions", "character_limit")
CURRENT_CHARS = 200
OUTCOMES = ("set", "replace", "unchanged")
PREVIEW_NEXT_STEP = (
    "Show the user the fields marked set, and those marked replace with their "
    "current value next to the new one; after an explicit yes, call again with "
    "the same arguments, confirm=true and this confirmation_id. Fields marked "
    "unchanged are not written. Rejected and not_found keys are skipped on "
    "confirm; to fix them, change the arguments and call again without confirm "
    "for a new preview."
)
NOTHING_NEXT_STEP = (
    "Nothing to set: every field asked for already has this value, or no string "
    "matched. Tell the user; there is nothing to confirm."
)
CONFLICT = {
    "message": "Transifex changed since the preview.",
    "next_step": (
        "Call again without confirm for a new preview and ask the user again; "
        "nothing was written."
    ),
}
REJECTED_NEXT_STEP = (
    "Nothing to set without the rejected keys. Tell the user; to set them, give "
    "each its context as its error says and call again without confirm."
)
DENIED = plugin_errors.error_object(
    "permission",
    OPERATION,
    message="Transifex did not update this string.",
    next_step="Tell the user which access is missing; do not retry.",
    required_access=plugin_errors.REQUIRED_ACCESS_MAINTAINER,
)
# the hosted tool's description, word for word, as its server lists it
DESCRIPTION = (
    "Without confirm this only previews and writes nothing. Sets translator\n"
    "instructions and character limits on strings of a resource, found by key,\n"
    "and by context when a key is used with several contexts. It fills empty\n"
    "fields and replaces existing values; a value cannot be cleared. The first\n"
    "call returns status (confirmation_required, or nothing_to_set when no field\n"
    "is set or replace), strings with each field set (it was empty), replace (it\n"
    "holds another value; current_instructions, cut to 200 characters, or\n"
    "current_character_limit shows it) or unchanged (it already holds this\n"
    "value; nothing is sent), or the outcome not_found, rejected with each\n"
    "rejected key's error (a key that matches several strings needs the context\n"
    "it has in the source file, e.g. the PO msgctxt), counts of set, replace and\n"
    "unchanged per field, next_step, and, when there is something to set, a\n"
    "confirmation_id with its expires_at. Show the user each set field with its\n"
    "new value and each replace field with its current and new value, and wait\n"
    "for an explicit yes, then call again with the same arguments, confirm=true\n"
    "and that confirmation_id. Never set confirm=true on your own. The\n"
    "confirmation_id lasts 30 minutes and fits only those arguments, this caller\n"
    "and the values the preview read: if Transifex changed a previewed string\n"
    "meanwhile, the confirmed call writes nothing and returns a conflict error;\n"
    "call again without confirm for a new preview. The confirmed call returns\n"
    "strings, each set, replace, unchanged, not_found or failed with its error,\n"
    "and counts; no text or limit value is returned."
)


def _nullable(kind: str, description: str) -> Dict[str, Any]:
    return {
        "anyOf": [{"type": kind}, {"type": "null"}],
        "default": None,
        "description": description,
    }


def _tool_schema() -> Dict[str, Any]:
    item = {
        "type": "object",
        "properties": {
            "key": {
                "type": "string",
                "description": "The string's key, as in the source file",
            },
            "context": _nullable(
                "string",
                "The string's context. Omit it to match the key whatever its "
                "context; give it when the key is used with several contexts; an "
                "empty text matches only the string that has no context",
            ),
            "instructions": _nullable(
                "string",
                f"Instructions for translators, 1 to {MAX_INSTRUCTIONS_CHARS} "
                "characters; replaces any existing instructions, which cannot be cleared",
            ),
            "character_limit": _nullable(
                "integer",
                "Maximum length of the translation, a whole number of 1 or more; "
                "replaces any existing limit, which cannot be cleared",
            ),
        },
        "required": ["key"],
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            **{
                name: {
                    "type": "string",
                    "description": f"Transifex {name} slug",
                    "pattern": "^[A-Za-z0-9._-]+$",
                    "maxLength": 255,
                }
                for name in ("organization", "project", "resource")
            },
            "strings": {
                "type": "array",
                "items": item,
                "description": (
                    f"The strings to update, 1 to {MAX_STRINGS_PER_CALL}, each with a "
                    "key and at least one of instructions and character_limit"
                ),
            },
            "confirm": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Leave false for the preview. Set true only after the user said "
                    "yes to the previewed strings, with the same arguments"
                ),
            },
            "confirmation_id": _nullable(
                "string", "The confirmation_id of the preview the user approved"
            ),
        },
        "required": ["organization", "project", "resource", "strings"],
    }


def _named(item: Dict[str, Any]) -> Dict[str, Any]:
    return {k: item[k] for k in ("key", "context") if k in item}


def _label(item: Dict[str, Any]) -> str:
    if "context" in item:
        return f"key {item['key']} (context {item['context']!r})"
    return f"key {item['key']}"


def _check_item(
    index: int, item: Any, seen: Set[Tuple[str, Optional[str]]]
) -> Dict[str, Any]:
    """The item with its null fields left out; raise on its first error. `seen`
    holds the key and context pairs of the items before it."""
    where = f"strings[{index}]"
    if not isinstance(item, dict):
        raise _invalid(OPERATION, "strings", f"{where} must be an object.")
    _check_fields(OPERATION, item, ["key"], f"{where}.")
    given = {f: item[f] for f in ("key", "context", *FIELDS) if item.get(f) is not None}
    key = given["key"]
    if not key:
        raise _invalid(OPERATION, "key", f"{where}.key is empty.")
    if not isinstance(given.get("context", ""), str):
        message = f"The context of {key} must be a string."
        raise _invalid(OPERATION, "context", message, key=key)
    named = _named(given)
    pair = (key, given.get("context"))
    if pair in seen:
        raise _invalid(
            OPERATION, "key", f"The {_label(given)} is given twice.", **named
        )
    seen.add(pair)
    if not any(f in given for f in FIELDS):
        message = f"Give {key} instructions, a character_limit or both."
        raise _invalid(OPERATION, "strings", message, **named)
    text = given.get("instructions")
    if text is not None and not (
        isinstance(text, str) and text.strip() and len(text) <= MAX_INSTRUCTIONS_CHARS
    ):
        message = (
            f"The instructions of {key} must be text, not only spaces, of at most "
            f"{MAX_INSTRUCTIONS_CHARS} characters."
        )
        raise _invalid(OPERATION, "instructions", message, **named)
    limit = given.get("character_limit")
    if limit is not None and not (type(limit) is int and 1 <= limit <= MAX_LIMIT):
        message = (
            f"The character_limit of {key} must be a whole number from 1 to "
            f"{MAX_LIMIT}."
        )
        raise _invalid(OPERATION, "character_limit", message, **named)
    return given


def _outcome(current: Any, given: Any) -> str:
    """`set` for an empty field (empty instructions, a limit of null or 0)."""
    if not current:
        return "set"
    return "unchanged" if current == given else "replace"


def _shown(field: str, current: Any) -> Dict[str, Any]:
    """The preview's current value of a field to replace, instructions cut."""
    if field == "character_limit":
        return {"current_character_limit": current}
    text = current if len(current) <= CURRENT_CHARS else current[:CURRENT_CHARS] + "…"
    return {"current_instructions": text}


def _canonical(args: Dict[str, Any]) -> Dict[str, Any]:
    """The arguments a confirmation fits, the strings sorted by key then context;
    raise on the first error of the call."""
    _check_fields(OPERATION, args, ["organization", "project", "resource", "strings"])
    if not 1 <= len(args["strings"]) <= MAX_STRINGS_PER_CALL:
        message = f"Send between 1 and {MAX_STRINGS_PER_CALL} strings."
        raise _invalid(OPERATION, "strings", message)
    seen: Set[Tuple[str, Optional[str]]] = set()
    items = [_check_item(n, item, seen) for n, item in enumerate(args["strings"])]
    return {
        **{name: args[name] for name in ("organization", "project", "resource")},
        "strings": sorted(
            items, key=lambda i: (i["key"], i.get("context", ""), "context" in i)
        ),
    }


def set_string_context(ctx: Context, args: Dict[str, Any]) -> Any:
    state = ctx.state
    errors.check_connection(state)
    canonical = _canonical(args)
    entry = _confirmed_entry(state, OPERATION, args, canonical)
    confirmed = entry is not None
    project = _find_project(OPERATION, state, args["organization"], args["project"])
    slug = args["resource"]
    try:
        resource = errors.find_resource(project, slug)
    except LookupError:
        raise plugin_errors.resource_not_found(OPERATION, "resource", slug) from None
    denied = confirmed and not project.get("can_edit_strings", True)
    lost = "failed" if confirmed else "rejected"
    counts: Dict[str, Any] = {f: dict.fromkeys(OUTCOMES, 0) for f in FIELDS}
    counts.update({"not_found": 0, "rejected": 0, "failed": 0})
    strings: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    claimed: Set[int] = set()  # the strings resolved so far, by id
    snapshot: List[List[Any]] = []  # what the preview read, item by item
    writes: List[Tuple[Dict[str, Any], str, Any]] = []
    by_key: Dict[str, List[Dict[str, Any]]] = {}
    for stored in resource.get("strings", []):
        by_key.setdefault(stored["key"], []).append(stored)
    for item in canonical["strings"]:
        who = _named(item)
        found = [
            s
            for s in by_key.get(item["key"], [])
            if "context" not in item or s.get("context", "") == item["context"]
        ]
        if not found:
            snapshot.append([item["key"], item.get("context"), "not_found"])
            strings.append({**who, "outcome": "not_found"})
            counts["not_found"] += 1
            continue
        message: Optional[str] = None
        if len(found) > 1:
            message = (
                f"Key {item['key']} matches {len(found)} strings in "
                f"{resource['slug']}; give the context the string has in the source "
                "file (e.g. the PO msgctxt or the key's context)."
            )
        elif id(found[0]) in claimed:
            message = f"The {_label(item)} names the same string as an earlier item."
        if message is not None:
            snapshot.append([item["key"], item.get("context"), "rejected"])
            error = plugin_errors.error_object(
                "validation",
                OPERATION,
                field="key",
                message=message,
                next_step="Correct the field named in the error and call again.",
                **who,
            )
            counts[lost] += 1
            (strings if confirmed else rejected).append(
                {**who, "outcome": lost, "error": error}
            )
            continue
        claimed.add(id(found[0]))
        current = {f: found[0].get(f) for f in FIELDS if f in item}
        outcomes = {f: _outcome(current[f], item[f]) for f in current}
        replaced = [current[f] for f in FIELDS if outcomes.get(f) == "replace"]
        snapshot.append([item["key"], item.get("context"), outcomes, *replaced])
        changing = [f for f, outcome in outcomes.items() if outcome != "unchanged"]
        if denied and changing:
            counts["failed"] += 1
            strings.append({**who, "outcome": "failed", "error": DENIED})
            continue
        shown: Dict[str, Any] = {}
        for field, outcome in outcomes.items():
            if outcome == "replace" and not confirmed:
                shown.update(_shown(field, current[field]))
            if confirmed and outcome != "unchanged":
                writes.append((found[0], field, item[field]))
            counts[field][outcome] += 1
        strings.append({**who, **outcomes, **shown})
    if entry is not None:
        if entry.get("preview") != snapshot:
            raise plugin_errors.tool_error(
                "conflict", OPERATION, retryable=False, **CONFLICT
            )
        for string, field, value in writes:
            string[field] = value
        return {"resource": resource["slug"], "strings": strings, "counts": counts}
    to_set = any(counts[f][o] for f in FIELDS for o in ("set", "replace"))
    preview = {
        "status": "confirmation_required" if to_set else "nothing_to_set",
        "resource": resource["slug"],
        "strings": strings,
        "rejected": rejected,
        "counts": counts,
    }
    if not to_set:
        next_step = REJECTED_NEXT_STEP if rejected else NOTHING_NEXT_STEP
        return {**preview, "next_step": next_step}
    user = state.get("user", {}).get("username", "")
    confirmation_id, expires_at = gate.mint(state, OPERATION, canonical, user, ctx.turn)
    # mint appended the entry last; it keeps what the preview showed, to compare
    state["confirmations"][-1]["preview"] = snapshot
    return {
        **preview,
        "confirmation_id": confirmation_id,
        "expires_at": expires_at,
        "next_step": PREVIEW_NEXT_STEP,
    }


def install(registry: Registry) -> None:
    """Register `set_string_context` with its handler."""
    registry.register(
        OPERATION,
        _tool_schema(),
        description=DESCRIPTION,
        write=True,
        gated=True,
        handler=set_string_context,
    )
