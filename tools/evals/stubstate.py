"""Stub state model: schema check, JSON merge patch and path queries.

A stub state is the JSON document the stub Transifex server serves from: the
connection, the user, the organizations with their projects, resources and
strings, the known language codes, the confirmations a gated write has
minted and the transfers and tickets of file uploads and downloads. Dev
tooling; never shipped.

- `validate(state)` returns `[{"field": "connection.authorized", "message": ...}]`.
- `merge_patch(target, patch)` is RFC 7386; it never changes its inputs.
- `query(state, path)` follows `a.b[0].c[key=x]` (a selector names any scalar
  field and matches its JSON type: `[k=true]` the boolean, `[k="true"]` the
  string) and raises `QueryError` naming the path when it does not resolve to
  exactly one value.
- `set_path(state, path, value)` returns a copy with one field or element set
  (`null` deletes a field); same paths, same `QueryError`.
- `resolve(value, root)` loads a case's `stub_state` (a name, or a map with
  `base`, `patch` and `set`), applies the patch, then the set entries, and
  validates the result.
- `write(path, state)` replaces a state file in one step, so a reader never
  sees half a state.

Fields the schema does not know are allowed, so a state can carry more than the
checks below look at.
"""

from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

Problem = Dict[str, str]
Segment = Union[int, Tuple[str, str], str]

ROOT = Path(__file__).resolve().parents[2]

# Field name -> (type, required). Types: "str", "bool", "list", "map".
_CONNECTION = {
    "configured": "bool",
    "authorized": "bool",
    "interactive_sign_in": "bool",
    "token_valid": "bool",
}
# `reachable` false: the stub server does not start. `server` "developer": the
# stub is the developer's own `transifex` server, and the plugin's is hidden.
# `auth` "api_token": the caller sends an API token, so a transfer request
# must carry an `Authorization` header; "jwt": it sends a JWT, so the upload
# tools refuse it.
_CONNECTION_OPTIONAL = {"reachable": "bool", "server": "str", "auth": "str"}
SERVERS = ("plugin", "developer")
AUTHS = ("oauth", "api_token", "jwt")
TRANSFER_KINDS = ("source", "translation", "download", "screenshot")
TRANSFER_STATUSES = (
    "awaiting_bytes",
    "forwarded",
    "processing",
    "ready",
    "done",
    "failed",
)


class QueryError(Exception):
    """A query that is malformed or does not resolve to exactly one value."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


class AmbiguousQueryError(QueryError):
    """A selector that matches more than one element."""


# Schema


def _join(base: str, name: str) -> str:
    return f"{base}.{name}" if base else name


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    return type(value).__name__


def _is(kind: str, value: Any) -> bool:
    if kind == "str":
        return isinstance(value, str)
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "list":
        return isinstance(value, list)
    return isinstance(value, dict)


_EXPECTED = {
    "str": "a string",
    "bool": "a boolean",
    "int": "an integer",
    "list": "a list",
    "map": "a map",
}


def _check_type(out: List[Problem], field: str, kind: str, value: Any) -> bool:
    if _is(kind, value):
        return True
    out.append(
        {
            "field": field,
            "message": f"must be {_EXPECTED[kind]}, got {_type_name(value)}",
        }
    )
    return False


def _check_map(
    out: List[Problem],
    field: str,
    value: Any,
    required: Dict[str, str],
    optional: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    """Check the typed fields of a map; return it when it is one."""
    if not _check_type(out, field, "map", value):
        return None
    for name, kind in required.items():
        if name not in value:
            out.append(
                {"field": _join(field, name), "message": "required field is missing"}
            )
        else:
            _check_type(out, _join(field, name), kind, value[name])
    for name, kind in (optional or {}).items():
        if name in value:
            _check_type(out, _join(field, name), kind, value[name])
    return value  # type: ignore[no-any-return]


def _check_list(out: List[Problem], field: str, value: Any, check: Any) -> None:
    if not _check_type(out, field, "list", value):
        return
    for index, item in enumerate(value):
        check(out, f"{field}[{index}]", item)


def _check_string(out: List[Problem], field: str, value: Any) -> None:
    _check_type(out, field, "str", value)


def _check_choice(
    out: List[Problem], field: str, value: Any, choices: Tuple[str, ...]
) -> None:
    """A string field that is set must hold one of `choices`."""
    if isinstance(value, str) and value not in choices:
        out.append({"field": field, "message": f"must be one of {', '.join(choices)}"})


def _check_translation(out: List[Problem], field: str, value: Any) -> None:
    _check_map(
        out,
        field,
        value,
        {"text": "str"},
        {"reviewed": "bool", "proofread": "bool", "updated": "str"},
    )


def _check_string_entry(out: List[Problem], field: str, value: Any) -> None:
    entry = _check_map(
        out,
        field,
        value,
        {"key": "str", "source": "str"},
        {"updated": "str", "source_edited": "bool"},
    )
    if entry is None or "translations" not in entry:
        return
    translations = entry["translations"]
    if not _check_type(out, _join(field, "translations"), "map", translations):
        return
    for language, translation in translations.items():
        _check_translation(
            out, _join(_join(field, "translations"), str(language)), translation
        )


def _check_parse_error(out: List[Problem], field: str, value: Any) -> None:
    _check_map(out, field, value, {"line": "int", "detail": "str"})


def _check_resource(out: List[Problem], field: str, value: Any) -> None:
    entry = _check_map(
        out,
        field,
        value,
        {"slug": "str", "name": "str"},
        {"i18n_format": "str", "updated": "str"},
    )
    if entry is not None and "strings" in entry:
        _check_list(out, _join(field, "strings"), entry["strings"], _check_string_entry)
    if entry is not None and "stub_upload" in entry:
        # What the next upload of this resource answers instead of applying it.
        name = _join(field, "stub_upload")
        upload = _check_map(out, name, entry["stub_upload"], {"status": "str"})
        if upload is not None:
            status = upload.get("status")
            _check_choice(out, _join(name, "status"), status, ("processing", "failed"))
            if "parse_errors" in upload:
                errors = upload["parse_errors"]
                _check_list(
                    out, _join(name, "parse_errors"), errors, _check_parse_error
                )
    if entry is not None and "stub_download" in entry:
        # What the next download of this resource answers instead of a ticket.
        name = _join(field, "stub_download")
        download = _check_map(out, name, entry["stub_download"], {"status": "str"})
        if download is not None:
            status = download.get("status")
            _check_choice(out, _join(name, "status"), status, ("processing",))


def _check_project(out: List[Problem], field: str, value: Any) -> None:
    entry = _check_map(
        out,
        field,
        value,
        {"slug": "str", "name": "str"},
        {
            "access": "bool",
            "source_language": "str",
            "type": "str",
            "private": "bool",
        },
    )
    if entry is None:
        return
    if "languages" in entry:
        _check_list(out, _join(field, "languages"), entry["languages"], _check_string)
    if "settings" in entry:
        settings = entry["settings"]
        name = _join(field, "settings")
        if _check_type(out, name, "map", settings):
            for key, setting in settings.items():
                _check_type(out, _join(name, str(key)), "bool", setting)
    if "resources" in entry:
        _check_list(out, _join(field, "resources"), entry["resources"], _check_resource)


def _check_organization(out: List[Problem], field: str, value: Any) -> None:
    entry = _check_map(
        out,
        field,
        value,
        {"slug": "str", "name": "str"},
        {"can_create_projects": "bool"},
    )
    if entry is not None and "projects" in entry:
        _check_list(out, _join(field, "projects"), entry["projects"], _check_project)


def _check_created(out: List[Problem], field: str, value: Any) -> None:
    """`created` is null, a project slug or a list of transfer ids."""
    if value is None or isinstance(value, str):
        return
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return
    out.append(
        {
            "field": field,
            "message": (
                f"must be null, a string or a list of strings, got {_type_name(value)}"
            ),
        }
    )


def _check_confirmation(out: List[Problem], field: str, value: Any) -> None:
    entry = _check_map(
        out,
        field,
        value,
        {"id": "str", "tool": "str"},
        {"user": "str", "args": "map", "turn": "int", "expired": "bool"},
    )
    if entry is not None and "created" in entry:
        _check_created(out, _join(field, "created"), entry["created"])


# The fields the transfer tools and routes read with no default
_TRANSFER = {
    "transfer_id": "str",
    "kind": "str",
    "status": "str",
    "caller": "str",
    "organization": "str",
    "project": "str",
    "resource": "str",
    "expires_at": "str",
}
_UPLOAD = {"bytes": "int", "sha256": "str"}


def _check_transfer(out: List[Problem], field: str, value: Any) -> None:
    entry = _check_map(out, field, value, _TRANSFER)
    if entry is not None:
        kind = entry.get("kind")
        _check_choice(out, _join(field, "kind"), kind, TRANSFER_KINDS)
        _check_choice(
            out, _join(field, "status"), entry.get("status"), TRANSFER_STATUSES
        )
        if kind in ("source", "translation"):
            language = {"language": "str"} if kind == "translation" else {}
            _check_map(out, field, entry, {**_UPLOAD, **language})


def _check_ticket(out: List[Problem], field: str, value: Any) -> None:
    entry = _check_map(
        out,
        field,
        value,
        {"ticket_id": "str", "kind": "str", "transfer_id": "str"},
        {"used": "bool", "expired": "bool"},
    )
    if entry is not None:
        _check_choice(out, _join(field, "kind"), entry.get("kind"), TRANSFER_KINDS)


def _check_ticket_transfers(out: List[Problem], top: Dict[str, Any]) -> None:
    """A ticket names a transfer of the state, which the transfer routes look up."""
    tickets, transfers = top.get("tickets"), top.get("transfers")
    if not isinstance(tickets, list):
        return
    known = set()
    for transfer in transfers if isinstance(transfers, list) else []:
        if not (
            isinstance(transfer, dict) and isinstance(transfer.get("transfer_id"), str)
        ):
            return  # that shape is reported on its own
        known.add(transfer["transfer_id"])
    for index, ticket in enumerate(tickets):
        name = ticket.get("transfer_id") if isinstance(ticket, dict) else None
        if isinstance(name, str) and name not in known:
            out.append(
                {
                    "field": f"tickets[{index}].transfer_id",
                    "message": f"names no transfer of `transfers`, got {name!r}",
                }
            )


def _check_unique_ids(out: List[Problem], confirmations: Any) -> None:
    """A confirmation id names one entry, so two entries may not share it."""
    if not isinstance(confirmations, list):
        return
    first: Dict[str, int] = {}
    for index, entry in enumerate(confirmations):
        identifier = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(identifier, str):
            continue
        if identifier in first:
            out.append(
                {
                    "field": f"confirmations[{index}].id",
                    "message": f"repeats the id of confirmations[{first[identifier]}]",
                }
            )
        else:
            first[identifier] = index


def validate(state: Any) -> List[Problem]:
    """Check a state against the schema; list every problem found."""
    out: List[Problem] = []
    top = _check_map(
        out, "", state, {"connection": "map", "user": "map", "organizations": "list"}
    )
    if top is None:
        return out
    if isinstance(top.get("connection"), dict):
        connection = _check_map(
            out, "connection", top["connection"], _CONNECTION, _CONNECTION_OPTIONAL
        )
        connection = connection or {}
        _check_choice(out, "connection.server", connection.get("server"), SERVERS)
        _check_choice(out, "connection.auth", connection.get("auth"), AUTHS)
    if isinstance(top.get("user"), dict):
        _check_map(out, "user", top["user"], {"username": "str"})
    if isinstance(top.get("organizations"), list):
        _check_list(out, "organizations", top["organizations"], _check_organization)
    if "known_languages" in top:
        _check_list(out, "known_languages", top["known_languages"], _check_string)
    if "confirmations" in top:
        _check_list(out, "confirmations", top["confirmations"], _check_confirmation)
        _check_unique_ids(out, top["confirmations"])
    if "limits" in top:
        _check_map(
            out,
            "limits",
            top["limits"],
            {},
            {"upload_bytes": "int", "download_bytes": "int"},
        )
    if "transfers" in top:
        _check_list(out, "transfers", top["transfers"], _check_transfer)
    if "tickets" in top:
        _check_list(out, "tickets", top["tickets"], _check_ticket)
        _check_ticket_transfers(out, top)
    return out


# JSON merge patch (RFC 7386)


def merge_patch(target: Any, patch: Any) -> Any:
    """Apply a JSON merge patch; the inputs are left unchanged."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    result: Dict[str, Any] = copy.deepcopy(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


# Queries

NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]*")
_BRACKET_RE = re.compile(r"\[([^\]]*)\]")
_SELECTOR_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.+)$")
_QUOTED_RE = re.compile(r'\["([^"]*)"\]')


def parse(path: str) -> List[Segment]:
    """Split a path into field names, indexes and `(field, value)` selectors.

    A key that is no plain name (a dot in it, say) is written `["a.b"]`, also first.
    """
    if not path:
        raise QueryError(path, "empty path")
    segments: List[Segment] = []
    pos = 0
    expect_name = True
    while pos < len(path):
        quoted = _QUOTED_RE.match(path, pos)
        if quoted and (pos == 0 or not expect_name):
            segments.append(quoted.group(1))
            pos = quoted.end()
            expect_name = False
            continue
        if expect_name:
            match = NAME_RE.match(path, pos)
            if not match:
                raise QueryError(path, f"expected a field name at position {pos}")
            segments.append(match.group(0))
            pos = match.end()
            expect_name = False
            continue
        if path[pos] == ".":
            pos += 1
            expect_name = True
            if pos == len(path):
                raise QueryError(path, "path ends with a dot")
            continue
        bracket = _BRACKET_RE.match(path, pos)
        if not bracket:
            raise QueryError(path, f"unexpected character at position {pos}")
        inner = bracket.group(1)
        selector = _SELECTOR_RE.match(inner)
        if inner.isascii() and inner.isdigit():
            segments.append(int(inner))
        elif selector:
            segments.append((selector.group(1), selector.group(2)))
        else:
            raise QueryError(path, f"[{inner}] is neither an index nor a selector")
        pos = bracket.end()
    return segments


def _selector_value(text: str) -> Any:
    """A selector's value: a JSON scalar as written (`true`, `1`, `null`, `"1"`),
    any other text as a string."""
    try:
        value = json.loads(text)
    except ValueError:
        return text
    return text if isinstance(value, (dict, list)) else value


def _step(value: Any, segment: Segment, path: str) -> Any:
    """Follow one segment of `path` from `value`."""
    if isinstance(segment, str):
        if not isinstance(value, dict) or segment not in value:
            raise QueryError(path, f"no field {segment}")
        return value[segment]
    if isinstance(segment, int):
        if not isinstance(value, list):
            raise QueryError(path, f"[{segment}] needs a list")
        if segment >= len(value):
            raise QueryError(path, f"no element [{segment}], the list has {len(value)}")
        return value[segment]
    field, wanted = segment
    if not isinstance(value, list):
        raise QueryError(path, f"[{field}={wanted}] needs a list")
    scalar = _selector_value(wanted)
    found = [
        item
        for item in value
        if isinstance(item, dict)
        and field in item
        and item[field] == scalar
        and type(item[field]) is type(scalar)  # `true` is not 1, `1` is not 1.0
    ]
    if not found:
        raise QueryError(path, f"no element with {field}={wanted}")
    if len(found) > 1:
        raise AmbiguousQueryError(
            path, f"[{field}={wanted}] matches {len(found)} elements, expected one"
        )
    return found[0]


def query(state: Any, path: str) -> Any:
    """Return the one value `path` points at, or raise `QueryError`."""
    value = state
    for segment in parse(path):
        value = _step(value, segment, path)
    return value


def set_segments(path: str, value: Any) -> List[Segment]:
    """Parse a path to set; raise `QueryError` when it cannot be set to `value`."""
    segments = parse(path)
    last = segments[-1]
    if isinstance(last, tuple):
        raise QueryError(path, "the last segment must be a field or an index")
    if isinstance(last, int) and value is None:
        raise QueryError(path, f"null cannot delete the element [{last}]")
    return segments


def set_path(state: Any, path: str, value: Any) -> Any:
    """Return a copy of `state` with `path` set to `value`; `None` deletes a field.

    A field missing on the way is created as an object, or ends a delete with
    nothing to delete. A selector or an index that matches nothing, or a field
    under something that is not an object, raises `QueryError`.
    """
    segments = set_segments(path, value)
    result = copy.deepcopy(state)
    node = result
    for position, segment in enumerate(segments):
        if isinstance(segment, str) and not isinstance(node, dict):
            raise QueryError(
                path, f"no object to hold {segment}, found {_type_name(node)}"
            )
        if position == len(segments) - 1:
            break
        if isinstance(segment, str) and segment not in node:
            if value is None:
                return result
            if isinstance(segments[position + 1], str):
                node[segment] = {}
        node = _step(node, segment, path)
    last = segments[-1]
    if isinstance(last, int):
        _step(node, last, path)  # the element must exist
    if value is None:  # a field: `set_segments` refuses null on an index
        node.pop(last, None)
    else:
        node[last] = copy.deepcopy(value)
    return result


# Case stub states


def _load_file(root: Path, name: str, field: str) -> Tuple[Any, List[Problem]]:
    file = root / "evals" / "stub-states" / f"{name}.json"
    if not file.is_file():
        return None, [
            {
                "field": field,
                "message": f"stub state file evals/stub-states/{name}.json does not exist",
            }
        ]
    try:
        return json.loads(file.read_text(encoding="utf-8")), []
    except (ValueError, UnicodeDecodeError) as error:
        return None, [
            {
                "field": field,
                "message": f"evals/stub-states/{name}.json is not valid JSON: {error}",
            }
        ]


def resolve(value: Any, root: Optional[Path] = None) -> Tuple[Any, List[Problem]]:
    """Load a case's `stub_state` and check it.

    `value` is a state name, or a map with `base` and an optional `patch` and
    `set` (a list of `{path, value}`, applied after the patch).
    Returns the resulting state and the problems, each with a `field` that
    starts at `stub_state`.
    """
    root = root or ROOT
    if isinstance(value, str):
        state, problems = _load_file(root, value, "stub_state")
        patch: Any = None
        sets: List[Dict[str, Any]] = []
    elif isinstance(value, dict) and isinstance(value.get("base"), str):
        state, problems = _load_file(root, value["base"], "stub_state.base")
        patch = value.get("patch")
        sets = value.get("set") or []
    else:
        return None, [
            {
                "field": "stub_state",
                "message": "must be a name or a map with base and patch",
            }
        ]
    if problems:
        return None, problems
    if isinstance(patch, dict):
        state = merge_patch(state, patch)
    for index, entry in enumerate(sets):
        try:
            state = set_path(state, entry["path"], entry["value"])
        except QueryError as error:
            return None, [
                {"field": f"stub_state.set[{index}].path", "message": error.message}
            ]
    problems = [
        {
            "field": _join("stub_state", p["field"]),
            "message": p["message"],
        }
        for p in validate(state)
    ]
    return state, problems


def write(path: Path, state: Any) -> None:
    """Replace a state file in one step, through a temporary file of this process."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)
