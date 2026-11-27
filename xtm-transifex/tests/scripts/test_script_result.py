"""Unit tests for the shared result helper."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List

import pytest
from checks.script_contract import check_script_output
from script_result import fail, ok, parse_options, run

SHARED = Path(__file__).resolve().parents[2] / "plugin" / "scripts"
FAKE_SECRET = "tok_FAKE_0123456789_secret"


def _run_in_process(
    func: Callable[[], Any], capfd: pytest.CaptureFixture[str]
) -> "tuple[int, str, str]":
    """Call `func`, return (exit code, stdout, stderr)."""
    code = 0
    try:
        func()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    out = capfd.readouterr()
    return code, out.out, out.err


def _child(
    tmp_path: Path, body: str, env_extra: Dict[str, str]
) -> "tuple[bytes, bytes, int]":
    """Run `body` in a child interpreter that imports script_result by name."""
    script = tmp_path / "child_script.py"
    script.write_text(
        "import sys\n"
        f"sys.path[:0] = [{str(SHARED)!r}]\n"
        "from script_result import fail, ok, run\n" + body,
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-B", str(script)],
        capture_output=True,
        env=env,
        cwd=str(tmp_path),
        check=False,
    )
    return proc.stdout, proc.stderr, proc.returncode


# ok


def test_ok_small_value_is_compact_json(capfd: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run_in_process(lambda: ok({"files": 3, "names": ["a", "b"]}), capfd)
    assert code == 0
    assert out == '{"files":3,"names":["a","b"]}\n'


def test_ok_output_with_newline_is_at_most_4096_bytes(
    capfd: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # '{"a":"' + x * n + '"}' is 8 + n bytes of JSON; the line adds a newline
    inline = {"a": "x" * (4095 - 8)}  # 4095 JSON bytes: 4096 with the newline
    code, out, _ = _run_in_process(lambda: ok(inline), capfd)
    assert code == 0
    assert len(out.encode("utf-8")) == 4096
    assert json.loads(out) == inline

    over = {"a": "x" * (4096 - 8)}  # 4096 JSON bytes: 4097 with the newline
    code, out, _ = _run_in_process(lambda: ok(over, overflow_dir=str(tmp_path)), capfd)
    assert code == 0
    printed = json.loads(out)
    assert set(printed) == {"file", "bytes", "counts"}
    assert printed["bytes"] == len(Path(printed["file"]).read_bytes())
    assert len(out.encode("utf-8")) <= 4096


def test_ok_non_ascii_is_utf8_whatever_the_console(tmp_path: Path) -> None:
    body = 'ok({"text": "Ünïcödé 日本語 ✓"})\n'
    for encoding in ("ascii", "cp1252", "utf-8"):
        stdout, _, code = _child(tmp_path, body, {"PYTHONIOENCODING": encoding})
        assert code == 0
        assert stdout.decode("utf-8") == '{"text":"Ünïcödé 日本語 ✓"}\n'
        assert check_script_output(stdout, code) == {"ok": True}


def test_ok_uses_no_carriage_return(tmp_path: Path) -> None:
    stdout, _, _ = _child(tmp_path, 'ok({"a": 1})\n', {})
    assert b"\r" not in stdout


def test_ok_over_limit_writes_file(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    value = {"items": ["é" * 50] * 100}
    expected = json.dumps(value, indent=1, ensure_ascii=False)
    code, out, _ = _run_in_process(
        lambda: ok(value, counts={"items": 100}, overflow_dir=str(tmp_path)), capfd
    )
    assert code == 0
    printed = json.loads(out)
    assert set(printed) == {"file", "bytes", "counts"}
    assert printed["counts"] == {"items": 100}
    path = Path(printed["file"])
    assert path.parent == tmp_path
    raw = path.read_bytes()
    assert printed["bytes"] == len(raw) > 4096
    assert raw.decode("utf-8") == expected
    assert len(out.encode("utf-8")) <= 4096


def test_ok_over_limit_defaults_to_system_temp(
    capfd: pytest.CaptureFixture[str],
) -> None:
    code, out, _ = _run_in_process(lambda: ok({"a": "x" * 5000}), capfd)
    printed = json.loads(out)
    path = Path(printed["file"])
    try:
        assert code == 0
        assert printed["counts"] == {}
        assert path.resolve().parent == Path(tempfile.gettempdir()).resolve()
    finally:
        path.unlink()


def test_ok_over_limit_in_child_is_valid_contract(tmp_path: Path) -> None:
    body = (
        f'ok({{"a": "ü" * 5000}}, counts={{"n": 1}}, overflow_dir={str(tmp_path)!r})\n'
    )
    stdout, _, code = _child(tmp_path, body, {"PYTHONIOENCODING": "ascii"})
    assert check_script_output(stdout, code) == {"ok": True}
    assert json.loads(stdout)["counts"] == {"n": 1}


# fail


def test_fail_prints_error_and_exits_one(capfd: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run_in_process(
        lambda: fail("no-such-file", path="a.po", line=3), capfd
    )
    assert code == 1
    assert json.loads(out) == {"error": "no-such-file", "path": "a.po", "line": 3}
    assert out.count("\n") == 1


def test_fail_output_passes_the_contract(tmp_path: Path) -> None:
    stdout, _, code = _child(
        tmp_path, 'fail("bad ✗", n=1)\n', {"PYTHONIOENCODING": "ascii"}
    )
    assert code == 1
    assert check_script_output(stdout, code) == {"ok": True}


# parse_options


def test_parse_options_gives_each_name_and_value() -> None:
    args = ["--log", "a.log", "--repo", "."]
    assert parse_options(args, ("--repo", "--log")) == {"--log": "a.log", "--repo": "."}


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["--repo"], {"error": "usage"}),
        (["--other", "x"], {"error": "usage", "option": "--other"}),
        (["--repo", "a", "--repo", "b"], {"error": "usage", "option": "--repo"}),
    ],
    ids=["no-value", "unknown", "repeated"],
)
def test_parse_options_fails_with_usage(
    capfd: pytest.CaptureFixture[str], args: List[str], error: Dict[str, str]
) -> None:
    code, out, _ = _run_in_process(lambda: parse_options(args, ("--repo",)), capfd)
    assert code == 1
    assert json.loads(out) == error


# run


def test_run_passes_through_ok(capfd: pytest.CaptureFixture[str]) -> None:
    code, out, err = _run_in_process(lambda: run(lambda: ok({"a": 1})), capfd)
    assert (code, out, err) == (0, '{"a":1}\n', "")


def test_run_turns_exception_into_fail(capfd: pytest.CaptureFixture[str]) -> None:
    def main() -> None:
        raise KeyError("missing")

    code, out, _ = _run_in_process(lambda: run(main), capfd)
    printed = json.loads(out)
    assert code == 1
    assert out.count("\n") == 1  # nothing extra on stdout
    assert printed["error"] == "KeyError"
    assert printed["file"] == "test_script_result.py"
    assert isinstance(printed["line"], int)
    assert set(printed) == {"error", "file", "line"}
    assert check_script_output(out.encode("utf-8"), code) == {"ok": True}


def test_run_secret_never_leaves_the_process(
    capfd: pytest.CaptureFixture[str],
) -> None:
    def main() -> None:
        try:
            raise OSError(f"cannot read {FAKE_SECRET}")
        except OSError as inner:
            raise ValueError(f"token={FAKE_SECRET}") from inner

    code, out, err = _run_in_process(lambda: run(main), capfd)
    printed = json.loads(out)
    assert code == 1
    assert FAKE_SECRET not in out + err
    assert "Traceback" not in out + err
    assert printed["error"] == "ValueError"
    assert printed["file"] == "test_script_result.py"
    assert set(printed) == {"error", "file", "line"}


def test_run_in_child_keeps_stdout_clean_and_secret_out(tmp_path: Path) -> None:
    body = (
        "def main():\n"
        "    print('noise on stderr', file=sys.stderr)\n"
        f"    raise RuntimeError({FAKE_SECRET!r})\n"
        "\n"
        "run(main)\n"
    )
    stdout, stderr, code = _child(tmp_path, body, {})
    printed: Dict[str, Any] = json.loads(stdout)
    assert code == 1
    assert printed["error"] == "RuntimeError"
    assert printed["file"] == "child_script.py"
    assert printed["line"] == 6  # 3 preamble lines, raise on body line 3
    assert FAKE_SECRET.encode() not in stdout + stderr
    assert b"Traceback" not in stdout + stderr
    assert check_script_output(stdout, code) == {"ok": True}


def test_run_without_traceback_still_fails_cleanly(
    capfd: pytest.CaptureFixture[str],
) -> None:
    def main() -> None:
        exc = ValueError(FAKE_SECRET)
        exc.__traceback__ = None
        raise exc.with_traceback(None)

    code, out, err = _run_in_process(lambda: run(main), capfd)
    assert code == 1
    assert FAKE_SECRET not in out + err
    assert json.loads(out)["error"] == "ValueError"


def test_run_turns_a_usage_exit_into_fail(
    capfd: pytest.CaptureFixture[str],
) -> None:
    import argparse

    def main() -> None:
        parser = argparse.ArgumentParser(prog="x")
        parser.add_argument("path")
        parser.parse_args([])

    code, out, _ = _run_in_process(lambda: run(main), capfd)
    assert code == 1
    assert json.loads(out) == {"error": "usage"}
    assert out.count("\n") == 1


def test_run_usage_exit_in_child_is_valid_contract(tmp_path: Path) -> None:
    body = (
        "import argparse\n"
        "def main():\n"
        "    argparse.ArgumentParser(prog='x').parse_args(['--nope'])\n"
        "\n"
        "run(main)\n"
    )
    stdout, _, code = _child(tmp_path, body, {})
    assert code == 1
    assert json.loads(stdout) == {"error": "usage"}
    assert check_script_output(stdout, code) == {"ok": True}


def test_run_passes_through_exit_raised_by_fail(
    capfd: pytest.CaptureFixture[str],
) -> None:
    code, out, _ = _run_in_process(lambda: run(lambda: fail("boom", n=1)), capfd)
    assert code == 1
    assert json.loads(out) == {"error": "boom", "n": 1}
    assert out.count("\n") == 1


@pytest.mark.parametrize("value", [0, None])
def test_run_passes_through_exit_zero_and_none(
    value: Any, capfd: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as info:
        run(lambda: sys.exit(value))
    assert info.value.code == value
    assert capfd.readouterr().out == ""


# check_script_output accepts each result shape


@pytest.mark.parametrize("kind", ["inline", "overflow", "fail", "non-ascii"])
def test_checker_accepts_each_case(kind: str, tmp_path: Path) -> None:
    bodies: Dict[str, str] = {
        "inline": 'ok({"a": 1})\n',
        "overflow": f'ok({{"a": "x" * 5000}}, overflow_dir={str(tmp_path)!r})\n',
        "fail": 'fail("boom")\n',
        "non-ascii": 'ok({"a": "é"})\n',
    }
    stdout, _, code = _child(tmp_path, bodies[kind], {})
    assert check_script_output(stdout, code) == {"ok": True}
    assert code == (1 if kind == "fail" else 0)


def test_run_error_after_ok_goes_to_stderr_and_keeps_exit_zero(tmp_path: Path) -> None:
    body = (
        "def main():\n"
        "    try:\n"
        "        ok({'a': 1})\n"
        "    finally:\n"
        "        raise RuntimeError('late')\n"
        "\n"
        "run(main)\n"
    )
    stdout, stderr, code = _child(tmp_path, body, {})
    assert stdout == b'{"a":1}\n'
    assert code == 0
    assert b"RuntimeError" in stderr


def test_run_error_after_fail_keeps_exit_one_and_one_line(tmp_path: Path) -> None:
    body = (
        "def main():\n"
        "    try:\n"
        "        fail('first')\n"
        "    finally:\n"
        "        raise RuntimeError('late')\n"
        "\n"
        "run(main)\n"
    )
    stdout, _, code = _child(tmp_path, body, {})
    assert stdout == b'{"error":"first"}\n'
    assert code == 1


def test_fail_over_limit_writes_details_to_a_file(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    details = [{"rule": "x" * 50}] * 200
    code, out, _ = _run_in_process(lambda: fail("findings", findings=details), capfd)
    printed = json.loads(out)
    path = Path(printed["file"])
    try:
        assert code == 1
        assert set(printed) == {"error", "file", "bytes"}
        assert printed["error"] == "findings"
        assert len(out.encode("utf-8")) <= 4096
        assert json.loads(path.read_text(encoding="utf-8"))["findings"] == details
    finally:
        path.unlink()


def test_run_exit_in_a_finally_after_fail_keeps_exit_one(tmp_path: Path) -> None:
    body = (
        "def main():\n"
        "    try:\n"
        "        fail('first')\n"
        "    finally:\n"
        "        sys.exit(2)\n"
        "\n"
        "run(main)\n"
    )
    stdout, _, code = _child(tmp_path, body, {})
    assert stdout == b'{"error":"first"}\n'
    assert code == 1
