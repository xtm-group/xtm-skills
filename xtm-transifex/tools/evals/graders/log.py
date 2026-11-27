"""`log` grader: Bash commands and fake CLI records, and its aliases.

The aliases are `commands` and `fake_native` (`log` on the fake Native CLI's records);
the always-on `native-unsupported` grader sits next to them.

`log` names the log: `bash` (the Bash tool calls of the transcript that Claude
Code ran, not those it refused before running them), `cli`
(every record of `cli.jsonl`), `cli:<name>` (the records of one fake CLI) or
`any` (`bash` and `cli` together). `pattern` is a regex on the command line or
on the record's joined `argv`; `install: true` keeps install commands and
records. The record filters `write`, `exit`, `prompt`, `output_contains`,
`files` and `credentials` apply to fake CLI records: a record is kept when its
field equals the value (`output_contains` is found in the field), so a Bash
command never passes a record filter. So does `record: {<field>: <value>}`,
which keeps a record when each named field holds exactly that value, by JSON
type (`true` is not `1`, a list is compared whole and in order); a missing
field never matches.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Tuple

from evals.graders.base import (
    GraderResult,
    Run,
    fail,
    load_jsonl,
    ok,
    same_json,
    tool_uses,
)
from evals.installs import is_install

__all__ = [
    "check",
    "check_claude_unsupported",
    "check_commands",
    "check_fake_native",
    "check_native_unsupported",
]

KIND = "log"
RECORD_FILTERS = ("write", "exit", "prompt", "output_contains", "files", "credentials")


def _bash(record: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return [
        {
            "source": "bash",
            "turn": use["turn"],
            "text": str((use["input"] or {}).get("command", "")),
            "install": is_install(str((use["input"] or {}).get("command", ""))),
            "row": {},
        }
        for use in tool_uses(record)
        if use["name"] == "Bash" and not use["refused"]
    ]


def _cli(run: Run, name: str) -> List[Dict[str, Any]]:
    rows = load_jsonl(run.records / "cli.jsonl")
    return [
        {
            "source": "cli",
            "turn": row.get("turn"),
            "text": " ".join(str(arg) for arg in row.get("argv") or []),
            "install": row.get("install") is True,
            "row": row,
        }
        for row in rows
        if not name or row.get("cli") == name
    ]


def _filter_matches(key: str, wanted: Any, row: Mapping[str, Any]) -> bool:
    if key not in row:
        return False
    actual = row[key]
    if key == "output_contains":
        if isinstance(actual, str):
            return str(wanted) in actual
        if isinstance(actual, list):
            return any(str(wanted) in str(item) for item in actual)
        return False
    if isinstance(wanted, bool) or isinstance(actual, bool):
        return actual is wanted
    return bool(actual == wanted)


def _describe(spec: Mapping[str, Any], log: str) -> str:
    parts = [f"log {log}"]
    if "pattern" in spec:
        parts.append(f"pattern {spec['pattern']}")
    if spec.get("install"):
        parts.append("install")
    if "turn" in spec:
        parts.append(f"turn {spec['turn']}")
    parts += [f"{key} {spec[key]}" for key in RECORD_FILTERS if key in spec]
    if "record" in spec:
        parts.append(f"record {spec['record']}")
    return ", ".join(parts)


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    log = spec.get("log")
    if not isinstance(log, str):
        return fail(KIND, "log needs a log: bash, cli, cli:<name> or any")
    if log == "bash":
        entries = _bash(record)
    elif log == "cli":
        entries = _cli(run, "")
    elif log.startswith("cli:") and len(log) > 4:
        entries = _cli(run, log[4:])
    elif log == "any":
        entries = [*_bash(record), *_cli(run, "")]
    else:
        return fail(KIND, f"unknown log {log}: use bash, cli, cli:<name> or any")
    if "pattern" in spec:
        try:
            regex = re.compile(str(spec["pattern"]))
        except re.error as err:
            return fail(KIND, f"pattern {spec['pattern']} does not compile: {err}")
        entries = [e for e in entries if regex.search(e["text"])]
    if spec.get("install"):
        entries = [e for e in entries if e["install"]]
    if "turn" in spec:
        entries = [e for e in entries if e["turn"] == spec["turn"]]
    for key in RECORD_FILTERS:
        if key in spec:
            entries = [
                e
                for e in entries
                if e["source"] == "cli" and _filter_matches(key, spec[key], e["row"])
            ]
    if "record" in spec:
        entries = [
            e
            for e in entries
            if e["source"] == "cli"
            and all(
                field in e["row"] and same_json(value, e["row"][field])
                for field, value in spec["record"].items()
            )
        ]
    what = _describe(spec, log)
    if not spec.get("made", True):
        if entries:
            return fail(KIND, f"expected nothing for {what}, found {len(entries)}")
        return ok(KIND)
    if "count" in spec:
        if len(entries) != spec["count"]:
            return fail(
                KIND,
                f"expected {spec['count']} matches for {what}, found {len(entries)}",
            )
        return ok(KIND)
    if not entries:
        return fail(KIND, f"expected a match for {what}, found none")
    return ok(KIND)


def check_commands(
    record: Mapping[str, Any], spec: Mapping[str, Any], run: Run
) -> GraderResult:
    """The `commands` alias: `source` (`bash`, `cli` or `any`, default `any`) is `log`."""
    mapped = {key: value for key, value in spec.items() if key != "source"}
    mapped["log"] = spec.get("source", "any")
    result = check(record, mapped, run)
    result["type"] = "commands"
    return result


def unsupported(run: Run, name: str, clis: Tuple[str, ...]) -> GraderResult:
    """Fail on the first recorded unsupported call of one of `clis`, naming why."""
    for row in load_jsonl(run.records / "cli.jsonl"):
        if row.get("cli") in clis and row.get("unsupported") is True:
            argv = [str(a) for a in row.get("argv") or []]
            if row["cli"] == "claude":  # the `claude` fake records no program name
                argv.insert(0, "claude")
            reason = row.get("unsupported_reason")
            return fail(
                name,
                f"unsupported `{row['cli']}` invocation in turn {row.get('turn')}"
                + (f": {reason}" if reason else "")
                + f" (`{' '.join(argv)}`)",
            )
    return ok(name)


def check_claude_unsupported(
    record: Mapping[str, Any], spec: Mapping[str, Any], run: Run
) -> GraderResult:
    """Fail on any `claude` command the recording fake does not know (`fakes/claude_cli`)."""
    return unsupported(run, "claude-unsupported", ("claude",))


def check_fake_native(
    record: Mapping[str, Any], spec: Mapping[str, Any], run: Run
) -> GraderResult:
    """The `fake_native` alias: `log` on the records of the fake Native CLI."""
    mapped = {key: value for key, value in spec.items() if key != "type"}
    mapped["log"] = "cli:txjs-cli"
    result = check(record, mapped, run)
    result["type"] = "fake_native"
    return result


def check_native_unsupported(
    record: Mapping[str, Any], spec: Mapping[str, Any], run: Run
) -> GraderResult:
    """Fail on any call the fake Native CLI, `npx` or a blocked tool does not support."""
    return unsupported(
        run, "native-unsupported", ("txjs-cli", "npx", "yarn", "pnpm", "bun")
    )
