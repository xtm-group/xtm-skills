"""Stub state model: schema check, JSON merge patch and path queries.

A stub state is the JSON document the stub Transifex server serves from: the
connection, the user, the organizations with their projects, resources and
strings, the known language codes and the confirmations a gated write has
minted. Dev tooling; never shipped.

- `validate(state)` returns `[{"field": "connection.authorized", "message": ...}]`.
- `merge_patch(target, patch)` is RFC 7386; it never changes its inputs.
- `query(state, path)` follows `a.b[0].c[slug=x]` and raises `QueryError`
  naming the path when it does not resolve to exactly one value.
- `resolve(value, root)` loads a case's `stub_state` (a name, or a map with
  `base` and `patch`), applies the patch and validates the result.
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
_CONNECTION_OPTIONAL = {"reachable": "bool", "server": "str"}
SERVERS = ("plugin", "developer")


class QueryError(Exception):
    """A query that is malformed or does not resolve to exactly one value."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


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
        server = (connection or {}).get("server", "plugin")
        if isinstance(server, str) and server not in SERVERS:
            out.append(
                {
                    "field": "connection.server",
                    "message": f"must be one of {', '.join(SERVERS)}",
                }
            )
    if isinstance(top.get("user"), dict):
        _check_map(out, "user", top["user"], {"username": "str"})
    if isinstance(top.get("organizations"), list):
        _check_list(out, "organizations", top["organizations"], _check_organization)
    if "known_languages" in top:
        _check_list(out, "known_languages", top["known_languages"], _check_string)
    if "confirmations" in top:
        _check_list(out, "confirmations", top["confirmations"], _check_confirmation)
        _check_unique_ids(out, top["confirmations"])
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
SELECTOR_FIELDS = ("slug",)


def _parse(path: str) -> List[Segment]:
    """Split a path into field names, indexes and `(field, value)` selectors."""
    if not path:
        raise QueryError(path, "empty path")
    segments: List[Segment] = []
    pos = 0
    expect_name = True
    while pos < len(path):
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
        if inner.isdigit():
            segments.append(int(inner))
        elif selector:
            field, value = selector.group(1), selector.group(2)
            if field not in SELECTOR_FIELDS:
                raise QueryError(
                    path,
                    f"selectors work on {', '.join(SELECTOR_FIELDS)} only, not {field}",
                )
            segments.append((field, value))
        else:
            raise QueryError(path, f"[{inner}] is neither an index nor a selector")
        pos = bracket.end()
    return segments


def query(state: Any, path: str) -> Any:
    """Return the one value `path` points at, or raise `QueryError`."""
    value = state
    for segment in _parse(path):
        if isinstance(segment, str):
            if not isinstance(value, dict) or segment not in value:
                raise QueryError(path, f"no field {segment}")
            value = value[segment]
        elif isinstance(segment, int):
            if not isinstance(value, list):
                raise QueryError(path, f"[{segment}] needs a list")
            if segment >= len(value):
                raise QueryError(
                    path, f"no element [{segment}], the list has {len(value)}"
                )
            value = value[segment]
        else:
            field, wanted = segment
            if not isinstance(value, list):
                raise QueryError(path, f"[{field}={wanted}] needs a list")
            found = [
                item
                for item in value
                if isinstance(item, dict) and item.get(field) == wanted
            ]
            if not found:
                raise QueryError(path, f"no element with {field}={wanted}")
            if len(found) > 1:
                raise QueryError(
                    path,
                    f"[{field}={wanted}] matches {len(found)} elements, expected one",
                )
            value = found[0]
    return value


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

    `value` is a state name, or a map with `base` and an optional `patch`.
    Returns the resulting state and the problems, each with a `field` that
    starts at `stub_state`.
    """
    root = root or ROOT
    if isinstance(value, str):
        state, problems = _load_file(root, value, "stub_state")
        patch: Any = None
    elif isinstance(value, dict) and isinstance(value.get("base"), str):
        state, problems = _load_file(root, value["base"], "stub_state.base")
        patch = value.get("patch")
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
