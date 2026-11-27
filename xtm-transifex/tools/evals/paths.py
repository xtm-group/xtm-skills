"""Path hook: what a run's path adds to its workspace.

A path is how the run reaches Transifex: `cli` with the fake `tx` CLI
installed, `mcp` with no `tx` CLI, and `-`, the plain single run (no `tx`
either). The module also holds `HarnessError` and the `IS_WINDOWS` flag. Dev
tooling; never shipped.

`prepare_path(path, workspace)` returns `{"bin": [...], "secrets": [...]}`:
directories to put at the front of the run's `PATH`, and extra secrets to
plant, in the shape of a case's `secrets` entries (a `value` given here is the
one planted). On `cli` it writes `<run_dir>/bin/tx`, a launcher for the fake,
`records/fake-tx.json` with the repo copy's path (the fake tells a pull outside
the repo from it) and `home/.transifexrc` with a token generated for this run,
returned as the secret `tx-cli-token`.
"""

from __future__ import annotations

import json
import secrets
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, Mapping

# Eval sessions need the Bash sandbox, so they run only where this is False. The
# process-group kill in `process.py` keeps a literal `sys.platform` check,
# because mypy narrows platform-specific `os` calls only on that form.
IS_WINDOWS = sys.platform == "win32"

ROOT = Path(__file__).resolve().parents[2]
FAKE_TX = Path(__file__).resolve().parent / "fakes" / "tx_main.py"
HOST = "https://app.transifex.com"
REST_HOST = "https://rest.api.transifex.com"
TOKEN_SECRET = "tx-cli-token"


class HarnessError(Exception):
    """The harness itself failed, not the plugin under test: reported as `error`."""


def default_fake_tx_version() -> str:
    harness = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))
    return str(harness["fake_tx_version"])


def write_launcher(path: Path, script: Path, *args: str) -> None:
    """A `#!/bin/sh` launcher that runs `script` with `args`, over any binary at `path`."""
    path.unlink(missing_ok=True)  # a link to a real binary: not its target
    # -I: no PYTHON* variables, nothing from the working folder; -B: no .pyc in the repo
    command = shlex.join([sys.executable, "-I", "-B", str(script), *args])
    path.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
    path.chmod(0o755)


def _place_cli(run_dir: Path, repo: Path) -> Dict[str, Any]:
    launcher = run_dir / "bin" / "tx"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    write_launcher(launcher, FAKE_TX)
    records = run_dir / "records"
    records.mkdir(parents=True, exist_ok=True)
    (records / "fake-tx.json").write_text(json.dumps({"repo": str(repo)}), "utf-8")
    token = "txfake_" + secrets.token_hex(16)
    home = run_dir / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / ".transifexrc").write_text(
        f"[{HOST}]\nrest_hostname = {REST_HOST}\ntoken = {token}\n", encoding="utf-8"
    )
    return {"bin": [], "secrets": [{"name": TOKEN_SECRET, "value": token}]}


def prepare_path(path: str, workspace: Mapping[str, Any]) -> Dict[str, Any]:
    if path in ("-", "mcp"):
        return {"bin": [], "secrets": []}
    if path == "cli":
        return _place_cli(Path(workspace["run_dir"]), Path(workspace["repo"]))
    raise HarnessError(f"unknown path {path!r}")
