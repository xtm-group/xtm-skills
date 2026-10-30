"""Eval case schema, loading, validation and selection.

Dev tooling; never shipped. `load(selection)` reads the case files under
`evals/cases/<spec>/`, validates every selected case before anything runs, and
returns `{"cases": [...], "problems": [...], "warnings": [...]}`. A problem is
`{"file": "evals/cases/001/x.yaml", "field": "developer[1].when", "message": "..."}`.

Selection keys: `ids`, `specs`, `frs` (`NNN:FR-x`), `stories` (`NNN:US-x`). The
values of one key are alternatives; different keys all have to match; no key
selects every case.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set

import yaml

from evals import matrix, stubstate
from evals.graders import file_content, stub_calls
from evals.graders.log import RECORD_FILTERS
from evals.stubs.server import default_registry

Problem = Dict[str, str]

ROOT = Path(__file__).resolve().parents[2]

REQUIRED = (
    "id",
    "spec",
    "frs",
    "user_story",
    "status",
    "fixture",
    "stub_state",
    "developer",
    "graders",
)
OPTIONAL = (
    "plugins",
    "paths",
    "single_turn",
    "timeout_s",
    "secrets",
    "local_browser",
    "fake_installers",
    "fake_native_cli",
    "scenario",
    "main_flow",
    "path_exception",
    "measures",
)
FAKE_INSTALLERS = ("npm", "yarn", "pnpm", "bun", "pip", "poetry", "uv", "pipenv")
FAKE_NATIVE_CLIS = ("txjs-cli",)
FAKE_NATIVE_FIELDS = ("cli", "project", "resource", "version")
PROJECT_RE = re.compile(r"^[^/\s]+/[^/\s]+$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
LOCAL_BROWSER_FIELDS = ("dir", "playwright", "browsers")
STATUSES = ("active", "pending")

MESSAGE_FIELDS = (
    "say",
    "when",
    "approves",
    "stub_change",
    "stub_set",
    "on_path",
    "graders",
)
# Fields that only make sense on a reply in a conversation, never on a prompt.
REPLY_ONLY = ("when", "approves", "stub_change", "stub_set", "on_path")

GRADER_TYPES = (
    "files",
    "file_content",
    "stub_calls",
    "stub_state",
    "log",
    "commands",
    "skills",
    "text",
    "plugins",
    "fake_tx",
    "fake_native",
)
# The options each grader reads; anything else is a typo that the grader would
# ignore, which can turn a check into a pass.
GRADER_KEYS: Dict[str, Sequence[str]] = {
    "files": ("none", "only", "exact", "turn"),
    "file_content": file_content.FIELDS,
    "stub_calls": stub_calls.FIELDS,
    "stub_state": ("query", "equals", "count", "contains", "absent"),
    "log": (
        "log",
        "pattern",
        "install",
        "turn",
        "made",
        "count",
        "record",
        *RECORD_FILTERS,
    ),
    "commands": (
        "source",
        "pattern",
        "install",
        "turn",
        "made",
        "count",
        *RECORD_FILTERS,
    ),
    "skills": ("first", "order", "not_started"),
    "text": ("turn", "contains", "not_contains", "matches"),
    "plugins": ("loaded", "only"),
    # the record filters a fake `tx` record holds
    "fake_tx": ("pattern", "turn", "made", "count", "write", "exit"),
    "fake_native": (
        "pattern",
        "turn",
        "made",
        "count",
        "write",
        "exit",
        "files",
        "credentials",
    ),
}
# Graders that decide on the state after the run; `text` only judges the answer.
STATE_GRADERS = (
    "files",
    "file_content",
    "stub_calls",
    "stub_state",
    "log",
    "commands",
    "skills",
    "fake_tx",
    "fake_native",
)

ID_RE = re.compile(r"^EV-(\d{3})-(\d{2})$")
SPEC_RE = re.compile(r"^\d{3}$")
FR_RE = re.compile(r"^FR-\d+$")
STORY_RE = re.compile(r"^US-\d+$")


def _kind(value: Any) -> str:
    return type(value).__name__


class _Checker:
    """Collects the problems of one case file."""

    def __init__(self, root: Path, file: str, spec: str) -> None:
        self.root = root
        self.file = file
        self.spec = spec
        self.problems: List[Problem] = []

    def add(self, field: str, message: str) -> None:
        self.problems.append({"file": self.file, "field": field, "message": message})

    def string(
        self, data: Mapping[str, Any], key: str, field: Optional[str] = None
    ) -> bool:
        value = data.get(key)
        if isinstance(value, str) and value:
            return True
        self.add(field or key, f"must be a non-empty string, got {_kind(value)}")
        return False


def _is_ignored(fixture: Path, name: str) -> bool:
    """Whether the fixture's own `.gitignore` ignores the path `name`."""
    ignore = fixture / ".gitignore"
    if not ignore.is_file():
        return False
    for raw in ignore.read_text(encoding="utf-8").splitlines():
        pattern = raw.strip()
        if not pattern or pattern.startswith(("#", "!")):
            continue
        pattern = pattern.lstrip("/").rstrip("/")
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(Path(name).name, pattern):
            return True
    return False


def _check_stub_state(chk: _Checker, value: Any) -> Any:
    """Check a case's `stub_state`; return the state it resolves to, or None."""
    start = len(chk.problems)
    states = chk.root / "evals" / "stub-states"
    if isinstance(value, str):
        if not value or not (states / f"{value}.json").is_file():
            chk.add(
                "stub_state",
                f"stub state file evals/stub-states/{value}.json does not exist",
            )
            return None
        return _check_stub_state_schema(chk, value)
    if not isinstance(value, dict):
        chk.add(
            "stub_state",
            f"must be a name or a map with base and patch, got {_kind(value)}",
        )
        return None
    for key in value:
        if key not in ("base", "patch", "set"):
            chk.add(f"stub_state.{key}", "unknown field")
    base = value.get("base")
    if not isinstance(base, str) or not base:
        chk.add("stub_state.base", "must be the name of a stub state")
    elif not (states / f"{base}.json").is_file():
        chk.add(
            "stub_state.base",
            f"stub state file evals/stub-states/{base}.json does not exist",
        )
    if "patch" in value and not isinstance(value["patch"], dict):
        chk.add("stub_state.patch", "must be a map")
    if "set" in value:
        _check_set(chk, value["set"], "stub_state.set")
    if len(chk.problems) == start:
        return _check_stub_state_schema(chk, value)
    return None


def _check_set(chk: _Checker, value: Any, field: str) -> None:
    """Check a list of `{path, value}` entries, as far as the state is not needed."""
    if not isinstance(value, list):
        chk.add(field, f"must be a list of path and value maps, got {_kind(value)}")
        return
    for index, entry in enumerate(value):
        where = f"{field}[{index}]"
        if not isinstance(entry, dict):
            chk.add(where, "must be a map with path and value")
            continue
        for key in entry:
            if key not in ("path", "value"):
                chk.add(f"{where}.{key}", "unknown field")
        path = entry.get("path")
        if not isinstance(path, str):
            chk.add(f"{where}.path", "must be a path string")
        if "value" not in entry:
            chk.add(f"{where}.value", "required, null deletes the field")
        elif isinstance(path, str):
            try:
                stubstate.set_segments(path, entry["value"])
            except stubstate.QueryError as error:
                chk.add(f"{where}.path", error.message)


def _check_stub_state_schema(chk: _Checker, value: Any) -> Any:
    state, problems = stubstate.resolve(value, chk.root)
    for problem in problems:
        chk.add(problem["field"], problem["message"])
    return state


def _check_reply_sets(
    chk: _Checker,
    developer: Sequence[Mapping[str, Any]],
    state: Any,
    paths: Sequence[str],
) -> None:
    """Play the replies' stub edits in order on the case's state, once per path.

    A path skips the replies of another path, as a run does. A `stub_set` path that
    is not in the state then fails here, not in a paid run.
    """
    for path in paths:
        current = state
        for index, message in enumerate(developer[1:], start=1):
            if message.get("on_path", path) != path:
                continue
            if message.get("stub_change"):
                current = stubstate.merge_patch(current, message["stub_change"])
            for number, entry in enumerate(message.get("stub_set") or []):
                try:
                    current = stubstate.set_path(current, entry["path"], entry["value"])
                except stubstate.QueryError as error:
                    where = f"developer[{index}].stub_set[{number}].path"
                    chk.add(where, f"{error.message} (path {path})")
                    return


def _leaves_its_folder(path: str) -> bool:
    """Whether a relative path is absolute (either style) or goes up with `..`."""
    return bool(PureWindowsPath(path).anchor) or ".." in re.split(r"[\\/]", path)


def _check_local_browser(chk: _Checker, value: Any) -> None:
    if not isinstance(value, dict):
        chk.add("local_browser", "must be a map with dir, playwright and browsers")
        return
    for key in value:
        if key not in LOCAL_BROWSER_FIELDS:
            chk.add(f"local_browser.{key}", "unknown field")
    if chk.string(value, "dir", "local_browser.dir"):
        if _leaves_its_folder(value["dir"]):
            chk.add("local_browser.dir", "must be relative to the run's home, no ..")
    chk.string(value, "playwright", "local_browser.playwright")
    browsers = value.get("browsers")
    if not isinstance(browsers, list):
        chk.add("local_browser.browsers", "must be a list of folder names")
        return
    for index, entry in enumerate(browsers):
        if (
            not isinstance(entry, str)
            or entry in ("", ".", "..")
            or re.search(r"[\\/]", entry)
        ):
            chk.add(f"local_browser.browsers[{index}]", "must be a plain folder name")


def _check_fake_installers(chk: _Checker, value: Any) -> None:
    if not isinstance(value, list):
        chk.add("fake_installers", f"must be a list of tool names, got {_kind(value)}")
        return
    for index, name in enumerate(value):
        if name not in FAKE_INSTALLERS:
            chk.add(
                f"fake_installers[{index}]",
                f"must be one of {', '.join(FAKE_INSTALLERS)}, got {name!r}",
            )


def _check_fake_native_cli(chk: _Checker, value: Any) -> None:
    if not isinstance(value, dict):
        chk.add("fake_native_cli", f"must be a map, got {_kind(value)}")
        return
    for key in value:
        if key not in FAKE_NATIVE_FIELDS:
            chk.add(f"fake_native_cli.{key}", "unknown field")
    if value.get("cli") not in FAKE_NATIVE_CLIS:
        chk.add(
            "fake_native_cli.cli",
            f"must be one of {', '.join(FAKE_NATIVE_CLIS)}, got {value.get('cli')!r}",
        )
    project = value.get("project")
    if not isinstance(project, str) or not PROJECT_RE.match(project):
        chk.add("fake_native_cli.project", f"must be <org>/<project>, got {project!r}")
    if "resource" in value:
        chk.string(value, "resource", "fake_native_cli.resource")
    version = value.get("version")
    if "version" in value and not (
        isinstance(version, str) and VERSION_RE.match(version)
    ):
        chk.add("fake_native_cli.version", f"must be x.y.z, got {version!r}")


def _check_secrets(chk: _Checker, value: Any, fixture: Optional[Path]) -> None:
    if not isinstance(value, list):
        chk.add("secrets", f"must be a list, got {_kind(value)}")
        return
    names: Set[str] = set()
    for index, entry in enumerate(value):
        base = f"secrets[{index}]"
        if not isinstance(entry, dict):
            chk.add(base, "must be a map")
            continue
        for key in entry:
            if key not in ("name", "file", "line", "env"):
                chk.add(f"{base}.{key}", "unknown field")
        if chk.string(entry, "name", f"{base}.name"):
            if entry["name"] in names:
                chk.add(f"{base}.name", f"duplicate secret name {entry['name']}")
            names.add(entry["name"])
        has_file, has_env = "file" in entry, "env" in entry
        if has_file == has_env:
            chk.add(base, "needs exactly one of file and env")
        elif has_env:
            chk.string(entry, "env", f"{base}.env")
        else:
            if not chk.string(entry, "file", f"{base}.file"):
                continue
            line = entry.get("line")
            if not isinstance(line, str) or "{value}" not in line:
                chk.add(f"{base}.line", "must be a string holding {value}")
            if fixture is not None and not _is_ignored(fixture, entry["file"]):
                chk.add(
                    f"{base}.file",
                    f"{entry['file']} is not git-ignored in fixture {fixture.name}",
                )


def _check_grader(chk: _Checker, grader: Any, field: str) -> None:
    if not isinstance(grader, dict):
        chk.add(field, "must be a map")
        return
    kind = grader.get("type")
    if not isinstance(kind, str) or kind not in GRADER_TYPES:
        shown = kind if isinstance(kind, str) else _kind(kind)
        chk.add(f"{field}.type", f"unknown grader type {shown}")
        return
    for key in grader:
        if key != "type" and key not in GRADER_KEYS[kind]:
            chk.add(f"{field}.{key}", f"unknown option for a {kind} grader")
    if kind == "files":
        _check_files_grader(chk, grader, field)
    elif kind == "file_content":
        _check_file_content_grader(chk, grader, field)
    elif kind == "stub_calls":
        _check_stub_calls_grader(chk, grader, field)
    elif kind == "log" and "record" in grader:
        if not isinstance(grader["record"], dict) or not grader["record"]:
            chk.add(f"{field}.record", "must be a map of record field to value")
        elif grader.get("log") == "bash":
            chk.add(f"{field}.record", "applies to fake CLI records, not to log bash")


def _check_stub_calls_grader(chk: _Checker, grader: Dict[str, Any], field: str) -> None:
    tool = grader.get("tool")
    by_write = "write_tools" in grader
    if by_write:
        if grader["write_tools"] is not True:
            chk.add(f"{field}.write_tools", "must be true")
        if "tool" in grader:
            chk.add(f"{field}.tool", "write_tools takes the place of tool")
    elif not isinstance(tool, str):
        chk.add(f"{field}.tool", "must be a tool name, or * for any stub tool")
    elif tool != stub_calls.ANY_TOOL:
        registry = default_registry()
        if registry.get(tool) is None and not registry.is_pseudo(tool):
            chk.add(f"{field}.tool", f"{tool!r} is not a registered stub tool")
    if by_write or tool == stub_calls.ANY_TOOL:
        which = "write_tools" if by_write else 'tool "*"'
        takes = [
            k
            for k in stub_calls.ANY_TOOL_FIELDS
            if k not in ("type", "tool", "write_tools")
        ]
        for key in grader:
            if key in stub_calls.FIELDS and key not in stub_calls.ANY_TOOL_FIELDS:
                chk.add(
                    f"{field}.{key}",
                    f"{which} takes only {', '.join(takes)}, not {key}",
                )
    if "result_keys" not in grader:
        return
    keys = grader["result_keys"]
    if not isinstance(keys, dict):
        chk.add(f"{field}.result_keys", "must be a map of path to list of keys")
        return
    for path, wanted in keys.items():
        where = f"{field}.result_keys.{path}"
        try:
            stub_calls.parse_result_path(str(path))
        except ValueError as err:
            chk.add(where, f"bad path: {err}")
        if not isinstance(wanted, list) or not all(isinstance(k, str) for k in wanted):
            chk.add(where, "must be a list of strings")
        elif len(set(wanted)) != len(wanted):
            chk.add(where, "must not repeat a key")


def _check_file_content_grader(
    chk: _Checker, grader: Dict[str, Any], field: str
) -> None:
    if chk.string(grader, "path", f"{field}.path") and _leaves_its_folder(
        grader["path"]
    ):
        chk.add(f"{field}.path", "must be relative to the repo copy, no ..")
    checks = [k for k in ("json", "contains", "not_contains") if k in grader]
    if not checks:
        chk.add(field, "file_content needs one of json, contains and not_contains")
    for key in checks:
        if key != "json":
            chk.string(grader, key, f"{field}.{key}")
        elif not isinstance(grader[key], list):
            chk.add(f"{field}.json", "must be a list of checks")
        else:
            for index, entry in enumerate(grader[key]):
                _check_json_entry(chk, entry, f"{field}.json[{index}]")


def _check_json_entry(chk: _Checker, entry: Any, field: str) -> None:
    if not isinstance(entry, dict):
        chk.add(field, "must be a map")
        return
    query = entry.get("query")
    if not isinstance(query, str):
        chk.add(f"{field}.query", f"must be a string, got {_kind(query)}")
    elif query:
        try:
            stubstate.parse(query)
        except stubstate.QueryError as err:
            chk.add(f"{field}.query", f"bad path: {err.message}")
    for key in entry:
        if key != "query" and key not in file_content.JSON_CHECKS:
            chk.add(f"{field}.{key}", "unknown option for a json check")
    modes = [key for key in file_content.JSON_CHECKS if key in entry]
    if len(modes) != 1:
        chk.add(
            field, "needs exactly one of equals, absent, matches, not_matches, keys"
        )
    if "absent" in entry and entry["absent"] is not True:
        chk.add(f"{field}.absent", "must be true")
    if "keys" in entry and not (
        isinstance(entry["keys"], list)
        and all(isinstance(key, str) for key in entry["keys"])
    ):
        chk.add(f"{field}.keys", "must be a list of strings")
    for key in ("matches", "not_matches"):
        if key not in entry:
            continue
        try:
            re.compile(entry[key])
        except (re.error, TypeError) as err:
            chk.add(f"{field}.{key}", f"must be a regular expression: {err}")


def _check_files_grader(chk: _Checker, grader: Dict[str, Any], field: str) -> None:
    modes = [key for key in ("none", "only", "exact") if key in grader]
    if len(modes) != 1:
        chk.add(field, "files needs exactly one of none, only and exact")
        return
    mode = modes[0]
    value = grader[mode]
    if mode == "none":
        if value is not True:
            chk.add(f"{field}.none", "must be true")
    elif mode == "only":
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            chk.add(f"{field}.only", "must be a list of globs")
    else:
        if not isinstance(value, dict):
            chk.add(f"{field}.exact", "must be a map of path to expected file or null")
            return
        expected = chk.root / "evals" / "cases" / chk.spec / "expected"
        for path, source in value.items():
            if source is None:
                continue
            if not isinstance(source, str) or not (expected / source).is_file():
                chk.add(
                    f"{field}.exact.{path}",
                    f"expected file evals/cases/{chk.spec}/expected/{source} does not exist",
                )


def _check_graders(chk: _Checker, value: Any, field: str) -> List[str]:
    """Check a grader list; return the types it holds."""
    if not isinstance(value, list):
        chk.add(field, f"must be a list, got {_kind(value)}")
        return []
    for index, grader in enumerate(value):
        _check_grader(chk, grader, f"{field}[{index}]")
    return [
        g["type"]
        for g in value
        if isinstance(g, dict) and isinstance(g.get("type"), str)
    ]


def _has_state(types: Sequence[str]) -> bool:
    return any(kind in STATE_GRADERS for kind in types)


def _check_developer(chk: _Checker, case: Mapping[str, Any]) -> None:
    developer = case.get("developer")
    if not isinstance(developer, list) or not developer:
        chk.add("developer", "must be a non-empty list of messages")
        return
    single_turn = case.get("single_turn") is True
    case_paths = case.get("paths", ["-"])
    if not isinstance(case_paths, list):
        case_paths = []  # reported as a `paths` problem
    case_types: List[str] = []
    if isinstance(case.get("graders"), list):
        case_types = [
            g["type"]
            for g in case["graders"]
            if isinstance(g, dict) and isinstance(g.get("type"), str)
        ]
    for index, message in enumerate(developer):
        field = f"developer[{index}]"
        if not isinstance(message, dict):
            chk.add(field, "must be a map")
            continue
        own_types: List[str] = []
        for key, value in message.items():
            if key == "say":
                continue
            if single_turn and key in REPLY_ONLY:
                chk.add(
                    f"{field}.{key}", "not allowed on a prompt of a single-turn case"
                )
            elif key == "graders":
                if not single_turn:
                    chk.add(
                        f"{field}.graders", "message graders need single_turn: true"
                    )
                else:
                    own_types = _check_graders(chk, value, f"{field}.graders")
            elif key not in MESSAGE_FIELDS:
                chk.add(f"{field}.{key}", "unknown field")
        chk.string(message, "say", f"{field}.say")
        if single_turn:
            if not _has_state(case_types + own_types) and isinstance(
                case.get("graders"), list
            ):
                chk.add(
                    f"{field}.graders",
                    "no grader on state for this prompt: it would be graded only on the text shown",
                )
            continue
        _check_reply(chk, message, field, first=index == 0)
        if "on_path" in message and message["on_path"] not in case_paths:
            chk.add(
                f"{field}.on_path",
                f"must be one of the case's paths {case_paths}, got {message['on_path']!r}",
            )
    if not single_turn and isinstance(case.get("graders"), list):
        if not _has_state(case_types):
            chk.add(
                "graders",
                "no grader on state (files, stub_calls, stub_state, log, commands or "
                "skills): the case would be graded only on the text shown",
            )


def _check_reply(
    chk: _Checker, message: Mapping[str, Any], field: str, first: bool
) -> None:
    if first:
        for key in ("when", "approves", "on_path", "stub_set"):
            if key in message:
                chk.add(
                    f"{field}.{key}",
                    "the first message is always sent: no when, approves, on_path "
                    "or stub_set",
                )
    else:
        pattern = message.get("when")
        if not isinstance(pattern, str) or not pattern:
            chk.add(f"{field}.when", "every reply after the first needs a when pattern")
        else:
            try:
                re.compile(pattern)
            except re.error as error:
                chk.add(
                    f"{field}.when",
                    f"does not compile as a regular expression: {error}",
                )
    if "approves" in message and not isinstance(message["approves"], bool):
        chk.add(f"{field}.approves", "must be true or false")
    if "stub_change" in message and not isinstance(message["stub_change"], dict):
        chk.add(f"{field}.stub_change", "must be a map (a JSON merge patch)")
    if "stub_set" in message:
        _check_set(chk, message["stub_set"], f"{field}.stub_set")


def _check_case(root: Path, file: str, folder_spec: str, data: Any) -> List[Problem]:
    chk = _Checker(root, file, folder_spec)
    if not isinstance(data, dict):
        chk.add("", "a case file must hold a map")
        return chk.problems
    for key in data:
        if key not in REQUIRED and key not in OPTIONAL:
            chk.add(str(key), "unknown field")
    for key in REQUIRED:
        if key not in data:
            chk.add(key, "required field is missing")

    case_id = data.get("id")
    if "id" in data and (not isinstance(case_id, str) or not ID_RE.match(case_id)):
        chk.add("id", "must look like EV-NNN-nn (three digits, dash, two digits)")
    spec = data.get("spec")
    if "spec" in data:
        if not isinstance(spec, str) or not SPEC_RE.match(spec):
            chk.add("spec", "must be a quoted three-digit string")
        elif spec != folder_spec:
            chk.add("spec", f"{spec} differs from the folder {folder_spec}")
    frs = data.get("frs")
    if "frs" in data and (
        not isinstance(frs, list)
        or not frs
        or not all(isinstance(x, str) and FR_RE.match(x) for x in frs)
    ):
        chk.add("frs", "must be a non-empty list of FR-n ids")
    story = data.get("user_story")
    if "user_story" in data and (
        not isinstance(story, str) or not STORY_RE.match(story)
    ):
        chk.add("user_story", "must look like US-n")
    status = data.get("status")
    if "status" in data and status not in STATUSES:
        chk.add("status", "must be active or pending")

    fixture_dir: Optional[Path] = None
    if "fixture" in data:
        name = data["fixture"]
        candidate = (
            root / "evals" / "fixtures" / name
            if isinstance(name, str) and name
            else None
        )
        if candidate is None or not candidate.is_dir():
            chk.add("fixture", f"fixture folder evals/fixtures/{name} does not exist")
        else:
            fixture_dir = candidate
    state = _check_stub_state(chk, data["stub_state"]) if "stub_state" in data else None

    plugins = data.get("plugins", ["plugin"])
    if not isinstance(plugins, list) or not all(
        isinstance(p, str) and p for p in plugins
    ):
        chk.add("plugins", "must be a list of plugin names")
    else:
        for index, name in enumerate(plugins):
            if name != "plugin" and not (root / "evals" / "plugins" / name).is_dir():
                chk.add(
                    f"plugins[{index}]",
                    f"test-only plugin evals/plugins/{name} does not exist",
                )
    for field, message in matrix.validate(data):
        chk.add(field, message)
    if "single_turn" in data and not isinstance(data["single_turn"], bool):
        chk.add("single_turn", "must be true or false")
    timeout = data.get("timeout_s")
    if "timeout_s" in data and (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or timeout <= 0
    ):
        chk.add("timeout_s", "must be a positive number of seconds")
    if "secrets" in data:
        _check_secrets(chk, data["secrets"], fixture_dir)
    if "local_browser" in data:
        _check_local_browser(chk, data["local_browser"])
    if "fake_installers" in data:
        _check_fake_installers(chk, data["fake_installers"])
    if "fake_native_cli" in data:
        _check_fake_native_cli(chk, data["fake_native_cli"])

    if "graders" in data:
        _check_graders(chk, data["graders"], "graders")
    if "developer" in data:
        _check_developer(chk, data)
    if not chk.problems:
        _check_reply_sets(chk, data["developer"], state, data.get("paths", ["-"]))
    return chk.problems


def _normalize(data: Dict[str, Any], file: str) -> Dict[str, Any]:
    case = dict(data)
    case.setdefault("plugins", ["plugin"])
    case.setdefault("paths", matrix.default_paths(case))
    case.setdefault("main_flow", False)
    case.setdefault("scenario", None)
    case.setdefault("path_exception", None)
    case.setdefault("measures", None)
    case.setdefault("single_turn", False)
    case.setdefault("timeout_s", None)
    case.setdefault("secrets", [])
    case["file"] = file
    return case


def _as_list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, list) else [value]


def _case_files(root: Path, specs: Sequence[str]) -> List[Path]:
    base = root / "evals" / "cases"
    if not base.is_dir():
        return []
    folders = sorted(p for p in base.iterdir() if p.is_dir())
    if specs:
        folders = [p for p in folders if p.name in specs]
    files: List[Path] = []
    for folder in folders:
        files.extend(
            path
            for path in sorted(folder.rglob("*.yaml"))
            if "expected" not in path.relative_to(folder).parts
        )
    return files


def _matches(case: Mapping[str, Any], selection: Mapping[str, Sequence[str]]) -> bool:
    ids = selection.get("ids") or []
    if ids and case["id"] not in ids:
        return False
    specs = selection.get("specs") or []
    if specs and case["spec"] not in specs:
        return False
    frs = selection.get("frs") or []
    if frs and not any(
        case["spec"] == s and fr in case["frs"]
        for s, _, fr in (v.partition(":") for v in frs)
    ):
        return False
    stories = selection.get("stories") or []
    if stories and not any(
        case["spec"] == s and case["user_story"] == us
        for s, _, us in (v.partition(":") for v in stories)
    ):
        return False
    return True


def _check_selection(selection: Mapping[str, Sequence[str]]) -> List[Problem]:
    problems: List[Problem] = []
    for key, pattern in (("frs", FR_RE), ("stories", STORY_RE)):
        for value in selection.get(key) or []:
            spec, _, item = value.partition(":")
            if not SPEC_RE.match(spec) or not pattern.match(item):
                shape = "NNN:FR-x" if key == "frs" else "NNN:US-x"
                problems.append(
                    {
                        "file": "",
                        "field": key,
                        "message": f"{value!r} must look like {shape}",
                    }
                )
    for value in selection.get("specs") or []:
        if not SPEC_RE.match(value):
            problems.append(
                {
                    "file": "",
                    "field": "specs",
                    "message": f"{value!r} must be a three-digit spec number",
                }
            )
    return problems


def load(selection: Mapping[str, Any], root: Optional[Path] = None) -> Dict[str, Any]:
    """Load, validate and select cases.

    Only the case files of the selected specs are read. Every problem found is
    returned; `cases` holds the valid selected cases.
    """
    root = root or ROOT
    problems: List[Problem] = _check_selection(selection)
    warnings: List[str] = []
    specs = list(selection.get("specs") or [])

    parsed: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    measured: Dict[str, str] = {}
    for path in _case_files(root, specs):
        file = path.relative_to(root).as_posix()
        folder_spec = path.relative_to(root / "evals" / "cases").parts[0]
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError) as error:
            problems.append(
                {"file": file, "field": "", "message": f"cannot read the file: {error}"}
            )
            continue
        found = _check_case(root, file, folder_spec, data)
        case_id = data.get("id") if isinstance(data, dict) else None
        if isinstance(case_id, str) and ID_RE.match(case_id):
            if case_id in seen:
                found.append(
                    {
                        "file": file,
                        "field": "id",
                        "message": f"{case_id} is already used by {seen[case_id]}",
                    }
                )
            else:
                seen[case_id] = file
        measures = data.get("measures") if isinstance(data, dict) else None
        operation = measures.get("operation") if isinstance(measures, dict) else None
        if isinstance(operation, str):
            if operation in measured:
                found.append(
                    {
                        "file": file,
                        "field": "measures.operation",
                        "message": f"{operation} is already measured by {measured[operation]}",
                    }
                )
            else:
                measured[operation] = file
        if not found and isinstance(data, dict):
            parsed.append(_normalize(data, file))
        problems.extend(found)

    selected = [case for case in parsed if _matches(case, selection)]
    for value in selection.get("ids") or []:
        if value not in seen:
            problems.append(
                {"file": "", "field": "ids", "message": f"no case has the id {value}"}
            )
    for key, field in (("frs", "frs"), ("stories", "stories")):
        for value in selection.get(key) or []:
            spec, _, item = value.partition(":")
            listed = "frs" if key == "frs" else "user_story"
            if not any(
                case["spec"] == spec and item in _as_list(case[listed])
                for case in parsed
            ):
                problems.append(
                    {"file": "", "field": field, "message": f"no case lists {value}"}
                )
    for spec in specs:
        if not any(case["spec"] == spec for case in parsed) and not any(
            p["file"].startswith(f"evals/cases/{spec}/") for p in problems
        ):
            warnings.append(f"spec {spec} has no eval cases")
    return {"cases": selected, "problems": problems, "warnings": warnings}
