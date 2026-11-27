"""Tests for the logging `python3` of the eval runs."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from evals.fakes import python_main
from evals.graders.base import load_jsonl

from evals import paths

pytestmark = pytest.mark.skipif(
    paths.IS_WINDOWS, reason="the launcher is a POSIX shell script"
)

SCRIPT = (
    "import sys\n"
    "print(repr(sys.argv[1:]))\n"
    "print(sys.stdin.read(), end='')\n"
    "sys.exit(int(sys.argv[1]))\n"
)


@pytest.fixture
def run(tmp_path: Path) -> Path:
    """A run folder: `bin/python3`, the plugin copy with one script, `records/`."""
    plugin = tmp_path / "plugins" / "plugin"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "scripts" / "echo.py").write_text(SCRIPT, encoding="utf-8")
    for folder in ("bin", "records"):
        (tmp_path / folder).mkdir()
    (tmp_path / "records" / "turn").write_text("2\n", encoding="utf-8")
    paths.write_launcher(
        tmp_path / "bin" / "python3",
        Path(python_main.__file__),
        os.path.realpath(sys.executable),
        str(plugin),
    )
    return tmp_path


def _shell(
    run: Path, command: str, stdin: str = "", env: Optional[Dict[str, str]] = None
) -> "subprocess.CompletedProcess[str]":
    environ = {
        "PATH": f"{run / 'bin'}{os.pathsep}/usr/bin:/bin",
        "TXEVAL_RECORDS": str(run / "records"),
        "S": str(run / "plugins" / "plugin" / "scripts" / "echo.py"),
    }
    environ.update(env or {})
    return subprocess.run(
        ["/bin/sh", "-c", command],
        input=stdin,
        env=environ,
        cwd=run,
        capture_output=True,
        text=True,
        timeout=60,
    )


def _rows(run: Path) -> List[Dict[str, Any]]:
    return load_jsonl(run / "records" / "cli.jsonl")


def test_a_script_call_runs_unchanged_and_logs_script_args_and_exit(run: Path) -> None:
    done = _shell(
        run,
        "python3 -I -B plugins/plugin/scripts/echo.py 3 'a b' '' 'é\"q'",
        stdin="from stdin\n",
    )
    assert done.returncode == 3
    assert done.stdout == "['3', 'a b', '', 'é\"q']\nfrom stdin\n"
    assert _rows(run) == [
        {
            "cli": "python3",
            "argv": [
                "python3",
                "-I",
                "-B",
                "plugins/plugin/scripts/echo.py",
                "3",
                "a b",
                "",
                'é"q',
            ],
            "cwd": run.name,
            "turn": 2,
            "write": False,
            "unsupported": False,
            "exit": 3,
            "script": "scripts/echo.py",
        }
    ]


def test_calls_through_a_variable_c_m_and_stdin_all_land(run: Path) -> None:
    done = _shell(
        run,
        'python3 -IB "$S" 0; python3 -c "print(1)"; python3 -m this >/dev/null;'
        " echo 'print(2)' | python3 -; python3 -W ignore -X utf8 \"$S\" 0",
    )
    assert done.returncode == 0, done.stderr
    assert [(row["script"], row["exit"]) for row in _rows(run)] == [
        ("scripts/echo.py", 0),
        (None, 0),
        (None, 0),
        (None, 0),
        ("scripts/echo.py", 0),
    ]


def test_a_script_outside_the_plugin_logs_no_script(run: Path) -> None:
    (run / "own.py").write_text("pass\n", encoding="utf-8")
    assert _shell(run, "python3 own.py").returncode == 0
    assert _rows(run)[0]["script"] is None


def test_a_call_killed_by_a_signal_exits_and_logs_as_the_shell_reports_it(
    run: Path,
) -> None:
    done = _shell(run, "python3 -c 'import os; os.kill(os.getpid(), 15)'")
    assert done.returncode == 143
    assert _rows(run)[0]["exit"] == 143


def test_without_a_log_the_call_still_runs_unchanged(run: Path) -> None:
    done = _shell(run, 'python3 "$S" 4', stdin="x", env={"TXEVAL_RECORDS": ""})
    assert (done.returncode, done.stdout, done.stderr) == (4, "['4']\nx", "")


@pytest.mark.parametrize(
    ("args", "script"),
    [
        (["-I", "-B", "a.py", "check"], "a.py"),
        (["-IB", "a.py"], "a.py"),
        (["-W", "ignore", "a.py"], "a.py"),
        (["-Wignore", "a.py"], "a.py"),
        (["--", "a.py"], "a.py"),
        (["-c", "a.py"], None),
        (["-Ic", "print(1)", "a.py"], None),
        (["-m", "pip", "install", "x"], None),
        (["-"], None),
        (["--version"], None),
        ([], None),
    ],
)
def test_the_script_is_read_from_the_command_line(
    args: List[str], script: Optional[str]
) -> None:
    assert python_main.script_of(args) == script
