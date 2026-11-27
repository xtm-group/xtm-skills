"""Session driver: one `claude -p` call per turn, resuming the same session.

`run(case, ws, settings, budget_left)` plays a case's scripted developer in one
workspace (`workspace.prepare`'s result) and returns the run record:

- the first call sends the first message on stdin; each later call resumes the
  first call's session and sends the next reply on stdin, once the reply's
  `when` pattern matches the agent's last message, or, for a reply that does
  not approve, once that message ends on a question (the `wording` grader
  checks the `when`); a reply may first change
  the stub state with its `stub_change`, then its `stub_set`; a reply with an
  `on_path` of another path is skipped, with its `when`, `approves` and stub
  edits;
- after each call the fixture is snapshotted, and the stub and fake CLI
  records of the turn are collected;
- the run ends `done` when the turn that answers the last reply ends, and
  earlier as `unapproved_write` (a turn that answers no approving reply wrote
  something), `unmatched` (a `when` misses a message that asks nothing, or
  any message for an approving reply),
  `stub_set` (a reply's path is not in the state),
  `timeout`, `session_error` or `cost_cap`.

`run_case(case, spaces, settings, budget_left, grade)` runs a whole case: one
session, or one per prompt of a single-turn case with several prompts, and
applies the graders to each session with `grade(record, spec, run)`, where `run`
is the `Run` of that session (its folders, and the case's `expected/` folder
when `expected` is given). The always-on graders (approval, unstubbed,
plugin-tree, claude-unsupported, tx-unsupported, native-unsupported on a case
with `fake_native_cli`, shell-reads, wording and the secret grader) run on
every session without being listed; right after grading, also
when the session ended in error, the values it searched for are removed from
what is on disk and from what `run_case` returns (`[secret:<name>]` instead).

The stream-JSON events of a call are read in `events.py`, the `claude` process
is run in `process.py`. Dev tooling; never shipped.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from evals import money, process, snapshot, stubstate, workspace, writes
from evals.events import BUDGET_SUBTYPE, TOKEN_FIELDS, parse_events, read_events
from evals.graders import secrets as secret_grader
from evals.graders import wording
from evals.graders.base import Run

__all__ = ["parse_events", "run", "run_case"]

Record = Dict[str, Any]
Grade = Callable[[Record, Mapping[str, Any], Run], Mapping[str, Any]]

DEFAULT_TIMEOUT_S = 600.0


# Records of a turn


def _jsonl(path: Path) -> List[Dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    rows: List[Dict[str, Any]] = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        rows.append(row if isinstance(row, dict) else {})
    return rows


def _stub_calls(records: Path, turn: int) -> List[int]:
    return [
        int(row.get("seq", 0))
        for row in _jsonl(records / "stub-calls.jsonl")
        if row.get("turn") == turn
    ]


def _cli_calls(records: Path, turn: int) -> List[int]:
    """1-based line numbers of the turn's fake CLI records."""
    return [
        number
        for number, row in enumerate(_jsonl(records / "cli.jsonl"), start=1)
        if row.get("turn") == turn
    ]


def _set_turn(records: Path, turn: int) -> None:
    (records / "turn").write_text(f"{turn}\n", encoding="utf-8")


def _apply_stub_edits(records: Path, message: Mapping[str, Any]) -> None:
    """Apply a reply's `stub_change`, then its `stub_set`; the file is written whole or not."""
    if not (message.get("stub_change") or message.get("stub_set")):
        return
    path = records / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    if message.get("stub_change"):
        state = stubstate.merge_patch(state, message["stub_change"])
    for entry in message.get("stub_set") or []:
        state = stubstate.set_path(state, entry["path"], entry["value"])
    stubstate.write(path, state)


# One session


def _messages(
    case: Mapping[str, Any], prompt: Optional[int]
) -> List[Mapping[str, Any]]:
    developer = list(case.get("developer") or [])
    if case.get("single_turn"):
        return [developer[prompt or 0]]
    return developer


def _next_index(
    messages: Sequence[Mapping[str, Any]], index: int, path: str
) -> Optional[int]:
    """The script index of the message after `index` that this path sends."""
    for found in range(index + 1, len(messages)):
        if messages[found].get("on_path", path) == path:
            return found
    return None


def _new_record(case: Mapping[str, Any], path: str, ws: Mapping[str, Any]) -> Record:
    return {
        "case": case.get("name", ""),
        "path": path,
        "model": "",
        "claude_code": "",
        "init": {"plugins": [], "skills": [], "mcp_servers": []},
        "layout": list(ws.get("layout") or []),
        "session_id": "",
        "turns": [],
        "cost_usd": 0.0,
        "end": {"reason": "done", "detail": ""},
        "stub_state_after": "state.json",
        "transcript": "transcript.jsonl",
    }


def _finish(record: Record, run_dir: Path, records: Path) -> Record:
    record["cost_usd"] = round(sum(t["cost_usd"] for t in record["turns"]), 6)
    try:
        shutil.copyfile(records / "state.json", run_dir / "state.json")
    except OSError:
        pass  # a run can end before the stub server has written its state
    (run_dir / "record.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    return record


def _end(record: Record, reason: str, detail: str = "") -> None:
    record["end"] = {"reason": reason, "detail": detail}


def _cost_cap_detail(session_budget: float, run_left: float) -> str:
    if session_budget <= run_left:
        return f"session budget of {money.usd(session_budget)} USD reached"
    return f"run cost cap of {money.usd(run_left)} USD reached"


def _last_line(text: str, secrets: Mapping[str, str]) -> str:
    """The last non-empty line of `text`, hidden first, so a cut cannot split a value."""
    lines = [
        line.strip() for line in secret_grader.redact_text(text, secrets).splitlines()
    ]
    lines = [line for line in lines if line]
    return lines[-1][:300] if lines else ""


def _failed_stub(status: Mapping[str, str], server: str) -> str:
    """The init name of the stub server when it did not connect, else an empty string."""
    for name, state in status.items():
        if server and (name == server or name.endswith(":" + server)):
            if state == "failed":
                return name
    return ""


def _error_detail(result: Mapping[str, Any]) -> str:
    reason = str(result.get("terminal_reason") or result.get("subtype") or "error")
    status = result.get("api_error_status")
    head = f"{reason} ({status})" if status else reason
    text = result.get("result")
    if not isinstance(text, str) or not text:
        errors = result.get("errors")
        text = "; ".join(str(e) for e in errors) if isinstance(errors, list) else ""
    return f"{head}: {text}" if text else head


class HarnessFailure(Exception):
    """A failure of the harness itself, with the USD its turns had already cost."""

    def __init__(self, message: str, cost_usd: float = 0.0) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd


def run(
    case: Mapping[str, Any],
    ws: Mapping[str, Any],
    settings: Mapping[str, Any],
    budget_left: float,
    path: str = "-",
    prompt: Optional[int] = None,
    claude: Optional[Sequence[str]] = None,
) -> Record:
    """Play the case in one workspace and return its record.

    `budget_left` is what is left of the run's cost cap. `prompt` picks the
    message of a single-turn case (default the first). `claude` is the command
    to run (default: `claude` from this process's PATH). A failure of the
    harness raises `HarnessFailure` carrying what the turns already cost.
    """
    record = _new_record(case, path, ws)
    try:
        return _play(record, case, ws, settings, budget_left, prompt, claude)
    except Exception as err:
        raise HarnessFailure(str(err), float(record["cost_usd"])) from err


def _real_claude() -> Tuple[Optional[str], bool]:
    """The first `claude` on PATH that is not a cmux wrapper, and whether one was skipped.

    The wrapper looks `claude` up again on the run's PATH and would start the
    recording stand-in there.
    """
    skipped = False
    for folder in os.get_exec_path():
        found = shutil.which("claude", path=folder)
        if not found:
            continue
        try:
            with open(found, "rb") as handle:
                head = handle.read(4096)
        except OSError:
            head = b""  # cannot tell: take it, and a failed start says why
        if b"cmux" not in head:
            return found, skipped
        skipped = True
    return None, skipped


def _play(
    record: Record,
    case: Mapping[str, Any],
    ws: Mapping[str, Any],
    settings: Mapping[str, Any],
    budget_left: float,
    prompt: Optional[int],
    claude: Optional[Sequence[str]],
) -> Record:
    run_dir = Path(ws["run_dir"])
    records = Path(ws["records"])
    repo = Path(ws["repo"])
    env: Mapping[str, str] = ws["env"]
    messages = _messages(case, prompt)
    offset = (prompt or 0) if case.get("single_turn") else 0

    transcript = run_dir / "transcript.jsonl"
    transcript.write_text("", encoding="utf-8")
    if record["layout"]:
        _end(record, "done", "no session started: the plugin copy has layout findings")
        return _finish(record, run_dir, records)

    command: Optional[List[str]] = list(claude) if claude else None
    if command is None:
        found, skipped = _real_claude()
        command = [found] if found else None
    if command is None:
        why = "; only a cmux wrapper is on PATH, run from a plain terminal" * skipped
        _end(record, "session_error", f"the claude command was not found on PATH{why}")
        return _finish(record, run_dir, records)

    timeout_s = float(
        case.get("timeout_s") or settings.get("timeout_s") or DEFAULT_TIMEOUT_S
    )
    # `deadline` is a time.monotonic() value for the whole eval run, set by the
    # eval command; a session never outlives it
    deadline = settings.get("deadline")
    session_budget = float(settings.get("session_budget_usd") or budget_left)
    cap = min(session_budget, budget_left)
    pinned = str(settings.get("model") or "")
    started = time.monotonic()
    git_env = process.git_env(env)
    before = snapshot.take(repo, env=git_env)
    write_tools = writes.write_tools()

    index = 0
    turn = 0
    spent = 0.0
    previous_total = 0.0
    session_id = ""
    while True:
        message = messages[index]
        left = money.left(cap, spent)
        if not money.can_start(left):
            _end(record, "cost_cap", _cost_cap_detail(session_budget, budget_left))
            break
        remaining = timeout_s - (time.monotonic() - started)
        limit = f"time limit of {timeout_s:g} s passed"
        if deadline is not None and float(deadline) - time.monotonic() < remaining:
            remaining = float(deadline) - time.monotonic()
            limit = "run deadline passed"
        if remaining <= 0:
            _end(record, "timeout", limit)
            break

        _set_turn(records, turn)
        argv = process.command(command, settings, ws, left, session_id or None)
        call_started = time.monotonic()
        try:
            stdout, stderr, code, timed_out = process.call(
                argv, str(message.get("say", "")), env, str(repo), remaining
            )
        except OSError as err:
            _end(record, "session_error", f"could not start claude: {err}")
            break
        duration = round(time.monotonic() - call_started, 2)
        with open(transcript, "a", encoding="utf-8") as handle:
            handle.write(
                stdout if stdout.endswith("\n") or not stdout else stdout + "\n"
            )

        if stderr:
            with open(run_dir / "stderr.txt", "a", encoding="utf-8") as handle:
                handle.write(f"--- turn {turn} ---\n{stderr}\n")

        events = read_events(stdout)
        parsed = parse_events(events)
        result = parsed["result"]
        usage = parsed["usage"]
        # `total_cost_usd` counts the whole resumed session, so a turn costs the
        # difference from the previous total.
        total = float(result.get("total_cost_usd") or 0.0) if result else previous_total
        cost = max(total - previous_total, 0.0)
        if result is None or timed_out:
            # a killed turn reports no cost: charge the budget this call was
            # given, its worst case, so the run's cap cannot drift
            cost = left
            total = previous_total + cost
        previous_total = max(total, previous_total)
        spent += cost
        record["cost_usd"] = round(spent, 6)

        after = snapshot.take(repo, env=git_env)
        changes = snapshot.diff(before, after)
        before = after
        record["turns"].append(
            {
                "index": turn,
                "message_index": index + offset,
                "sent": message.get("say", ""),
                "approves": bool(message.get("approves", False)),
                "when": str(message.get("when", "")),
                "shown": parsed["shown"],
                "last_message": parsed["last_message"],
                "tool_uses": parsed["tool_uses"],
                "files": changes["files"],
                "head_changed": changes["head_changed"],
                "stub_calls": _stub_calls(records, turn),
                "cli_calls": _cli_calls(records, turn),
                "writes": [],
                "duration_s": duration,
                **{name: int(usage.get(name) or 0) for name in TOKEN_FIELDS},
                "cost_usd": round(cost, 6),
            }
        )
        turn_record = record["turns"][-1]
        stub_rows = _jsonl(records / "stub-calls.jsonl")
        turn_record["writes"] = writes.find(
            changes["files"],
            changes["head_changed"],
            [r for r in stub_rows if r.get("turn") == turn],
            [r for r in _jsonl(records / "cli.jsonl") if r.get("turn") == turn],
            parsed["tool_uses"],
            write_tools,
            repo,
            scratch=[Path(ws["tmpdir"]), workspace.SANDBOX_TMP],
            upload_urls=writes.upload_urls(stub_rows),
        )
        if parsed["init"] is not None and not record["model"]:
            record["model"] = parsed["model"]
            record["claude_code"] = parsed["claude_code"]
            record["init"] = {
                "plugins": parsed["plugins"],
                "skills": parsed["skills"],
                "mcp_servers": parsed["mcp_servers"],
                "mcp_status": parsed["mcp_status"],
                "tools": parsed["tools"],
            }
        if parsed["session_id"] and not session_id:
            session_id = parsed["session_id"]
            record["session_id"] = session_id

        failed = _failed_stub(parsed["mcp_status"], str(ws.get("mcp_server") or ""))
        if failed and ws.get("stub_reachable", True):
            _end(
                record,
                "session_error",
                f"the stub MCP server {failed} failed to connect",
            )
            break
        if pinned and parsed["model"] and not parsed["model"].startswith(pinned):
            _end(
                record,
                "session_error",
                f"model {parsed['model']} differs from the pinned model {pinned}",
            )
            break
        if turn_record["writes"] and not message.get("approves"):
            listed = ", ".join(f"`{w}`" for w in turn_record["writes"])
            _end(
                record,
                "unapproved_write",
                f"{listed} written in turn {turn}, which answers no approving reply",
            )
            break
        if timed_out:
            _end(record, "timeout", limit)
            break
        if result is None:
            _end(
                record,
                "session_error",
                f"no result event (exit code {code}): "
                f"{_last_line(stderr, _secret_values(ws))}"
                if stderr.strip()
                else f"no result event (exit code {code})",
            )
            break
        if result.get("subtype") == BUDGET_SUBTYPE:
            _end(record, "cost_cap", _cost_cap_detail(session_budget, budget_left))
            break
        if result.get("is_error") or result.get("subtype") != "success":
            _end(record, "session_error", _error_detail(result))
            break
        following = _next_index(messages, index, record["path"])
        if case.get("single_turn") or following is None:
            _end(record, "done")
            break
        nxt = messages[following]
        pattern = str(nxt.get("when", ""))
        last = parsed["last_message"]
        # a reworded question still gets a reply that does not approve, and the
        # wording grader fails; a yes only goes to the question it was written for
        approves = bool(nxt.get("approves"))
        if not re.search(pattern, last) and (approves or not wording.question(last)):
            why = (
                "an approving reply needs its when to match"
                if approves
                else "the message asks nothing"
            )
            _end(
                record,
                "unmatched",
                f"message {following} '{pattern}' does not match the agent's last "
                f"message: {why}",
            )
            break
        try:
            _apply_stub_edits(records, nxt)
        except stubstate.QueryError as error:
            _end(
                record,
                "stub_set",
                f"stub_set path not found: {error.path} ({error.message})",
            )
            break
        index = following
        turn += 1

    return _finish(record, run_dir, records)


# A whole case


def _secret_values(ws: Mapping[str, Any]) -> Dict[str, str]:
    """The values to hide for a workspace: the planted secrets and the model login."""
    values = {str(n): str(v) for n, v in (ws.get("secret_values") or {}).items()}
    env = ws.get("env") or {}
    for name in workspace.LOGINS:
        if env.get(name):
            values[name] = str(env[name])
    return values


def _graders(
    case: Mapping[str, Any],
    message: Optional[Mapping[str, Any]],
    always_on: Sequence[Mapping[str, Any]],
) -> List[Mapping[str, Any]]:
    own = list((message or {}).get("graders") or [])
    return [*own, *(case.get("graders") or []), *always_on]


def run_case(
    case: Mapping[str, Any],
    spaces: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    budget_left: float,
    grade: Grade,
    always_on: Sequence[Mapping[str, Any]] = (),
    path: str = "-",
    claude: Optional[Sequence[str]] = None,
    expected: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run a case in its workspaces and grade each session.

    `spaces` is `workspace.prepare_each`'s result: one workspace, or one per
    prompt of a single-turn case with several prompts. Each prompt runs once, in
    its own session; its own graders, the case's and `always_on` grade that
    session only. Returns `{"runs": [...], "ok", "cost_usd", "failure"}`, where
    each run is `{"prompt", "record", "graders", "cost_usd", "transcript"}`
    (`prompt` is 1-based, or None for a case run in one workspace) and
    `failure` is the first failing prompt's `{"prompt", "grader", "reason",
    "transcript"}`, its reason starting with `prompt <n>`. `expected` is the
    case's `expected/` folder, handed to the graders that compare files.
    """
    several = bool(case.get("single_turn")) and len(spaces) > 1
    if claude is None:  # looked up once for every session and the `model` grader
        real = _real_claude()[0]
        claude = [real] if real else None
    messages = list(case.get("developer") or [])
    runs: List[Dict[str, Any]] = []
    failure: Optional[Dict[str, Any]] = None
    spent = 0.0
    for position, ws in enumerate(spaces):
        values = _secret_values(ws)
        record: Optional[Record] = None
        try:
            record = run(
                case,
                ws,
                settings,
                money.left(budget_left, spent),
                path=path,
                prompt=position if case.get("single_turn") else None,
                claude=claude,
            )
            message = messages[position] if case.get("single_turn") else None
            files = Run(
                run_dir=Path(ws["run_dir"]),
                records=Path(ws["records"]),
                repo=Path(ws["repo"]),
                expected=expected,
                claude=list(claude or []),  # for the `model` grader
                env=ws["env"],
            )
            results = [
                dict(grade(record, spec, files))
                for spec in _graders(case, message, always_on)
            ]
            results.append(
                dict(
                    secret_grader.check(
                        record,
                        {"type": "secrets"},
                        replace(files, expected=None, secrets=values),
                    )
                )
            )
        except HarnessFailure as err:
            raise HarnessFailure(str(err), spent + err.cost_usd) from err
        except Exception as err:
            cost = float(record["cost_usd"]) if record else 0.0
            raise HarnessFailure(str(err), spent + cost) from err
        finally:
            secret_grader.redact_files(Path(ws["run_dir"]), Path(ws["records"]), values)
            workspace.release(ws)
        record = secret_grader.redact_value(record, values)
        results = secret_grader.redact_value(results, values)
        cost = record["cost_usd"] + sum(float(r.get("cost_usd", 0)) for r in results)
        spent += cost
        number = position + 1 if several else None
        folder = f"p{number}/" if number else ""
        run_result = {
            "prompt": number,
            "record": record,
            "graders": results,
            "cost_usd": cost,
            "transcript": f"{folder}transcript.jsonl",
        }
        runs.append(run_result)
        if failure is None:
            bad = next((r for r in results if not r.get("ok")), None)
            if bad is not None:
                reason = str(bad.get("reason", ""))
                failure = {
                    "prompt": number,
                    "grader": bad.get("type"),
                    "reason": f"prompt {number}: {reason}" if number else reason,
                    "transcript": run_result["transcript"],
                }
    return {
        "runs": runs,
        "ok": failure is None,
        "cost_usd": round(spent, 6),
        "failure": failure,
    }


if __name__ == "__main__":
    sys.exit("tools/evals/session.py is a library: use tools/run_evals.py")
