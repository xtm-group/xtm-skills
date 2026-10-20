from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"


def test_claude_plugin_validate_accepts_the_plugin() -> None:
    claude = shutil.which("claude")
    assert claude is not None, (
        "Claude Code CLI not found: install it and put `claude` on PATH"
    )
    proc = subprocess.run(
        [claude, "plugin", "validate", "--strict", "--json", str(PLUGIN)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"claude plugin validate failed:\n{output}"
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return
    assert not (isinstance(report, dict) and report.get("errors")), output
