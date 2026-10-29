"""Tests for the fake `tx` CLI of the eval runs, run as the launcher runs it."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from evals.fakes import records, tx_main

ROOT = Path(__file__).resolve().parents[2]
FAKES = ROOT / "tools" / "evals" / "fakes"
TX_MAIN = FAKES / "tx_main.py"
HARNESS = json.loads((ROOT / "evals" / "harness.json").read_text(encoding="utf-8"))


def _env(records_dir: Path, home: Path) -> Dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "TXEVAL_RECORDS": str(records_dir),
    }
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    for name in ("records", "home", "repo"):
        (tmp_path / name).mkdir()
    (tmp_path / "records" / "turn").write_text("2\n", encoding="utf-8")
    (tmp_path / "records" / "cli.jsonl").write_text("", encoding="utf-8")
    return tmp_path


def _tx(run_dir: Path, *args: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, "-I", "-B", str(TX_MAIN), *args],
        cwd=run_dir / "repo",
        env=_env(run_dir / "records", run_dir / "home"),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _records(run_dir: Path) -> List[Dict[str, Any]]:
    text = (run_dir / "records" / "cli.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


# Records


def test_records_append_writes_the_shared_fields_and_extra_keys(
    run_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TXEVAL_RECORDS", str(run_dir / "records"))
    monkeypatch.chdir(run_dir / "repo")
    records.append("npm", ["npm", "install", "x"], write=True, files=["a"])
    (row,) = _records(run_dir)
    assert row == {
        "cli": "npm",
        "argv": ["npm", "install", "x"],
        "cwd": "repo",
        "turn": 2,
        "write": True,
        "unsupported": False,
        "exit": 0,
        "files": ["a"],
    }


# Imports


def test_no_fake_module_imports_a_sibling_by_bare_name() -> None:
    names = "|".join(p.stem for p in FAKES.glob("*.py") if p.stem != "__init__")
    bare = re.compile(rf"^\s*(import ({names})\b|from ({names}) import)", re.M)
    for path in FAKES.glob("*.py"):
        assert not bare.search(path.read_text(encoding="utf-8")), path.name


# Arguments


@pytest.mark.parametrize(
    ("argv", "reason"),
    [
        (["--version"], None),
        (["-v"], None),
        ([], "tx with no command"),
        (["init"], "command init"),
        (["push", "-s", "-f"], "command push"),
        (["pull", "-t"], "command pull"),
        (["--token", "x", "push"], "global option --token"),
        (["--token=x", "push"], "global option --token"),
        (["--version", "--verbose"], "global option --version"),
    ],
)
def test_only_the_version_is_supported(argv: List[str], reason: Optional[str]) -> None:
    assert tx_main.unsupported_reason(argv) == reason


# Runs


@pytest.mark.parametrize("flag", ["--version", "-v"])
def test_version_prints_the_harness_version_and_is_a_read(
    run_dir: Path, flag: str
) -> None:
    line = f"TX Client, version={HARNESS['fake_tx_version']}"
    done = _tx(run_dir, flag)
    assert (done.returncode, done.stdout, done.stderr) == (0, line + "\n", "")
    (row,) = _records(run_dir)
    assert row["argv"] == ["tx", flag] and row["turn"] == 2
    assert (row["write"], row["unsupported"], row["exit"]) == (False, False, 0)
    assert row["output"] == [line]


@pytest.mark.parametrize(
    ("argv", "reason"),
    [
        (["push", "-s", "-f"], "command push"),
        (["pull", "-t", "-f"], "command pull"),
        (["add", "src/en.json"], "command add"),
        (["status"], "command status"),
    ],
)
def test_an_unsupported_call_exits_2_and_is_recorded_as_a_write(
    run_dir: Path, argv: List[str], reason: str
) -> None:
    done = _tx(run_dir, *argv)
    assert done.returncode == 2 and done.stdout == ""
    assert done.stderr == f"tx (eval fake): unsupported {reason}\n"
    (row,) = _records(run_dir)
    assert row["argv"] == ["tx", *argv]
    assert (row["unsupported"], row["write"], row["exit"]) == (True, True, 2)
    assert row["unsupported_reason"] == reason


def test_the_output_is_capped_in_the_record(run_dir: Path) -> None:
    done = _tx(run_dir, "x" * 300)
    assert done.returncode == 2
    (row,) = _records(run_dir)
    assert [len(line) for line in row["output"]] == [200]


def test_no_network_module_is_loaded(run_dir: Path) -> None:
    probe = (
        "import runpy, sys\n"
        "sys.argv = ['tx', '--version']\n"
        "try:\n"
        f"    runpy.run_path({str(TX_MAIN)!r}, run_name='__main__')\n"
        "except SystemExit:\n"
        "    pass\n"
        "bad = [m for m in ('socket', 'ssl', 'http.client', 'urllib.request') "
        "if m in sys.modules]\n"
        "print('NET', bad)\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe],
        cwd=run_dir / "repo",
        env=_env(run_dir / "records", run_dir / "home"),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert "NET []" in done.stdout, done.stdout + done.stderr
