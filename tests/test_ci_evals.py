"""Tests for the CI eval runner."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import ci_evals as ci_module
import pytest
from ci_evals import ci_evals

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "ci_evals.py"
SECRET = "sk-ant-secret-value-123"

FAKE_RUNNER = """\
import json, os, sys
print(json.dumps({"argv": sys.argv[1:], "key": bool(os.environ.get("ANTHROPIC_API_KEY"))}))
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""


def _base_env() -> Dict[str, str]:
    """What Windows needs to start Python in a child, and nothing else."""
    keep = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR")
    return {k: v for k, v in os.environ.items() if k.upper() in keep}


def _fake(root: Path) -> None:
    (root / "tools").mkdir(exist_ok=True)
    (root / "tools" / "run_evals.py").write_text(FAKE_RUNNER)


def _run(root: Path, specs: List[str], env: Dict[str, str]) -> Dict[str, object]:
    return ci_evals(
        specs, root=root, env={**_base_env(), **env}, command=[sys.executable]
    )


def test_no_specs_is_skipped(tmp_path: Path) -> None:
    result = _run(tmp_path, [], {})
    assert result["status"] == "skipped"
    assert result["exit_code"] == 0


def test_no_specs_skipped_even_with_runner(tmp_path: Path) -> None:
    _fake(tmp_path)
    assert _run(tmp_path, [], {})["status"] == "skipped"


def test_no_runner_is_pending_without_key(tmp_path: Path) -> None:
    result = _run(tmp_path, ["001"], {})
    assert result["status"] == "pending"
    assert result["exit_code"] == 0


def test_no_runner_is_pending_with_key(tmp_path: Path) -> None:
    result = _run(tmp_path, ["001"], {"ANTHROPIC_API_KEY": SECRET})
    assert result["status"] == "pending"
    assert SECRET not in json.dumps(result)


def test_runner_receives_repeated_spec_args(tmp_path: Path, capfd) -> None:  # type: ignore[no-untyped-def]
    _fake(tmp_path)
    result = _run(tmp_path, ["001", "011"], {"ANTHROPIC_API_KEY": SECRET})
    assert result["status"] == "ran"
    assert result["exit_code"] == 0
    out = capfd.readouterr().out
    assert '"argv": ["' in out
    assert json.loads(out.strip().splitlines()[0])["argv"] == [
        "--spec",
        "001",
        "--spec",
        "011",
    ]


def test_runner_exit_code_passes_through(tmp_path: Path) -> None:
    _fake(tmp_path)
    env = {"ANTHROPIC_API_KEY": SECRET, "FAKE_EXIT": "3"}
    result = _run(tmp_path, ["001"], env)
    assert result["exit_code"] == 3
    assert result["status"] == "ran"


def test_missing_key_is_error(tmp_path: Path) -> None:
    _fake(tmp_path)
    result = _run(tmp_path, ["001"], {})
    assert result["status"] == "error"
    assert result["exit_code"] == 1


def test_empty_key_is_error(tmp_path: Path) -> None:
    _fake(tmp_path)
    assert _run(tmp_path, ["001"], {"ANTHROPIC_API_KEY": ""})["status"] == "error"


def test_summary_written(tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    result = ci_evals(
        ["001"],
        root=tmp_path,
        env={"GITHUB_STEP_SUMMARY": str(summary)},
        command=[sys.executable],
    )
    assert result["status"] == "pending"
    assert "pending" in summary.read_text()


def _cli(
    root: Path, args: List[str], stdin: str, env: Dict[str, str]
) -> "subprocess.CompletedProcess[str]":
    full = {"PATH": "", **_base_env(), **env}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=root,
        input=stdin,
        capture_output=True,
        text=True,
        env=full,
    )


def test_cli_pending_from_stdin_json(tmp_path: Path) -> None:
    proc = _cli(
        tmp_path, [], json.dumps({"specs": ["001"], "files": 1, "unmapped": 0}), {}
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["status"] == "pending"


def test_cli_skipped_with_no_specs(tmp_path: Path) -> None:
    proc = _cli(tmp_path, [], json.dumps({"specs": []}), {})
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["status"] == "skipped"


def test_cli_missing_key_does_not_print_key(tmp_path: Path) -> None:
    _fake(tmp_path)
    proc = _cli(tmp_path, ["--spec", "001"], "", {})
    assert proc.returncode == 1
    assert json.loads(proc.stdout.strip().splitlines()[-1])["status"] == "error"
    assert SECRET not in proc.stdout + proc.stderr


def test_cli_rejects_stdin_json_without_a_specs_list(tmp_path: Path) -> None:
    for text in ('{"error":"x"}', '{"specs":"001"}', "[]", '"001"'):
        proc = _cli(tmp_path, [], text, {})
        assert proc.returncode == 1, (text, proc.stdout, proc.stderr)
        assert "usage" in proc.stderr
        assert json.loads(proc.stdout) == {"error": "usage"}


def test_cli_with_a_key_never_prints_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    _fake(tmp_path)
    summary = tmp_path / "summary.md"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(ci_module, "DEFAULT_COMMAND", [sys.executable])
    with pytest.raises(SystemExit) as info:
        ci_module.main(["--spec", "001"])
    assert info.value.code == 0
    out = capfd.readouterr()
    assert '"status":"ran"' in out.out
    assert '"key": true' in out.out  # the runner got the key
    assert SECRET not in out.out + out.err + summary.read_text()


def test_cli_passes_the_runner_exit_code_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    _fake(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    monkeypatch.setenv("FAKE_EXIT", "3")
    monkeypatch.setattr(ci_module, "DEFAULT_COMMAND", [sys.executable])
    with pytest.raises(SystemExit) as info:
        ci_module.main(["--spec", "001"])
    assert info.value.code == 3
    last = json.loads(capfd.readouterr().out.strip().splitlines()[-1])
    assert last["error"] == "Eval runner failed."
    assert last["exit_code"] == 3
