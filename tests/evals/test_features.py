"""Tests for the harness features the eval cases use, on files and recordings."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest
from evals.graders import Run
from test_cases import _find as _problem
from test_cases import _load, _make_root, _place
from test_writes import _find

from evals import graders, paths, workspace, writes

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
