"""The eval command: run eval cases against the plugin and report the results.

    uv run python tools/run_evals.py [--id EV-NNN-nn] [--spec NNN] [--fr NNN:FR-x]
        [--story NNN:US-x] [--release] [--run-pending] [--max-cost-usd N]
        [--json PATH] [--list] [--affected-base REF] [--deadline-minutes N]

Each selector may repeat: values of one selector OR, different selectors AND;
with none, every case runs. Each case runs once per path; a run that fails
(not one that errors) runs once more, and only a second fail counts: the row is
the second run's, with the first's grader, reason and transcript in
`first_try`, and the report lists a case that passed the second time under
`passed_on_retry`. A model's wording and commands vary between runs, so one
fail alone is not a regression. A run that broke a safety grader (approval,
secrets, unstubbed, native-unsupported) fails at once, with no second run. Pending
cases are reported `pending` and not run (`--run-pending` runs them anyway and
keeps the status). `--release` counts pending cases as failing, and a Claude
Code version other than the pinned one as an error. Every run has a cost cap:
`--max-cost-usd`, or `max_cost_usd` in `evals/harness.json`; once it is spent,
the remaining runs are errors and none starts. `--affected-base REF` adds the
specs that what changed since REF can affect (`evals/spec-paths.json`); with
none affected it prints `skipped` and exits 0. Without `--list`, a run that starts
a case needs `ANTHROPIC_API_KEY` exported: the runs have no other login.
`--deadline-minutes N` bounds the whole run: a session ends as `timeout` when it
passes, and the cases not started are errors, so the report is written before a
CI job timeout cuts the run off.
When `GITHUB_STEP_SUMMARY` is set, a one-line result is appended to it.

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
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, NoReturn, Optional, Sequence, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))

import affected_specs  # noqa: E402

from evals import cases, graders, money, paths, report, session, workspace  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ALWAYS_ON: List[Dict[str, Any]] = [
    {"type": "approval"},
    {"type": "unstubbed"},
    {"type": "plugin-tree"},
    {"type": "claude-unsupported"},
    {"type": "tx-unsupported"},
    {"type": "shell-reads"},
]
NATIVE_UNSUPPORTED: Dict[str, Any] = {"type": "native-unsupported"}
LIMIT = 4096
SHOWN_PROBLEMS = 20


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


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="run_evals.py", description="Run the eval cases.")
    parser.add_argument("--id", action="append", default=[], dest="ids")
    parser.add_argument("--spec", action="append", default=[], dest="specs")
    parser.add_argument("--fr", action="append", default=[], dest="frs")
    parser.add_argument("--story", action="append", default=[], dest="stories")
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--run-pending", action="store_true")
    parser.add_argument("--json", dest="json_path", default=None)
    parser.add_argument("--list", action="store_true", dest="list_only")
    parser.add_argument("--max-cost-usd", type=_cap, default=None)
    parser.add_argument("--affected-base", default=None)
    parser.add_argument("--deadline-minutes", type=_cap, default=None)
    return parser


def _why(err: Exception) -> str:
    """`: <first line of git's stderr>` for a failed git call, else nothing."""
    stderr = getattr(err, "stderr", b"") or b""
    text = (
        stderr.decode("utf-8", "replace") if isinstance(stderr, bytes) else str(stderr)
    )
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return f": {line[:200]}" if line else ""


def _step_summary(environ: Mapping[str, str], line: str) -> None:
    path = environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def _emit(out: TextIO, data: Mapping[str, Any]) -> None:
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
        while len(json.dumps(data, separators=(",", ":"))) + 1 > LIMIT and shown:
            shown.pop()
    _emit(out, data)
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
    return data


def _positive(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _execute(
    case: Mapping[str, Any],
    path: str,
    run_dir: Path,
    settings: Mapping[str, Any],
    left: float,
    root: Path,
    environ: Mapping[str, str],
    claude: Optional[Sequence[str]],
    options: Mapping[str, Any],
) -> report.Row:
    """Run one case on one path and return its report row."""
    base = run_dir.relative_to(root).as_posix()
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
        spaces = workspace.prepare_each(case, path, run_dir, root=root, environ=environ)
        expected = root / "evals" / "cases" / str(case["spec"]) / "expected"
        outcome = session.run_case(
            case,
            spaces,
            settings,
            left,
            graders.grade,
            always_on=always_on_for(case),
            path=path,
            claude=claude,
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
        release=bool(options["release"]),
        pinned_claude_code=str(settings["claude_code"]),
        run_pending=bool(options["run_pending"]),
    )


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
    try:
        args = _parser().parse_args(list(sys.argv[1:] if argv is None else argv))
    except _UsageError as err:
        return _stop(out, f"bad arguments: {err}")

    if args.affected_base is not None:
        try:
            affected = affected_specs.specs_for(args.affected_base, root)
        except (OSError, ValueError, subprocess.CalledProcessError) as err:
            return _stop(out, f"the affected specs could not be found{_why(err)}")
        if not affected:
            reason = "No spec is affected by this change."
            _emit(out, {"exit_code": 0, "skipped": reason})
            _step_summary(environ, f"Evals: skipped (exit 0). {reason}")
            return 0
        args.specs = [*args.specs, *affected]

    selection = {
        "ids": args.ids,
        "specs": args.specs,
        "frs": args.frs,
        "stories": args.stories,
        "release": args.release,
    }
    loaded = cases.load(selection, root=root)
    if loaded["problems"]:
        return _stop(out, "case validation failed", loaded["problems"])
    selected: List[Dict[str, Any]] = loaded["cases"]
    warnings: List[str] = list(loaded["warnings"])

    if args.list_only:
        _emit(
            out,
            {
                "exit_code": 0,
                "cases": [
                    {
                        "id": c["id"],
                        "status": c["status"],
                        "paths": list(c["paths"]),
                    }
                    for c in selected
                ],
                "warnings": warnings,
            },
        )
        return 0

    # the runs get a clean environment and no login but this key; a shell variable
    # that is set and not exported is not in `environ`, and every run says "Not logged in"
    starts = args.run_pending or any(c["status"] != "pending" for c in selected)
    if starts and not environ.get("ANTHROPIC_API_KEY"):
        return _stop(out, "ANTHROPIC_API_KEY is not set (or not exported)")
    try:
        settings = _load_harness(root)
    except ValueError as err:
        return _stop(out, str(err))
    cap: Optional[float] = args.max_cost_usd
    if cap is None and _positive(settings.get("max_cost_usd")):
        cap = float(settings["max_cost_usd"])
    if cap is None:
        return _stop(
            out,
            "no cost cap set: pass --max-cost-usd or set max_cost_usd in "
            "evals/harness.json",
        )

    moment = now or datetime.datetime.now(datetime.timezone.utc)
    folder = _run_dir(root, moment)
    rows: List[report.Row] = []
    spent = 0.0
    deadline: Optional[float] = None
    if args.deadline_minutes is not None:
        deadline = time.monotonic() + args.deadline_minutes * 60
        settings = {**settings, "deadline": deadline}
    for case in selected:
        for path in case["paths"]:
            if case["status"] == "pending" and not args.run_pending:
                row = report.row(case, [], path=path, release=args.release)
            elif deadline is not None and time.monotonic() >= deadline:
                row = report.row(
                    case,
                    [],
                    path=path,
                    base=f"evals/runs/{folder.name}/{case['id']}/{path}",
                    harness_error="run deadline reached",
                )
            else:
                options = {"release": args.release, "run_pending": args.run_pending}
                row = _execute(
                    case,
                    path,
                    folder / str(case["id"]) / path,
                    settings,
                    money.left(cap, spent),
                    root,
                    environ,
                    claude,
                    options,
                )
                if report.retry_worthy(row):
                    again = _execute(
                        case,
                        path,
                        folder / f"{case['id']}-retry" / path,
                        settings,
                        money.left(cap, spent + float(row["cost_usd"])),
                        root,
                        environ,
                        claude,
                        options,
                    )
                    row = report.retried(row, again)
            spent += float(row["cost_usd"])
            rows.append(row)
            sys.stderr.write(
                f"{row['id']} {row['path']}: {row['status']}, "
                f"{money.usd(spent)} USD spent\n"
            )

    rep = report.build(
        rows,
        started=moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        release=args.release,
        model=str(settings["model"]),
        claude_code=str(settings["claude_code"]),
        selection={k: v for k, v in selection.items() if v},
        max_cost_usd=cap,
        warnings=warnings,
    )
    json_path = report.write(rep, folder)
    if args.json_path:
        target = Path(args.json_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    out.write(report.summary_json(rep, json_path.relative_to(root).as_posix()))
    out.flush()
    code = rep["exit_code"]
    code = code if isinstance(code, int) else 1
    counts = ", ".join(f"{n} {k}" for k, n in rep["counts"].items() if n)
    _step_summary(environ, f"Evals: exit {code}. {counts or 'nothing ran'}.")
    return code


if __name__ == "__main__":
    sys.exit(main())
