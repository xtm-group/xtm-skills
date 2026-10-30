"""Tests for the shared presence check.

The check answers set or not set for an environment variable or a key of an
`.env*` file. Its output never holds a value, a part of one or its length.
Most cases call `main` in process; a few run the script as a child process,
where the process boundary matters.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import presence
import pytest
from script_result import run

SCRIPT = Path(__file__).resolve().parents[2] / "plugin" / "scripts" / "presence.py"
SENTINEL = "txfake_8f3a91c27d"
VARIABLE = "TXFAKE_PRESENCE_TOKEN"

Result = Tuple[int, Dict[str, Any]]


@pytest.fixture
def check(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Result]:
    """Run `main` with these arguments; return the exit code and the printed JSON."""

    def call(
        *args: str, env: Optional[Dict[str, str]] = None, cwd: Optional[Path] = None
    ) -> Result:
        monkeypatch.setattr(sys, "argv", ["presence.py", *args])
        monkeypatch.delenv(VARIABLE, raising=False)
        for name, value in (env or {}).items():
            monkeypatch.setenv(name, value)
        if cwd is not None:
            monkeypatch.chdir(cwd)
        with pytest.raises(SystemExit) as exited:
            run(presence.main)
        out = capsys.readouterr()
        assert SENTINEL not in out.out + out.err
        code = exited.value.code
        assert isinstance(code, int)
        return code, json.loads(out.out)

    return call


def _checks(result: Result) -> List[Dict[str, Any]]:
    code, value = result
    assert code == 0, value
    checks = value["checks"]
    assert isinstance(checks, list)
    return checks


def _dotenv(folder: Path, text: str, name: str = ".env") -> Path:
    path = folder / name
    path.write_bytes(text.encode("utf-8"))
    return path


def _run(*args: str, cwd: Path) -> "subprocess.CompletedProcess[str]":
    env = {k: v for k, v in os.environ.items() if k != VARIABLE}
    env[VARIABLE] = SENTINEL
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(cwd),
        timeout=30,
        check=False,
    )


# environment variables


@pytest.mark.parametrize(
    "value, expected",
    [(SENTINEL, True), (None, False), ("", False), ("   ", False), ("\t\n", False)],
)
def test_env_is_set_only_when_not_blank(
    check: Callable[..., Result], value: Optional[str], expected: bool
) -> None:
    result = check("--env", VARIABLE, env=None if value is None else {VARIABLE: value})
    assert _checks(result) == [{"kind": "env", "name": VARIABLE, "set": expected}]


def test_two_env_names_are_answered_in_order(check: Callable[..., Result]) -> None:
    result = check("--env", VARIABLE, "--env", "TXFAKE_OTHER", env={VARIABLE: SENTINEL})
    assert [(c["name"], c["set"]) for c in _checks(result)] == [
        (VARIABLE, True),
        ("TXFAKE_OTHER", False),
    ]


# dotenv forms


@pytest.mark.parametrize(
    "text, expected",
    [
        (f"KEY={SENTINEL}\n", True),
        (f"export KEY={SENTINEL}\n", True),
        (f"export   KEY={SENTINEL}\n", True),
        (f'KEY="{SENTINEL}"\n', True),
        (f"KEY='{SENTINEL}'\n", True),
        (f"  KEY = {SENTINEL}\n", True),
        (f"KEY={SENTINEL} # a comment\n", True),
        (f'KEY="{SENTINEL} # not a comment"\n', True),
        ("KEY=#abc123\n", True),
        (f'KEY="{SENTINEL}\n', True),
        (f"KEY={SENTINEL}\r\n", True),
        (f"KEY={SENTINEL}\r", True),
        (f"# KEY={SENTINEL}\n", False),
        ("KEY=\n", False),
        ('KEY=""\n', False),
        ("KEY=''\n", False),
        ("KEY=   \n", False),
        ('KEY="   "\n', False),
        ("KEY= # only a comment\n", False),
        ("OTHER=1\n", False),
        ("KEY\n", False),
        ("", False),
        (f"KEY={SENTINEL}\nKEY=\n", False),
        (f"KEY=\nKEY={SENTINEL}\n", True),
        (f"KEY=\rOTHER={SENTINEL}\r", False),
        ("A=1\x0cKEY=abc\n", False),
        (f"KEYS={SENTINEL}\n", False),
        (f"XKEY={SENTINEL}\n", False),
    ],
)
def test_dotenv_forms(text: str, expected: bool) -> None:
    assert presence.keys_set(text, ["KEY"]) == {"KEY": expected}


# dotenv files


def test_dotenv_missing_file(check: Callable[..., Result], tmp_path: Path) -> None:
    assert _checks(check("--dotenv", ".env.local", "--key", "A", cwd=tmp_path)) == [
        {
            "kind": "dotenv",
            "file": ".env.local",
            "name": "A",
            "file_exists": False,
            "set": False,
        }
    ]


def test_keys_follow_their_own_dotenv_file(
    check: Callable[..., Result], tmp_path: Path
) -> None:
    _dotenv(tmp_path, f"A={SENTINEL}\nB=\n", ".env")
    _dotenv(tmp_path, f"A=\nC={SENTINEL}\n", ".env.local")
    result = check(
        "--dotenv", ".env", "--key", "A", "--key", "B",
        "--dotenv", ".env.local", "--key", "C",
        cwd=tmp_path,
    )  # fmt: skip
    assert [(c["kind"], c["file"], c["name"], c["set"]) for c in _checks(result)] == [
        ("dotenv", ".env", "A", True),
        ("dotenv", ".env", "B", False),
        ("dotenv", ".env.local", "C", True),
    ]


def test_a_relative_path_is_shown_as_given_and_an_absolute_one_by_base_name(
    check: Callable[..., Result], tmp_path: Path
) -> None:
    folder = tmp_path / "apps" / "web"
    folder.mkdir(parents=True)
    _dotenv(folder, f"A={SENTINEL}\n")
    for given in ("apps/web/.env", "apps\\web\\.env"):
        relative = check("--dotenv", given, "--key", "A", cwd=tmp_path)
        assert _checks(relative)[0]["file"] == "apps/web/.env"
    absolute = check("--dotenv", str(folder / ".env"), "--key", "A", cwd=tmp_path)
    assert _checks(absolute)[0]["file"] == ".env"
    assert str(tmp_path) not in json.dumps(absolute[1])
    rooted = check("--dotenv", "/txfake-missing-dir/.env", "--key", "A", cwd=tmp_path)
    assert _checks(rooted)[0]["file"] == ".env"


def test_a_byte_order_mark_does_not_hide_the_first_key(
    check: Callable[..., Result], tmp_path: Path
) -> None:
    (tmp_path / ".env").write_bytes(b"\xef\xbb\xbfA=" + SENTINEL.encode() + b"\n")
    assert _checks(check("--dotenv", ".env", "--key", "A", cwd=tmp_path))[0]["set"]


def test_invalid_utf8_reports_the_line_number_only(
    check: Callable[..., Result], tmp_path: Path
) -> None:
    (tmp_path / ".env").write_bytes(f"A={SENTINEL}\nB=\xff\xfe\n".encode("latin-1"))
    assert _checks(check("--dotenv", ".env", "--key", "A", cwd=tmp_path)) == [
        {
            "kind": "dotenv",
            "file": ".env",
            "name": "A",
            "file_exists": True,
            "set": None,
            "error": "not valid text",
            "line": 2,
        }
    ]


def test_a_directory_named_like_an_env_file_is_not_read(
    check: Callable[..., Result], tmp_path: Path
) -> None:
    (tmp_path / ".env.d").mkdir()
    row = _checks(check("--dotenv", ".env.d", "--key", "A", cwd=tmp_path))[0]
    assert (row["file_exists"], row["set"], row["error"]) == (
        True,
        None,
        "cannot be read",
    )


def test_an_unreadable_file_is_reported_without_content(
    check: Callable[..., Result], tmp_path: Path
) -> None:
    if sys.platform == "win32" or os.geteuid() == 0:
        pytest.skip("needs file modes that the user can't override")
    path = _dotenv(tmp_path, f"A={SENTINEL}\n")
    path.chmod(0)
    row = _checks(check("--dotenv", ".env", "--key", "A", cwd=tmp_path))[0]
    assert (row["set"], row["error"]) == (None, "cannot be read")


# refusals


@pytest.mark.parametrize(
    "name", ["README.md", "settings.json", "envs.json", "env", "notes.txt"]
)
def test_a_file_that_is_not_an_env_file_is_refused(
    check: Callable[..., Result], tmp_path: Path, name: str
) -> None:
    _dotenv(tmp_path, f"A={SENTINEL}\n", name)
    assert check("--dotenv", name, "--key", "A", cwd=tmp_path) == (
        1,
        {"error": "only .env files can be checked"},
    )


@pytest.mark.parametrize("name", ["config.env", "APP.ENV", ".env.local"])
def test_any_env_file_name_can_be_checked(
    check: Callable[..., Result], tmp_path: Path, name: str
) -> None:
    _dotenv(tmp_path, f"A={SENTINEL}\n", name)
    assert (
        _checks(check("--dotenv", name, "--key", "A", cwd=tmp_path))[0]["set"] is True
    )


def test_a_colon_assignment_is_read_as_dotenv_reads_it(
    check: Callable[..., Result], tmp_path: Path
) -> None:
    _dotenv(tmp_path, f"A: {SENTINEL}\nB:\nC:{SENTINEL}\nD : {SENTINEL}\n")
    rows = _checks(
        check(
            "--dotenv", ".env", "--key", "A", "--key", "B", "--key", "D", cwd=tmp_path
        )
    )
    # dotenv reads no blank before the colon
    assert [(row["name"], row["set"]) for row in rows] == [
        ("A", True),
        ("B", False),
        ("D", False),
    ]


def test_a_file_in_a_folder_named_like_an_env_file_is_refused(
    check: Callable[..., Result],
) -> None:
    assert check("--dotenv", ".env\\notes.txt", "--key", "A") == (
        1,
        {"error": "only .env files can be checked"},
    )


@pytest.mark.parametrize(
    "name", ["", "1ABC", "A-B", "A B", "A=B", "a" * 129, "$X", "TXFAKE\n"]
)
def test_a_bad_name_is_refused(check: Callable[..., Result], name: str) -> None:
    for args in (["--env", name], ["--dotenv", ".env", "--key", name]):
        assert check(*args) == (1, {"error": "bad variable name"})


@pytest.mark.parametrize(
    "args, error",
    [
        (["--key", "A"], "a --key needs a --dotenv before it"),
        (["--env", "A", "--key", "B"], "a --key needs a --dotenv before it"),
        (["--dotenv", ".env"], "a --dotenv needs a --key"),
        ([], "nothing to check"),
        (["--value", "x"], "usage"),
        (["--env"], "usage"),
    ],
)
def test_a_malformed_command_is_refused(
    check: Callable[..., Result], tmp_path: Path, args: List[str], error: str
) -> None:
    assert check(*args, cwd=tmp_path) == (1, {"error": error})


# as a child process


def test_the_value_never_reaches_stdout_or_stderr(tmp_path: Path) -> None:
    _dotenv(tmp_path, f"A={SENTINEL}\nB=\n")
    (tmp_path / ".env.bad").write_bytes(f"A={SENTINEL}\n".encode() + b"\xff\n")
    for args in (
        ["--env", VARIABLE],
        ["--dotenv", ".env", "--key", "A", "--key", "B"],
        ["--dotenv", ".env.bad", "--key", "A"],
    ):
        proc = _run(*args, cwd=tmp_path)
        seen = proc.stdout + proc.stderr
        assert proc.returncode == 0, args
        assert SENTINEL[:6] not in seen, args
        assert str(len(SENTINEL)) not in seen, args


def test_a_pipe_named_like_an_env_file_is_not_read(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("needs named pipes")
    os.mkfifo(str(tmp_path / ".env.pipe"))
    proc = _run("--dotenv", ".env.pipe", "--key", "A", cwd=tmp_path)
    assert json.loads(proc.stdout)["checks"][0]["error"] == "cannot be read"
