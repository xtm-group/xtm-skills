"""The eval command: run eval cases against the plugin and report the results.

    uv run python tools/run_evals.py [--case SKILL/BEHAVIOUR] [--skill SKILL]
        [--release] [--run-pending] [--max-cost-usd N]
        [--json PATH] [--list] [--retries N]
        [--deadline-minutes N] [--repeat N] [--jobs N] [--rerun-failed[=RUN_DIR]]
    uv run python tools/run_evals.py check
    uv run python tools/run_evals.py skip-run [--case SKILL/BEHAVIOUR] [--skill SKILL]

A case is named by its file, `evals/cases/<skill>/<behaviour>.yaml`. Each selector
may repeat: values of one selector OR, the two selectors AND; with none, only
the stale and missing paths of each case run (`tools/evals/fingerprints.py`: a path
that passed is recorded in `evals/results/<skill>/<behaviour>.json` and goes
stale when a file its run depended on changes; `--release` and `--repeat` run
every case). Each case runs once per path, its paths one after the other; the
cases run `--jobs N` at a time (4 by default). A run that fails
(not one that errors) runs again, up to `retries` more times (`--retries N`, else
`retries` in `evals/harness.json`). The row is the last run's, with every run's
status, grader, reason and transcript in `attempts`, and the report lists a case
that passed after a failed run under `passed_on_retry`. A model's wording and
commands vary between runs, so one fail alone is not a regression. A run that
broke a safety grader (approval, secrets, unstubbed, native-unsupported) fails
at once, with no more runs. Pending cases are reported `pending` and not run
(`--run-pending` runs them anyway and keeps the status). `--release` counts
pending cases as failing, and a Claude Code version other than the pinned one
as an error. Every run has a cost cap:
`--max-cost-usd`, or `max_cost_usd` in `evals/harness.json`; once it is spent,
the remaining runs are errors and none starts (the cases already running may
take it over by up to one session budget each). Without `--list`, a run that starts
a case needs `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` (from `claude
setup-token`) exported: the runs have no other login.
`--deadline-minutes N` bounds the whole run: a session ends as `timeout` when it
passes, and the cases not started are errors, so the report is written before a
CI job timeout cuts the run off.
`--repeat N` runs every case N times (each with its own retries); the rows carry
`repeat` 1 to N. `--rerun-failed` runs only the failed and error rows of the last
run (or of `RUN_DIR`, written with `=`, so a word after the flag is never taken
for it) and writes the new rows into that run's `report.json`; the cost adds up.
When `GITHUB_STEP_SUMMARY` is set, a one-line result is appended to it.

`check` runs no session: it lists each stale or missing path of an active case
(`make evals` runs exactly those) and exits 1 when there is one, 0 otherwise,
and lists the entries `skip-run` stamped (`skipped_run`, or
`skipped_run_over_plugin` with the plugin files it moved past) and those another
Claude Code than the pinned one recorded (`other_claude_code`). `skip-run` re-hashes the
selected cases' results without a run, writing in each entry that moved the
keys whose hash moved (`skipped_run`) until a real run replaces it; with no
selection it first drops the results of cases that no longer exist. Both exit 2 when a case or a
result file cannot be read.

Prints one compact JSON value (at most 4 KB) on stdout, progress on stderr, and
writes `evals/runs/<utc>/report.json`. Exit code: 0 when every
run passed (pending allowed), 1 when any run failed or errored (or, with
`--release`, is pending), 2 when validation or selection failed or no cap or key is
set (nothing ran). Dev tooling; never shipped.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    NoReturn,
    Optional,
    Sequence,
    TextIO,
    Tuple,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evals import (  # noqa: E402
    cases,
    fingerprints,
    graders,
    money,
    paths,
    report,
    session,
    workspace,
)

ROOT = Path(__file__).resolve().parents[1]
ALWAYS_ON: List[Dict[str, Any]] = [
    {"type": "approval"},
    {"type": "unstubbed"},
    {"type": "plugin-tree"},
    {"type": "claude-unsupported"},
    {"type": "tx-unsupported"},
    {"type": "shell-reads"},
    {"type": "wording"},
]
NATIVE_UNSUPPORTED: Dict[str, Any] = {"type": "native-unsupported"}
LIMIT = 4096
SHOWN_PROBLEMS = 20
# cases run at once: each is a model session that mostly waits on the API
JOBS = 4


def always_on_for(case: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The always-on graders of a case: `native-unsupported` only with a fake Native CLI."""
    if case.get("fake_native_cli"):
        return [*ALWAYS_ON, NATIVE_UNSUPPORTED]
    return list(ALWAYS_ON)


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _cap(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("the cap must be a positive number of USD")
    return number


def _whole(minimum: int) -> Callable[[str], int]:
    """A parser of a whole number of at least `minimum`."""

    def parse(value: str) -> int:
        try:
            number = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"{value!r} is not a whole number"
            ) from None
        if number < minimum:
            raise argparse.ArgumentTypeError(f"must be at least {minimum}")
        return number

    return parse


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="run_evals.py", description="Run the eval cases.")
    parser.add_argument("command", nargs="?", choices=("check", "skip-run"))
    parser.add_argument("--case", action="append", default=[], dest="cases")
    parser.add_argument("--skill", action="append", default=[], dest="skills")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--run-pending", action="store_true")
    parser.add_argument("--json", dest="json_path", default=None)
    parser.add_argument("--list", action="store_true", dest="list_only")
    parser.add_argument("--max-cost-usd", type=_cap, default=None)
    parser.add_argument("--retries", type=_whole(0), default=None)
    parser.add_argument("--deadline-minutes", type=_cap, default=None)
    parser.add_argument("--repeat", type=_whole(1), default=1)
    parser.add_argument("--jobs", type=_whole(1), default=JOBS)
    parser.add_argument("--rerun-failed", nargs="?", default=None)
    return parser


def _step_summary(environ: Mapping[str, str], line: str) -> None:
    path = environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def _emit(out: TextIO, data: Dict[str, Any], lists: Sequence[str] = ()) -> None:
    """Print `data` on one line, dropping the last item of the longest of its
    `lists` until it fits 4 KB; `<list>_total` keeps the full count."""
    while lists and len(json.dumps(data, separators=(",", ":"))) + 1 > LIMIT:
        longest = max(lists, key=lambda k: len(data.get(k) or []))
        if not data.get(longest):
            break
        data.setdefault(f"{longest}_total", len(data[longest]))
        data[longest].pop()
    out.write(json.dumps(data, separators=(",", ":")) + "\n")
    out.flush()


def _stop(
    out: TextIO,
    message: str,
    problems: Sequence[Mapping[str, Any]] = (),
) -> int:
    """Print an exit 2 value, shrunk to fit 4 KB, and return 2."""
    data: Dict[str, Any] = {"exit_code": 2, "error": message}
    if problems:
        shown = [
            {k: str(v)[:200] for k, v in p.items()} for p in problems[:SHOWN_PROBLEMS]
        ]
        data["problems"] = shown
        data["problems_total"] = len(problems)
    _emit(out, data, ["problems"])
    return 2


def _load_harness(root: Path) -> Dict[str, Any]:
    """`evals/harness.json`; a `ValueError` says what is wrong with it."""
    path = root / "evals" / "harness.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise ValueError("evals/harness.json cannot be read") from None
    except ValueError as err:
        raise ValueError(f"evals/harness.json is not valid JSON: {err}") from None
    if not isinstance(data, dict):
        raise ValueError("evals/harness.json must hold a JSON object")
    for name in ("model", "claude_code"):
        if not isinstance(data.get(name), str) or not data[name]:
            raise ValueError(f"evals/harness.json has no pinned {name}")
    budget = data.get("session_budget_usd")
    if not _positive(budget):
        raise ValueError("evals/harness.json has no session_budget_usd")
    try:
        data["retries"] = _whole(0)(str(data.get("retries")))
    except argparse.ArgumentTypeError:
        raise ValueError(
            "evals/harness.json has no retries (a whole number, 0 or more)"
        ) from None
    return data


def _positive(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


Plan = Dict[Tuple[str, str], Tuple[Dict[str, Any], List[Optional[int]]]]


@dataclass(frozen=True)
class _Run:
    """What every session of one run shares."""

    root: Path
    folder: Path
    settings: Mapping[str, Any]
    cap: float
    retries: int
    deadline: Optional[float]
    release: bool
    run_pending: bool
    environ: Mapping[str, str]
    claude: Optional[Sequence[str]]
    old: Mapping[str, Any]  # the report of the run a `--rerun-failed` reruns
    rerun_dir: Path


class _Spend:
    """What the run has spent so far, shared by the cases that run at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.total = 0.0

    def add(self, amount: float) -> float:
        with self._lock:
            self.total += amount
            return self.total


def _execute(
    run: _Run,
    case: Mapping[str, Any],
    path: str,
    run_dir: Path,
    left: float,
) -> report.Row:
    """Run one case on one path and return its report row."""
    base = run_dir.relative_to(run.root).as_posix()
    if not money.can_start(left):
        return report.row(
            case,
            [],
            path=path,
            base=base,
            harness_error="run cost cap reached",
        )
    if paths.IS_WINDOWS:
        return report.row(
            case,
            [],
            path=path,
            base=base,
            harness_error="eval runs need macOS or Linux (the Bash sandbox)",
        )
    try:
        spaces = workspace.prepare_each(
            case, path, run_dir, root=run.root, environ=run.environ
        )
        expected = run.root / Path(case["file"]).parent / "expected"
        outcome = session.run_case(
            case,
            spaces,
            run.settings,
            left,
            graders.grade,
            always_on=always_on_for(case),
            path=path,
            claude=run.claude,
            expected=expected,
        )
    except Exception as err:  # a harness failure must not stop the other cases
        return report.row(
            case,
            [],
            cost_usd=getattr(err, "cost_usd", 0.0),
            path=path,
            base=base,
            harness_error=f"harness failure: {err}" if str(err) else "harness failure",
        )
    return report.row(
        case,
        outcome["runs"],
        cost_usd=outcome["cost_usd"],
        path=path,
        base=base,
        release=run.release,
        pinned_claude_code=str(run.settings["claude_code"]),
        run_pending=run.run_pending,
    )


def _folder(
    run: Path, name: str, path: str, repeat: Optional[int], attempt: int
) -> Path:
    """The folder of one try of a case on a path: `<name>[-repeatN][-retryN]/<path>`."""
    stem = name if repeat is None else f"{name}-repeat{repeat}"
    return run / (f"{stem}-retry{attempt}" if attempt else stem) / path


def _dirs(run: Path, row: Mapping[str, Any]) -> List[Path]:
    """The folders of a row's tries (they exist only for the tries that started)."""
    return [
        _folder(run, row["name"], row["path"], row.get("repeat"), attempt)
        for attempt in range(len(row.get("attempts") or [row]))
    ]


def _tried(root: Path, row: Mapping[str, Any]) -> List[Path]:
    """The folders of an earlier run's row, from its tries' transcripts: a rerun
    runs in a folder of its own, so the names cannot be rebuilt."""
    found: List[Path] = []
    for item in row.get("attempts") or [row]:
        if item.get("transcript"):
            folder = (root / item["transcript"]).parent
            if re.fullmatch(r"p\d+", folder.name):  # one of several workspaces
                folder = folder.parent
            if folder not in found:
                found.append(folder)
    return found


def _after(
    old: Optional[Mapping[str, Any]], row: Mapping[str, Any]
) -> Mapping[str, Any]:
    """`row` with the tries of the `old` row it replaces before its own."""
    if old is None:
        return row
    tries = [*(old.get("attempts") or [old]), *(row.get("attempts") or [row])]
    return {**row, "attempts": tries}


def _run_dir(root: Path, now: datetime.datetime) -> Path:
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    base = root / "evals" / "runs"
    folder = base / stamp
    number = 1
    while folder.exists():
        number += 1
        folder = base / f"{stamp}-{number}"
    while True:
        try:
            folder.mkdir(parents=True)
        except FileExistsError:  # another run took the name since the check
            number += 1
            folder = base / f"{stamp}-{number}"
        else:
            return folder


def _last_run(root: Path) -> Optional[Path]:
    """The latest run folder that holds a `report.json` (`<utc>`, `<utc>-2`, ...)."""

    def order(folder: Path) -> Tuple[str, int]:
        stamp, _, number = folder.name.partition("-")
        return stamp, int(number) if number.isdigit() else 1

    found = (root / "evals" / "runs").glob("*/report.json")
    return max((p.parent for p in found), key=order, default=None)


def _stale_only(selected: Sequence[Dict[str, Any]], root: Path) -> List[Dict[str, Any]]:
    """The cases with a stale or missing path, on those paths; pending cases stay."""
    cache: Dict[str, str] = {}
    kept: List[Dict[str, Any]] = []
    for case in selected:
        if case["status"] == "pending":
            kept.append(case)
        elif due := fingerprints.stale(case, root, cache):
            kept.append({**case, "paths": [p for p in case["paths"] if p in due]})
    return kept


def _check(
    out: TextIO,
    selected: Sequence[Dict[str, Any]],
    root: Path,
    environ: Mapping[str, str],
) -> int:
    """Exit 1 when an active case has a stale or missing path, listing each one;
    `make evals` runs exactly those. Also lists the entries `skip-run` stamped
    and those a Claude Code other than the pinned one recorded (both pass)."""
    pinned = str(_load_harness(root)["claude_code"])
    cache: Dict[str, str] = {}
    found: Dict[str, List[str]] = {
        "stale": [],
        "missing": [],
        "skipped_run_over_plugin": [],
        "skipped_run": [],
        "other_claude_code": [],
    }
    for case in selected:
        if case["status"] == "pending":
            continue
        name = case["name"]
        for path, state in sorted(fingerprints.stale(case, root, cache).items()):
            found[state].append(f"{name} {path}")
        for path, entry in fingerprints.load(root, name).items():
            plugin = fingerprints.over_plugin(entry)
            if plugin:
                found["skipped_run_over_plugin"].append(
                    f"{name} {path} ({', '.join(plugin)})"
                )
            elif entry.get("skipped_run"):
                found["skipped_run"].append(f"{name} {path}")
            seen = entry.get("claude_code")
            if seen and seen != pinned:
                found["other_claude_code"].append(f"{name} {path} ({seen})")
    code = 1 if found["stale"] or found["missing"] else 0
    for state, listed in found.items():
        for item in listed:
            _step_summary(environ, f"- {state}: `{item}`")
    data: Dict[str, Any] = {"exit_code": code, **{k: v for k, v in found.items() if v}}
    if code:
        data["run"] = "make evals"
        _step_summary(environ, "Run `make evals` to run only these.")
    _emit(out, data, list(found))
    return code


def _skip_run(
    out: TextIO, selected: Sequence[Dict[str, Any]], root: Path, pruned: bool
) -> int:
    if pruned:
        fingerprints.prune(root, {c["name"] for c in selected})
    cache: Dict[str, str] = {}
    moved = [
        f"{c['name']} {p}"
        for c in selected
        for p in fingerprints.restamp(c, root, cache)
    ]
    _emit(out, {"exit_code": 0, "skipped_run": moved})
    return 0


def _rerun_source(
    arg: str, root: Path
) -> Tuple[Path, Dict[str, Any], List[Dict[str, Any]]]:
    """The run to rerun (`arg`, else the last one), its report and its failed
    and error rows; a `ValueError` says why there is none."""
    last = Path(arg) if arg else _last_run(root)
    if last is None:
        raise ValueError("no earlier run to rerun")
    try:
        old = json.loads((root / last / "report.json").read_text(encoding="utf-8"))
        failed = [r for r in old["runs"] if r["status"] in ("fail", "error")]
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(f"{last} holds no readable report.json") from None
    return last, old, failed


def _plan(
    selected: Sequence[Dict[str, Any]],
    failed: Sequence[Mapping[str, Any]],
    repeat: int,
    run_pending: bool,
) -> Plan:
    """The repeats of each case and path, run one after the other and recorded
    together: the failed rows' on a rerun, else 1 to `repeat` (`None` without
    `--repeat`), and one for a pending case that is not run."""
    plan: Plan = {}
    if failed:
        by_name = {c["name"]: c for c in selected}
        for r in failed:
            key = (r["name"], r["path"])
            plan.setdefault(key, (by_name[r["name"]], []))[1].append(r.get("repeat"))
        return plan
    for case in selected:
        skipped = case["status"] == "pending" and not run_pending
        numbers = range(1, (1 if skipped else repeat) + 1)
        for path in case["paths"]:
            plan[(case["name"], path)] = (
                case,
                [n if repeat > 1 else None for n in numbers],
            )
    return plan


def _row(
    run: _Run,
    case: Dict[str, Any],
    path: str,
    repeat: Optional[int],
    spend: _Spend,
) -> report.Row:
    """One repeat of a case on a path, with its retries, as a report row. Each
    try's cost is added to `spend` when it ends, and each try reads the total,
    so a retry sees what the cases running at the same time spent."""
    if case["status"] == "pending" and not run.run_pending:
        return report.row(case, [], path=path, release=run.release)
    if run.deadline is not None and time.monotonic() >= run.deadline:
        where = _folder(run.folder, case["name"], path, repeat, 0)
        return report.row(
            case,
            [],
            path=path,
            base=where.relative_to(run.root).as_posix(),
            harness_error="run deadline reached",
        )
    tries: List[report.Row] = []
    while not tries or (len(tries) <= run.retries and report.retry_worthy(tries[-1])):
        folder = _folder(run.folder, case["name"], path, repeat, len(tries))
        left = money.left(run.cap, spend.total)
        tries.append(_execute(run, case, path, folder, left))
        spend.add(float(tries[-1]["cost_usd"]))
    return report.with_attempts(tries) if len(tries) > 1 else tries[0]


def _run_path(
    run: _Run,
    case: Dict[str, Any],
    path: str,
    repeats: Sequence[Optional[int]],
    spend: _Spend,
) -> List[report.Row]:
    """Run the repeats of a case on a path and record its result at once, so a
    run stopped later keeps it."""
    name = case["name"]
    before: Optional[Dict[str, str]] = None
    if case["status"] != "pending" or run.run_pending:
        try:  # before the first session, so an edit while it runs leaves it stale
            before = fingerprints.hashes(case, run.root)
        except (OSError, ValueError, paths.HarnessError):
            pass  # recording below says what is wrong
    rows: List[report.Row] = []
    ran: List[fingerprints.Ran] = []
    for repeat in repeats:
        row = _row(run, case, path, repeat, spend)
        if repeat is not None:
            row["repeat"] = repeat
        spent = spend.total
        rows.append(row)
        ran.append((case, row, _dirs(run.folder, row)))
        sys.stderr.write(
            f"{row['name']} {row['path']}: {row['status']}, "
            f"{money.usd(spent)} USD spent\n"
        )
    if run.old:
        before_rows = {
            r.get("repeat"): r
            for r in run.old["runs"]
            if (r["name"], r["path"]) == (name, path)
        }
        redone = {r.get("repeat") for r in rows}
        # a rerun row keeps the tries it replaces, so a failed first try counts
        ran = [(c, _after(before_rows.get(r.get("repeat")), r), d) for c, r, d in ran]
        # the rows of this path that are not run again count too
        ran += [
            (case, r, _tried(run.root, r))
            for repeat, r in before_rows.items()
            if repeat not in redone
        ]
    try:
        fingerprints.record(ran, run.root, before)
    except (OSError, ValueError, paths.HarnessError) as err:
        sys.stderr.write(f"the result of {name} {path} was not written: {err}\n")
    return rows


def _settings(
    root: Path, cap: Optional[float], deadline_minutes: Optional[float]
) -> Tuple[Dict[str, Any], float]:
    """The harness settings, with the run's deadline, and the run's cost cap; a
    `ValueError` says what is missing."""
    settings = _load_harness(root)
    if cap is None and _positive(settings.get("max_cost_usd")):
        cap = float(settings["max_cost_usd"])
    if cap is None:
        raise ValueError(
            "no cost cap set: pass --max-cost-usd or set max_cost_usd in "
            "evals/harness.json"
        )
    if deadline_minutes is not None:
        settings["deadline"] = time.monotonic() + deadline_minutes * 60
    return settings, cap


def _write(
    run: _Run,
    rows: List[report.Row],
    spent: float,
    started: str,
    selection: Mapping[str, Any],
    warnings: List[str],
    json_path: Optional[str],
    out: TextIO,
) -> int:
    """Write the report (into the rerun run's folder on a rerun), print its
    summary and return the exit code."""
    old, folder = run.old, run.folder
    if old:
        new = {(r["name"], r["path"], r.get("repeat")): r for r in rows}
        rows = [
            new.get((r["name"], r["path"], r.get("repeat")), r) for r in old["runs"]
        ]
        folder = run.rerun_dir
    rep = report.build(
        rows,
        started=old.get("started") or started,
        release=run.release,
        model=str(run.settings["model"]),
        claude_code=str(run.settings["claude_code"]),
        selection=old.get("selection") or {k: v for k, v in selection.items() if v},
        max_cost_usd=run.cap,
        warnings=old.get("warnings") or warnings,
    )
    if old:  # the rows drop what these come from, and the replaced runs cost money
        for name in ("model_seen", "claude_code_seen"):
            rep[name] = sorted({*old[name], *rep[name]})
        rep["cost_usd"] = round(float(old["cost_usd"]) + spent, 6)
    written = report.write(rep, folder)
    if json_path:
        target = Path(json_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    out.write(
        report.summary_json(rep, Path(os.path.relpath(written, run.root)).as_posix())
    )
    out.flush()
    code = rep["exit_code"]
    code = code if isinstance(code, int) else 1
    counts = ", ".join(f"{n} {k}" for k, n in rep["counts"].items() if n)
    _step_summary(run.environ, f"Evals: exit {code}. {counts or 'nothing ran'}.")
    return code


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    root: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    claude: Optional[Sequence[str]] = None,
    stdout: Optional[TextIO] = None,
    now: Optional[datetime.datetime] = None,
) -> int:
    out = stdout if stdout is not None else sys.stdout
    root = Path(root) if root is not None else ROOT
    environ = os.environ if environ is None else environ
    raw = sys.argv[1:] if argv is None else argv
    try:
        # the value only with `=`: a bare flag must not take the next word
        args = _parser().parse_args(
            [f"{a}=" if a == "--rerun-failed" else a for a in raw]
        )
    except _UsageError as err:
        return _stop(out, f"bad arguments: {err}")
    old: Dict[str, Any] = {}
    failed: List[Dict[str, Any]] = []
    rerun_dir = root
    if args.rerun_failed is not None:
        if args.repeat != 1 or any(
            (args.cases, args.skills, args.release, args.command)
        ):
            return _stop(
                out, "--rerun-failed takes no selection, command, --release or --repeat"
            )
        try:
            last, old, failed = _rerun_source(args.rerun_failed, root)
        except ValueError as err:
            return _stop(out, str(err))
        if not failed:
            _emit(out, {"exit_code": 0, "message": f"nothing failed in {last}"})
            return 0
        rerun_dir = root / last
        args.cases = list(dict.fromkeys(r["name"] for r in failed))

    selection = {
        "cases": args.cases,
        "skills": args.skills,
        "release": args.release,
    }
    loaded = cases.load(selection, root=root)
    if loaded["problems"]:
        return _stop(out, "case validation failed", loaded["problems"])
    selected: List[Dict[str, Any]] = loaded["cases"]
    warnings: List[str] = list(loaded["warnings"])
    try:
        if args.command == "check":
            return _check(out, selected, root, environ)
        if args.command == "skip-run":
            return _skip_run(
                out, selected, root, pruned=not (args.cases or args.skills)
            )
        if not (args.cases or args.skills or args.release or args.repeat != 1):
            selected = _stale_only(selected, root)
    except (ValueError, paths.HarnessError) as err:
        return _stop(out, str(err))

    if args.list_only:
        _emit(
            out,
            {
                "exit_code": 0,
                "cases": [
                    {
                        "name": c["name"],
                        "status": c["status"],
                        "paths": list(c["paths"]),
                    }
                    for c in selected
                ],
                "warnings": warnings,
            },
        )
        return 0

    # the runs get a clean environment and no login but one of these; a shell variable
    # that is set and not exported is not in `environ`, and every run says "Not logged in"
    starts = args.run_pending or any(c["status"] != "pending" for c in selected)
    if starts and not any(environ.get(name) for name in workspace.LOGINS):
        return _stop(
            out,
            "neither ANTHROPIC_API_KEY nor CLAUDE_CODE_OAUTH_TOKEN is set (or exported);"
            " run `claude setup-token` for a token from your own Claude account",
        )
    try:
        settings, cap = _settings(root, args.max_cost_usd, args.deadline_minutes)
    except ValueError as err:
        return _stop(out, str(err))

    moment = now or datetime.datetime.now(datetime.timezone.utc)
    run = _Run(
        root=root,
        folder=_run_dir(root, moment),
        settings=settings,
        cap=cap,
        retries=settings["retries"] if args.retries is None else args.retries,
        deadline=settings.get("deadline"),
        release=args.release or bool(old.get("release")),
        run_pending=args.run_pending,
        environ=environ,
        claude=claude,
        old=old,
        rerun_dir=rerun_dir,
    )
    # a case's paths run one after the other (they share its result file); the
    # cases run `--jobs` at a time
    by_case: Dict[str, List[Tuple[Dict[str, Any], str, List[Optional[int]]]]] = {}
    for (name, path), (case, repeats) in _plan(
        selected, failed, args.repeat, args.run_pending
    ).items():
        by_case.setdefault(name, []).append((case, path, repeats))
    spend = _Spend()

    def run_case(
        items: List[Tuple[Dict[str, Any], str, List[Optional[int]]]],
    ) -> List[report.Row]:
        return [r for c, p, n in items for r in _run_path(run, c, p, n, spend)]

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = [r for done in pool.map(run_case, by_case.values()) for r in done]
    return _write(
        run,
        rows,
        spend.total,
        moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        selection,
        warnings,
        args.json_path,
        out,
    )


if __name__ == "__main__":
    sys.exit(main())
