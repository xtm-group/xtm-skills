"""Run the eval command for CI, or report it pending.

Dev tooling; never shipped. `ci_evals(specs)` returns
`{"status": "skipped" | "pending" | "ran" | "error", "exit_code": n, "reason": "..."}`
and also appends it to the GitHub step summary when `GITHUB_STEP_SUMMARY` is set.

- No specs: `skipped`, exit 0 (docs-only change).
- No `tools/run_evals.py` yet: `pending`, exit 0, even with no API key.
- Otherwise `ANTHROPIC_API_KEY` must be set (else `error`, exit 1); the runner
  is called with `--spec <id>` per spec and its exit code is passed through.
The key is never printed.

CLI: `--spec <id>` (repeatable), or the JSON of `affected_specs.py` on stdin.
It follows the shipped script contract: one JSON line; a non-zero exit code
prints `{"error": <reason>, ...}` with the runner's exit code, and a usage
error prints `{"error": "usage"}` and exits 1.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

_SCRIPTS = Path(__file__).resolve().parents[1] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from script_result import fail, ok, run  # noqa: E402

KEY_VAR = "ANTHROPIC_API_KEY"
DEFAULT_COMMAND = ["uv", "run", "python"]


def _result(status: str, exit_code: int, reason: str) -> Dict[str, object]:
    return {"status": status, "exit_code": exit_code, "reason": reason}


def _write_summary(result: Dict[str, object], env: Mapping[str, str]) -> None:
    path = env.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    line = (
        f"Evals: {result['status']} (exit {result['exit_code']}). {result['reason']}\n"
    )
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line)


def ci_evals(
    specs: Sequence[str],
    root: Path = Path("."),
    env: Optional[Mapping[str, str]] = None,
    command: Optional[Sequence[str]] = None,
) -> Dict[str, object]:
    environ: Mapping[str, str] = os.environ if env is None else env
    runner = Path(root) / "tools" / "run_evals.py"
    if not specs:
        result = _result("skipped", 0, "No spec is affected by this change.")
    elif not runner.is_file():
        result = _result("pending", 0, "tools/run_evals.py does not exist yet.")
    elif not environ.get(KEY_VAR):
        result = _result("error", 1, f"{KEY_VAR} is not set.")
    else:
        argv = [*(command or DEFAULT_COMMAND), str(runner)]
        for spec in specs:
            argv += ["--spec", spec]
        child_env = dict(environ)
        sys.stdout.flush()
        code = subprocess.run(argv, cwd=root, env=child_env).returncode
        reason = "Eval runner finished." if code == 0 else "Eval runner failed."
        result = _result("ran", code, reason)
    _write_summary(result, environ)
    return result


def _parse(args: List[str]) -> List[str]:
    specs: List[str] = []
    i = 0
    while i < len(args):
        if args[i] == "--spec" and i + 1 < len(args):
            specs.append(args[i + 1])
            i += 2
        else:
            raise ValueError("bad arguments")
    if not specs and not sys.stdin.isatty():
        text = sys.stdin.read().strip()
        if text:
            data = json.loads(text)
            if not isinstance(data, dict) or not isinstance(data.get("specs"), list):
                raise ValueError("bad stdin")
            specs = [str(s) for s in data["specs"]]
    return specs


def main(argv: Optional[List[str]] = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    try:
        specs = _parse(args)
    except (ValueError, AttributeError):
        sys.stderr.write(
            "usage: ci_evals.py [--spec <id> ...] (or affected_specs JSON on stdin)\n"
        )
        fail("usage")
    result = ci_evals(specs)
    code = result["exit_code"]
    if code != 0:
        try:
            fail(str(result["reason"]), **result)
        except SystemExit:
            sys.exit(code if isinstance(code, int) else 1)
    ok(result)


if __name__ == "__main__":
    run(main)
