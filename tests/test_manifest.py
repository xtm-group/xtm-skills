from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"


def parse_report(stdout: str) -> Dict[str, Any]:
    try:
        report = json.loads(stdout)
    except json.JSONDecodeError:
        pytest.fail(f"claude plugin validate did not print JSON:\n{stdout}")
    assert isinstance(report, dict), f"unexpected report:\n{stdout}"
    return report


def test_parse_report_fails_on_non_json_output() -> None:
    with pytest.raises(pytest.fail.Exception) as info:
        parse_report("not json at all")
    assert "not json at all" in str(info.value)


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
    report = parse_report(proc.stdout)
    assert report.get("success") is True, output
    assert report["manifest"]["errors"] == [], output
