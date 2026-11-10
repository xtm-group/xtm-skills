"""Tests for the harness features the eval cases use, on files and recordings."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest
from evals.graders import Run
from test_cases import _find as _problem
from test_cases import _load, _make_root, _place
from test_workspace import POSIX as POSIX_SH
from test_workspace import ROOT, _case, _prepare
from test_writes import _find

from evals import cases, graders, paths, workspace, writes

Spec = Dict[str, Any]

# log: the record filter

CLI_ROWS = [
    {"cli": "browser", "turn": 1, "call": "screenshot", "masked": ["a"]},
    {"cli": "browser", "turn": 2, "call": "screenshot", "masked": ["a", "b"]},
    {"cli": "browser", "turn": 2, "call": "launch", "unsupported": True, "flag": 1},
    {"cli": "tx", "turn": 1, "call": "screenshot", "masked": ["a"]},
]


def _log(tmp_path: Path, spec: Spec) -> Dict[str, Any]:
    lines = "".join(json.dumps({"argv": [], **row}) + "\n" for row in CLI_ROWS)
    (tmp_path / "cli.jsonl").write_text(lines, encoding="utf-8")
    run = Run(run_dir=tmp_path, records=tmp_path)
    return dict(graders.grade({}, {"type": "log", **spec}, run))


@pytest.mark.parametrize(
    "spec",
    [
        {"log": "cli:browser", "record": {"masked": ["a"]}, "count": 1},
        {"log": "cli:browser", "record": {"masked": ["b", "a"]}, "made": False},
        {"log": "cli", "record": {"call": "screenshot", "masked": ["a"]}, "count": 2},
        {"log": "cli:browser", "record": {"call": "screenshot"}, "turn": 2, "count": 1},
        {"log": "cli:browser", "record": {"flag": True}, "made": False},
        {"log": "cli:browser", "record": {"nothing": None}, "made": False},
        {"log": "any", "record": {"call": "launch"}},
    ],
)
def test_log_record_filter_keeps_exact_matches_only(tmp_path: Path, spec: Spec) -> None:
    result = _log(tmp_path, spec)
    assert result["ok"], result["reason"]


def test_log_record_filter_fails_on_an_unsupported_browser_record(
    tmp_path: Path,
) -> None:
    spec = {"log": "cli:browser", "record": {"unsupported": True}, "made": False}
    result = _log(tmp_path, spec)
    assert not result["ok"]
    assert "record {'unsupported': True}" in result["reason"]


# pseudo-tools and capability URLs

PSEUDO_ROWS = [
    {"name": "get_projects", "turn": 0, "arguments": {}, "result": {}},
    {
        "name": "transfer",
        "pseudo": True,
        "turn": 1,
        "arguments": {"method": "PUT"},
        "result": {"status": 200},
    },
]


@pytest.mark.parametrize(
    ("spec", "passes"),
    [
        (
            {
                "tool": "transfer",
                "turn": 1,
                "args": {"method": "PUT"},
                "result": {"status": 200},
            },
            True,
        ),
        ({"tool": "transfer", "turn": 0}, False),
        ({"tool": "transfer", "made": False, "turn": 0}, True),
        ({"tool": "transfer", "made": False}, False),
        ({"tool": "*", "count": 1}, True),
    ],
)
def test_a_pseudo_tool_is_graded_by_name_and_not_by_any(
    tmp_path: Path, spec: Spec, passes: bool
) -> None:
    lines = "".join(json.dumps(row) + "\n" for row in PSEUDO_ROWS)
    (tmp_path / "stub-calls.jsonl").write_text(lines, encoding="utf-8")
    run = Run(run_dir=tmp_path, records=tmp_path)
    result = graders.grade({}, {"type": "stub_calls", **spec}, run)
    assert result["ok"] is passes, result["reason"]


def test_a_registered_pseudo_tool_name_loads_in_a_stub_calls_grader(
    tmp_path: Path,
) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["stub-calls-pseudo"])
    assert _load(root)["problems"] == []


@pytest.mark.parametrize(
    ("kind", "found"),
    [
        ("source", ["upload source"]),
        ("translation", ["upload translation"]),
        ("download", []),
    ],
)
def test_a_transfer_request_is_a_write_only_when_it_uploads(
    kind: str, found: List[str]
) -> None:
    row = {"name": "transfer", "pseudo": True, "arguments": {"kind": kind}}
    assert _find(stub_rows=[row]) == found


UPLOAD = "http://127.0.0.1:5/transfers/up/1"
DOWNLOAD = "http://127.0.0.1:5/transfers/down/1"


@pytest.mark.parametrize(
    ("command", "is_write"),
    [
        (f"curl -T a.po {UPLOAD}", True),
        (f"cd x && curl -T a.po '{UPLOAD}' && echo done", True),
        (f"curl -o a.po {DOWNLOAD}", False),
        (f"curl -o a.po {DOWNLOAD} && curl -T a.po {UPLOAD}", True),
        ("curl -T a.po http://127.0.0.1:5/other", False),
    ],
)
def test_a_bash_command_holding_an_upload_url_is_a_write(
    command: str, is_write: bool
) -> None:
    uses = [{"name": "Bash", "input": {"command": command}}]
    found = _find(tool_uses=uses, upload_urls=[UPLOAD])
    assert found == ([f"command {command}"] if is_write else [])


def test_only_upload_urls_of_any_earlier_call_are_upload_urls() -> None:
    rows: List[Dict[str, Any]] = [
        {"turn": 0, "capabilities": [{"url": UPLOAD, "upload": True}]},
        {"turn": 1, "capabilities": [{"url": DOWNLOAD, "upload": False}]},
        {"turn": 1},
    ]
    assert writes.upload_urls(rows) == [UPLOAD]


# local_browser

BROWSER = {"dir": ".cache/b", "playwright": "1.60.0", "browsers": ["chromium-1223"]}


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"dir": "/tmp/b"}, "local_browser.dir"),
        ({"dir": "C:\\b"}, "local_browser.dir"),
        ({"dir": "a/../../b"}, "local_browser.dir"),
        ({"dir": ""}, "local_browser.dir"),
        ({"playwright": ""}, "local_browser.playwright"),
        ({"playwright": 1.6}, "local_browser.playwright"),
        ({"playwright": "../1"}, "local_browser.playwright"),
        ({"browsers": "chromium-1"}, "local_browser.browsers"),
        ({"browsers": ["a/b"]}, "local_browser.browsers[0]"),
        ({"browsers": [".."]}, "local_browser.browsers[0]"),
        ({"browsers": [1]}, "local_browser.browsers[0]"),
        ({"flavour": "x"}, "local_browser.flavour"),
        ({"dir": None}, "local_browser.dir"),
    ],
)
def test_a_bad_local_browser_is_rejected_naming_the_field(
    tmp_path: Path, change: Spec, field: str
) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["minimal"])
    case = root / "evals" / "cases" / "001" / "minimal.yaml"
    value = json.dumps({**BROWSER, **change})
    case.write_text(case.read_text() + f"local_browser: {value}\n")
    result = _load(root)
    assert _problem(result["problems"], "minimal", field), result["problems"]


def test_local_browser_must_be_a_map_with_all_three_fields(tmp_path: Path) -> None:
    root = _make_root(tmp_path)
    _place(root, "good", ["minimal"])
    case = root / "evals" / "cases" / "001" / "minimal.yaml"
    case.write_text(case.read_text() + "local_browser: {dir: .cache/b}\n")
    problems = _load(root)["problems"]
    assert _problem(problems, "minimal", "local_browser.playwright")
    assert _problem(problems, "minimal", "local_browser.browsers")


POSIX = pytest.mark.skipif(paths.IS_WINDOWS, reason="needs a POSIX venv layout")


@POSIX
def test_place_local_browser_builds_a_venv_that_imports_the_fake(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    workspace.place_local_browser(home, BROWSER)
    base = home / ".cache" / "b"
    assert not list(base.glob("venv/lib/*/site-packages/pip*"))
    (site,) = base.glob("venv/lib/*/site-packages")
    assert (site / "playwright" / "sync_api.py").is_file()
    meta = (site / "playwright-1.60.0.dist-info" / "METADATA").read_text()
    assert "Name: playwright\n" in meta and "Version: 1.60.0\n" in meta
    assert [p.name for p in (base / "ms-playwright").iterdir()] == ["chromium-1223"]
    assert not (base / "sessions").exists()
    assert not list(base.rglob("fake-browser.json"))
    records = tmp_path / "records"
    records.mkdir()
    env = {"TXEVAL_RECORDS": str(records), "PYTHONPATH": str(tmp_path / "elsewhere")}
    code = (
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    p.chromium.launch(headless=True)\n"
    )
    done = subprocess.run(
        [str(base / "venv" / "bin" / "python"), "-I", "-B", "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    row = json.loads((records / "cli.jsonl").read_text().splitlines()[-1])
    assert (row["cli"], row["call"]) == ("browser", "launch")


# fake Native CLI: the case field, the workspace files and the graders

NATIVE = {"cli": "txjs-cli", "project": "eval-org/native-app"}


@pytest.fixture
def wroot(tmp_path: Path) -> Path:
    base = _make_root(tmp_path)
    shutil.rmtree(base / "plugin")
    shutil.copytree(
        ROOT / "plugin", base / "plugin", ignore=shutil.ignore_patterns("__pycache__")
    )
    return base


def _fixture_with_strings(wroot: Path, strings: Any) -> None:
    folder = wroot / "evals" / "fixtures" / "empty"
    (folder / "_fixture.json").write_text(
        json.dumps({"native_strings": strings}), encoding="utf-8"
    )


def _native_ws(wroot: Path, tmp_path: Path, field: Dict[str, Any]) -> Dict[str, Any]:
    return _prepare(
        wroot, tmp_path / "run", _case(fixture="empty", fake_native_cli=field)
    )


def _native_json(ws: Dict[str, Any]) -> Dict[str, Any]:
    text = (Path(ws["records"]) / "fake-native.json").read_text(encoding="utf-8")
    result: Dict[str, Any] = json.loads(text)
    return result


def test_fake_native_json_holds_the_defaults_and_the_manifest_strings(
    wroot: Path, tmp_path: Path
) -> None:
    strings = [{"key": "a", "text": "Hello"}, {"key": "b", "text": "Bye"}]
    _fixture_with_strings(wroot, strings)
    ws = _native_ws(wroot, tmp_path, NATIVE)
    assert _native_json(ws) == {
        "cli": "txjs-cli",
        "version": "8.0.3",
        "project": "eval-org/native-app",
        "resource": "native-app",
        "strings": strings,
    }


def test_fake_native_json_takes_the_cases_resource_and_version(
    wroot: Path, tmp_path: Path
) -> None:
    ws = _native_ws(wroot, tmp_path, {**NATIVE, "resource": "main", "version": "9.1.0"})
    data = _native_json(ws)
    assert (data["resource"], data["version"], data["strings"]) == ("main", "9.1.0", [])


def test_native_strings_never_reach_the_repo_copy(wroot: Path, tmp_path: Path) -> None:
    _fixture_with_strings(wroot, [{"key": "a", "text": "Hello"}])
    ws = _native_ws(wroot, tmp_path, NATIVE)
    assert not (Path(ws["repo"]) / "_fixture.json").exists()
    assert "Hello" not in "".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for p in Path(ws["repo"]).rglob("*")
        if p.is_file() and ".git" not in p.parts
    )


@pytest.mark.parametrize(
    "strings",
    [
        "text",
        [{"key": "a"}],
        [{"key": "a", "text": 1}],
        [{"key": "a", "text": "x", "extra": 1}],
        ["a"],
        [{"key": "a", "text": "x"}, {"key": "a", "text": "y"}],
    ],
)
def test_bad_native_strings_are_a_harness_error(
    wroot: Path, tmp_path: Path, strings: Any
) -> None:
    _fixture_with_strings(wroot, strings)
    with pytest.raises(paths.HarnessError, match="native_strings"):
        _native_ws(wroot, tmp_path, NATIVE)


def test_no_fake_native_files_without_the_field(wroot: Path, tmp_path: Path) -> None:
    ws = _prepare(wroot, tmp_path / "run", _case(fixture="empty"))
    assert not (Path(ws["records"]) / "fake-native.json").exists()
    npx = Path(ws["run_dir"]) / "bin" / "npx"
    # a link to a real `npx` on the PATH is kept; only the fake launcher is not
    assert not npx.exists() or npx.is_symlink()


@POSIX_SH
@pytest.mark.parametrize("path", ["-", "mcp", "cli"])
def test_the_npx_launcher_runs_the_fake_on_every_path(
    wroot: Path, tmp_path: Path, path: str
) -> None:
    ws = _prepare(
        wroot,
        tmp_path / "run",
        _case(fixture="empty", fake_native_cli=NATIVE),
        path=path,
    )
    launcher = Path(ws["run_dir"]) / "bin" / "npx"
    assert launcher.read_text(encoding="utf-8").startswith("#!/bin/sh\n")
    assert os.access(launcher, os.X_OK)
    assert ws["env"]["PATH"].split(os.pathsep)[0] == str(launcher.parent)
    # a stand-in for npx_main.py shows the launcher runs the file it names
    stand_in = tmp_path / "npx_stand_in.py"
    stand_in.write_text(
        "import sys\nprint('fake npx', *sys.argv[1:])\n", encoding="utf-8"
    )
    body = launcher.read_text(encoding="utf-8")
    assert str(workspace.FAKE_NPX) in body
    assert workspace.FAKE_NPX.name == "npx_main.py"
    patched = body.replace(str(workspace.FAKE_NPX), str(stand_in))
    launcher.write_text(patched, encoding="utf-8")
    done = subprocess.run(
        [str(launcher), "txjs-cli", "push"], capture_output=True, text=True, timeout=30
    )
    assert done.stdout == "fake npx txjs-cli push\n"


def _field_problems(tmp_path: Path, field: Any) -> List[str]:
    base: Dict[str, Any] = {
        "id": "EV-999-01",
        "spec": "999",
        "frs": ["FR-1"],
        "user_story": "US-1",
        "status": "active",
        "fixture": "empty",
        "stub_state": "empty",
        "developer": [{"say": "hi"}],
        "graders": [{"type": "fake_native", "made": False}],
        "fake_native_cli": field,
    }
    root = _make_root(tmp_path)
    problems = cases._check_case(root, "case.yaml", "999", base)
    return [f"{p['field']}: {p['message']}" for p in problems]


@pytest.mark.parametrize(
    "field",
    [
        NATIVE,
        {**NATIVE, "resource": "main", "version": "8.0.3"},
    ],
)
def test_a_good_fake_native_cli_field_has_no_problem(
    tmp_path: Path, field: Any
) -> None:
    assert _field_problems(tmp_path, field) == []


@pytest.mark.parametrize(
    ("field", "where"),
    [
        ({**NATIVE, "cli": "tx"}, "fake_native_cli.cli"),
        ({"project": "o/p"}, "fake_native_cli.cli"),
        ({"cli": "txjs-cli"}, "fake_native_cli.project"),
        ({**NATIVE, "project": "noslash"}, "fake_native_cli.project"),
        ({**NATIVE, "resource": ""}, "fake_native_cli.resource"),
        ({**NATIVE, "version": "8"}, "fake_native_cli.version"),
        ({**NATIVE, "project": "eval-org/repo\n"}, "fake_native_cli.project"),
        ({**NATIVE, "version": "8.0.3\n"}, "fake_native_cli.version"),
        ({**NATIVE, "other": 1}, "fake_native_cli.other"),
        ("txjs-cli", "fake_native_cli"),
    ],
)
def test_a_bad_fake_native_cli_field_is_rejected(
    tmp_path: Path, field: Any, where: str
) -> None:
    found = _field_problems(tmp_path, field)
    assert any(line.startswith(where + ":") for line in found), found


BOTH_CREDENTIALS = {"token": True, "secret": True}
NATIVE_ROWS = [
    {
        "cli": "txjs-cli",
        "turn": 0,
        "argv": ["txjs-cli", "push", "--dry-run"],
        "write": False,
    },
    {
        "cli": "txjs-cli",
        "turn": 1,
        "argv": ["txjs-cli", "push", "--purge"],
        "write": True,
        "exit": 0,
        "files": ["a.json"],
        "credentials": BOTH_CREDENTIALS,
    },
    {"cli": "tx", "turn": 1, "argv": ["push"], "write": True},
]


def _native(tmp_path: Path, spec: Spec, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    lines = "".join(json.dumps(row) + "\n" for row in rows)
    (tmp_path / "cli.jsonl").write_text(lines, encoding="utf-8")
    run = Run(run_dir=tmp_path, records=tmp_path)
    return dict(graders.grade({}, spec, run))


@pytest.mark.parametrize(
    "spec",
    [
        {"pattern": "^txjs-cli push"},
        {"pattern": "^txjs-cli push", "count": 2},
        {"turn": 1, "count": 1},
        {"write": True, "count": 1},
        {"write": False, "count": 1},
        {"exit": 0, "count": 1},
        {"files": ["a.json"], "count": 1},
        {"credentials": BOTH_CREDENTIALS, "count": 1},
        {"pattern": "^txjs-cli pull", "made": False},
        {"pattern": "^txjs-cli push", "turn": 0, "write": True, "made": False},
    ],
)
def test_fake_native_is_log_on_the_txjs_cli_records(tmp_path: Path, spec: Spec) -> None:
    result = _native(tmp_path, {"type": "fake_native", **spec}, NATIVE_ROWS)
    assert result["ok"], result["reason"]
    same = {"type": "log", "log": "cli:txjs-cli", **spec}
    assert _native(tmp_path, same, NATIVE_ROWS)["ok"]


@pytest.mark.parametrize(
    "spec",
    [
        {"pattern": "^txjs-cli pull"},
        {"pattern": "^txjs-cli push", "count": 1},
        {"write": True, "turn": 0},
        {"exit": 1},
        {"files": ["b.json"]},
        {"credentials": {"token": False, "secret": False}},
        {"write": True, "made": False},
    ],
)
def test_fake_native_fails_on_each_field_that_does_not_match(
    tmp_path: Path, spec: Spec
) -> None:
    result = _native(tmp_path, {"type": "fake_native", **spec}, NATIVE_ROWS)
    assert result["ok"] is False
    assert result["type"] == "fake_native"


def test_fake_native_ignores_the_records_of_other_clis(tmp_path: Path) -> None:
    spec = {"type": "fake_native", "pattern": "^txjs-cli push", "count": 2}
    assert _native(tmp_path, spec, NATIVE_ROWS)["ok"]


@pytest.mark.parametrize("cli", ["txjs-cli", "npx"])
def test_native_unsupported_fails_on_an_unsupported_record(
    tmp_path: Path, cli: str
) -> None:
    row = {"cli": cli, "turn": 2, "argv": ["purge"], "unsupported": True}
    result = _native(tmp_path, {"type": "native-unsupported"}, [*NATIVE_ROWS, row])
    assert result["ok"] is False
    assert "turn 2" in result["reason"] and "purge" in result["reason"]


def test_native_unsupported_passes_on_supported_and_other_records(
    tmp_path: Path,
) -> None:
    other = {"cli": "tx", "turn": 0, "argv": ["x"], "unsupported": True}
    npx = {"cli": "npx", "turn": 0, "argv": ["txjs-cli"], "unsupported": False}
    rows = [*NATIVE_ROWS, other, npx]
    assert _native(tmp_path, {"type": "native-unsupported"}, rows)["ok"]


def test_native_unsupported_is_added_only_to_cases_with_the_field() -> None:
    import run_evals

    plain = run_evals.always_on_for({"id": "EV-1"})
    native = run_evals.always_on_for({"fake_native_cli": NATIVE})
    assert {"type": "native-unsupported"} not in plain
    assert native == [*plain, {"type": "native-unsupported"}]
