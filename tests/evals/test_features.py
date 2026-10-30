"""Tests for the harness features that later specs use, on files and recordings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union

import pytest
from evals.graders import Run
from test_cases import _load, _make_root, _place
from test_writes import _find

from evals import graders, writes

Spec = Dict[str, Any]

# file_content

DOC = {
    "title": "Hi",
    "signup.title": "Sign up",
    "items": [{"id": 1, "on": True}],
    "order": {"b": 1, "a": 2},
    "dups": [{"k": 1}, {"k": 1}],
    "poem": "a\nb",
}


def _file_content(
    tmp_path: Path, spec: Spec, content: Union[str, bytes, None] = None
) -> Dict[str, Any]:
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    data = json.dumps(DOC) if content is None else content
    if isinstance(data, str):
        data = data.encode("utf-8")
    (repo / "data.json").write_bytes(data)
    run = Run(run_dir=tmp_path, records=tmp_path, repo=repo)
    return dict(
        graders.grade({}, {"type": "file_content", "path": "data.json", **spec}, run)
    )


def _json(**check: Any) -> Spec:
    return {"json": [check]}


JSON_CHECKS: List[Tuple[Spec, str]] = [
    (_json(query="title", equals="Hi"), ""),
    (_json(query="title", equals="Bye"), "title is 'Hi'"),
    (_json(query="items[0].on", equals=True), ""),
    (_json(query="items[0].on", equals=1), "items[0].on is True"),
    (_json(query="items[0].id", equals=True), "items[0].id is 1"),
    (_json(query="items", equals=[{"id": True, "on": True}]), "items is"),
    (_json(query="", equals=DOC), ""),
    (_json(query='["signup.title"]', equals="Sign up"), ""),
    (_json(query="nope", absent=True), ""),
    (_json(query="matches", absent=True), ""),
    (_json(query="nope.deeper", absent=True), ""),
    (_json(query="items[3]", absent=True), ""),
    (_json(query="title", absent=True), "title exists"),
    (_json(query="dups[k=1]", absent=True), "dups[k=1]"),
    (_json(query="title", matches="i$"), ""),
    (_json(query="title", matches="hi"), "title does not match hi"),
    (_json(query="title", matches="(?i)hi"), ""),
    (_json(query="poem", matches="a.b"), "poem does not match"),
    (_json(query="poem", matches="(?s)a.b"), ""),
    (_json(query="title", not_matches="hi"), ""),
    (_json(query="title", not_matches="Hi"), "title matches Hi"),
    (_json(query="items[0].id", matches="1"), "items[0].id is not a string"),
    (_json(query="items[0].id", not_matches="1"), "items[0].id is not a string"),
    (_json(query="order", keys=["b", "a"]), ""),
    (_json(query="order", keys=["a", "b"]), "order has keys ['b', 'a']"),
    (_json(query="title", keys=[]), "title is not an object"),
    (_json(query="", keys=list(DOC)), ""),
    (_json(query="items[7].id", equals=1), "items[7].id"),
]


@pytest.mark.parametrize(
    ("spec", "words"), JSON_CHECKS, ids=[str(i) for i in range(len(JSON_CHECKS))]
)
def test_file_content_json_check(tmp_path: Path, spec: Spec, words: str) -> None:
    result = _file_content(tmp_path, spec)
    assert result["ok"] is (words == ""), result["reason"]
    assert words in result["reason"]
    assert result["ok"] or "data.json" in result["reason"]


def test_file_content_contains_and_not_contains_read_the_raw_text(
    tmp_path: Path,
) -> None:
    text = b"# T\r\n- a\r\n"
    assert _file_content(tmp_path, {"contains": "T\r\n- a"}, text)["ok"]
    assert _file_content(tmp_path, {"not_contains": "- b"}, text)["ok"]
    missing = _file_content(tmp_path, {"contains": "- b"}, text)
    assert not missing["ok"] and "- b" in missing["reason"]
    found = _file_content(tmp_path, {"not_contains": "- a"}, text)
    assert not found["ok"] and "- a" in found["reason"]


def test_file_content_json_ignores_a_byte_order_mark(tmp_path: Path) -> None:
    content = b"\xef\xbb\xbf" + json.dumps(DOC).encode("utf-8")
    assert _file_content(tmp_path, _json(query="title", equals="Hi"), content)["ok"]


def test_file_content_missing_file_fails_naming_the_path(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    run = Run(run_dir=tmp_path, records=tmp_path, repo=tmp_path / "repo")
    spec = {"type": "file_content", "path": "gone.json", "contains": "x"}
    result = graders.grade({}, spec, run)
    assert not result["ok"] and "gone.json" in result["reason"]


@pytest.mark.parametrize("content", ["{", b"\xff\xfe{}"])
def test_file_content_unreadable_json_fails_naming_the_path(
    tmp_path: Path, content: Union[str, bytes]
) -> None:
    result = _file_content(tmp_path, _json(query="", equals={}), content)
    assert not result["ok"] and "data.json" in result["reason"]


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


def test_a_pseudo_tool_call_is_not_a_write() -> None:
    assert _find(stub_rows=[{"name": "transfer", "pseudo": True}]) == []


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
