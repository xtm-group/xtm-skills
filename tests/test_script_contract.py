"""Tests for the script output contract.

Every shipped entry-point script runs with `-I -B` on its `tests/contract/`
cases. Temporary plugin trees are built in `tmp_path` at test time.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from checks.script_contract import (
    check_contract,
    check_samples,
    check_script_output,
    run_sample,
)

REPO = Path(__file__).resolve().parent.parent
SAMPLES = REPO / "tests" / "fixtures" / "scripts"
CHECK_SCRIPT = REPO / "tools" / "checks" / "script_contract.py"

GOOD = b'{"files":3}'
ENTRY = 'import sys\n\nif __name__ == "__main__":\n    sys.stdout.write("{}")\n'


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _reasons(result: Dict[str, Any]) -> List[str]:
    return [f["rule"] for f in result["findings"]]


# check_script_output


def test_good_output_is_ok() -> None:
    assert check_script_output(GOOD + b"\n", 0) == {"ok": True}


def test_error_result_with_exit_one_is_ok() -> None:
    assert check_script_output(b'{"error":"boom"}', 1) == {"ok": True}


@pytest.mark.parametrize(
    ("stdout", "code", "reason"),
    [
        (b'hi\n{"a":1}\n', 0, "extra-text"),
        (b'{"a":1}\n{"b":2}', 0, "extra-text"),
        (b'{"a":1} done', 0, "extra-text"),
        (b"done", 0, "not-json"),
        (b"", 0, "not-json"),
        pytest.param(
            b'{"a":"' + b"x" * 5000 + b'"}', 0, "too-large", id="too-large-output"
        ),
        (b'{"a":"\xff"}', 0, "not-utf8"),
        (b'{"failed":true}', 1, "error-without-field"),
        (b'{"error":3}', 1, "error-without-field"),
        (b"[1]", 2, "error-without-field"),
        (b'{"error":"boom"}', 0, "error-with-zero-exit"),
    ],
)
def test_each_failure_reason(stdout: bytes, code: int, reason: str) -> None:
    assert check_script_output(stdout, code) == {"ok": False, "reason": reason}


def test_size_limit_is_4096_bytes() -> None:
    pad = 4096 - len(b'{"a":""}')
    assert check_script_output(b'{"a":"' + b"x" * pad + b'"}', 0)["ok"] is True
    assert check_script_output(b'{"a":"' + b"x" * (pad + 1) + b'"}', 0) == {
        "ok": False,
        "reason": "too-large",
    }


def test_non_ascii_utf8_is_ok() -> None:
    assert check_script_output('{"a":"Zürich 日本語"}'.encode("utf-8"), 0)["ok"]


def test_cp1252_bytes_are_not_utf8() -> None:
    # What a script prints on a Windows console that is not set to UTF-8.
    assert check_script_output('{"a":"Zürich"}'.encode("cp1252"), 0) == {
        "ok": False,
        "reason": "not-utf8",
    }


# the sample scripts


def test_each_sample_gives_its_reason() -> None:
    samples = sorted(SAMPLES.glob("sample_*.py"))
    assert len(samples) == 8
    for sample in samples:
        got = run_sample(sample)
        stem = sample.stem[len("sample_") :]
        if stem.startswith("ok_"):
            assert got == {"ok": True}, sample.name
        else:
            reason = stem[len("bad_") :].replace("_", "-")
            assert got == {"ok": False, "reason": reason}, sample.name


def test_samples_check_is_clean_and_counts_all() -> None:
    result = check_samples(SAMPLES)
    assert result == {"samples": 8, "findings": []}


def test_samples_check_reports_a_mismatch(tmp_path: Path) -> None:
    _write(tmp_path / "sample_ok_wrong.py", 'print("not json")\n')
    result = check_samples(tmp_path)
    assert result["samples"] == 1
    assert [f["rule"] for f in result["findings"]] == ["sample-mismatch"]


# the shipped scripts


def test_real_plugin_runs_every_shipped_script_clean() -> None:
    shipped = [
        p
        for p in list((REPO / "plugin" / "scripts").glob("*.py"))
        + list((REPO / "plugin" / "skills").glob("*/scripts/*.py"))
        if "__main__" in p.read_text(encoding="utf-8")
    ]
    result = check_contract(REPO)
    assert result["findings"] == []
    assert result["scripts"] == len(shipped)


def test_no_shipped_script_reports_zero(tmp_path: Path) -> None:
    (tmp_path / "plugin" / "scripts").mkdir(parents=True)
    result = check_contract(tmp_path)
    assert result["scripts"] == 0
    assert result["findings"] == []


def test_entry_point_without_case_file_fails_shared(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_entry.py", ENTRY)
    result = check_contract(tmp_path)
    assert result["scripts"] == 1
    assert _reasons(result) == ["no-case-file"]
    assert "tests/contract/shared/tmp_entry.json" in result["findings"][0]["message"]


def test_entry_point_without_case_file_fails_in_skill(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "skills" / "sync" / "scripts" / "tmp_entry.py", ENTRY)
    result = check_contract(tmp_path)
    assert _reasons(result) == ["no-case-file"]
    assert "tests/contract/sync/tmp_entry.json" in result["findings"][0]["message"]


def test_module_no_test_imports_fails(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_mod.py", "X = 1\n")
    _write(tmp_path / "tests" / "test_other.py", "import something_else\n")
    result = check_contract(tmp_path)
    assert result["scripts"] == 0
    assert _reasons(result) == ["module-not-tested"]


@pytest.mark.parametrize(
    "line", ["import tmp_mod", "from tmp_mod import X", "    from tmp_mod import X"]
)
def test_module_a_test_imports_passes(tmp_path: Path, line: str) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_mod.py", "X = 1\n")
    _write(tmp_path / "tests" / "scripts" / "test_tmp_mod.py", line + "\n")
    assert check_contract(tmp_path)["findings"] == []


def test_a_fixture_import_does_not_count(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_mod.py", "X = 1\n")
    _write(tmp_path / "tests" / "fixtures" / "x" / "a.py", "import tmp_mod\n")
    assert _reasons(check_contract(tmp_path)) == ["module-not-tested"]


def test_cases_run_with_isolated_interpreter_and_check_output(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_ok.py", ENTRY)
    _write(
        tmp_path / "plugin" / "scripts" / "tmp_bad.py",
        'import sys\n\nif __name__ == "__main__":\n    sys.stdout.write("hi")\n',
    )
    _write(
        tmp_path / "plugin" / "scripts" / "tmp_flags.py",
        'import sys\n\nif __name__ == "__main__":\n'
        '    sys.stdout.write(\'{"i":%d,"b":%d}\' % (sys.flags.isolated, sys.flags.dont_write_bytecode))\n'
        "    sys.exit(0 if sys.flags.isolated and sys.flags.dont_write_bytecode else 1)\n",
    )
    case = [{"args": [], "stdin": "", "cwd": ".", "expect": "ok"}]
    for name in ("tmp_ok", "tmp_bad", "tmp_flags"):
        _write(
            tmp_path / "tests" / "contract" / "shared" / f"{name}.json",
            json.dumps(case),
        )
    result = check_contract(tmp_path)
    assert [f["path"] for f in result["findings"]] == ["plugin/scripts/tmp_bad.py"]
    assert result["findings"][0]["rule"] == "bad-output"
    assert "not-json" in result["findings"][0]["message"]


def test_expect_error_needs_a_non_zero_exit(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_ok.py", ENTRY)
    case = [{"args": [], "stdin": "", "cwd": ".", "expect": "error"}]
    _write(tmp_path / "tests" / "contract" / "shared" / "tmp_ok.json", json.dumps(case))
    assert _reasons(check_contract(tmp_path)) == ["bad-output"]


def test_unreadable_case_file_is_a_finding(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_ok.py", ENTRY)
    _write(tmp_path / "tests" / "contract" / "shared" / "tmp_ok.json", "{not json")
    assert _reasons(check_contract(tmp_path)) == ["bad-case-file"]


# the CLI


def test_cli_prints_one_compact_json_line_and_exits_0_on_the_real_repo() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(CHECK_SCRIPT), str(REPO)],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout
    assert proc.stdout.endswith(b"\n")
    assert check_script_output(proc.stdout, 0) == {"ok": True}
    data = json.loads(proc.stdout)
    assert data["findings"] == []
    assert data["samples"] == 8


def test_cli_exits_1_on_findings(tmp_path: Path) -> None:
    _write(tmp_path / "plugin" / "scripts" / "tmp_entry.py", ENTRY)
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(CHECK_SCRIPT), str(tmp_path)],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["findings"][0]["rule"] == "no-case-file"


# the dev tools meet the contract they enforce


def _tool_runs(tmp_path: Path) -> List[Any]:
    """(tool, args) pairs that end in an error or a clean result."""
    bad = tmp_path / "plugin" / "scripts"
    bad.mkdir(parents=True)
    (bad / "tmp_entry.py").write_text(ENTRY)  # no case file: a finding
    return [
        ("tools/checks/layout.py", [str(tmp_path / "missing")]),
        ("tools/checks/script_contract.py", [str(tmp_path)]),
        ("tools/checks/skills.py", [str(tmp_path / "missing")]),
        ("tools/affected_specs.py", ["--wrong"]),
    ]


def test_dev_tool_error_and_clean_runs_pass_the_contract(tmp_path: Path) -> None:
    for tool, args in _tool_runs(tmp_path):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(REPO / tool), *args],
            capture_output=True,
            cwd=tmp_path,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        verdict = check_script_output(proc.stdout, proc.returncode)
        assert verdict == {"ok": True}, (tool, proc.stdout, proc.stderr)
        assert b"Traceback" not in proc.stderr, tool
