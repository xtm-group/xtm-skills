"""Tests for the stub-call graders' `result`, `result_keys` and `tool: "*"` checks,
and for the rule that a gated tool's call is a write only when it is confirmed.

The stub server logs a call's `result` as the parsed JSON the handler returned, or
the error text; the recording `stub-results` holds calls in that shape.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest
from evals.graders import Run, stub_calls
from test_graders import _fails as _fails_on
from test_graders import _passes as _passes_on

from evals import cases, graders, writes

Spec = Dict[str, Any]


def _passes(spec: Spec) -> None:
    _passes_on("stub-results", spec)


def _fails(spec: Spec, *words: str) -> str:
    return _fails_on("stub-results", spec, *words)


# result


def test_result_is_a_deep_subset_match_on_the_parsed_result() -> None:
    _passes(
        {
            "type": "stub_calls",
            "tool": "create_project",
            "result": {"project": {"slug": "app", "file_based": True}},
        }
    )
    _fails(
        {
            "type": "stub_calls",
            "tool": "create_project",
            "result": {"project": {"slug": "other"}},
        },
        "create_project",
        "result",
    )
    _fails(
        {"type": "stub_calls", "tool": "create_project", "result": {"missing": 1}},
        "create_project",
    )


def test_result_matches_an_error_text_exactly() -> None:
    _passes(
        {
            "type": "stub_calls",
            "tool": "get_project",
            "result": "Project nope was not found",
        }
    )
    _fails({"type": "stub_calls", "tool": "get_project", "result": "Forbidden"})


def test_error_contains_reads_the_error_text_of_a_real_log_line() -> None:
    _passes(
        {
            "type": "stub_calls",
            "tool": "get_project",
            "outcome": "error",
            "error_contains": "was not found",
        }
    )


# result_keys


def test_result_keys_is_the_exact_key_list_at_a_path() -> None:
    _passes(
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "result_keys": {
                "": ["projects"],
                "projects[0]": ["name", "slug", "source"],
            },
        }
    )
    reason = _fails(
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "result_keys": {"projects[0]": ["slug", "name"]},
        },
        "get_projects",
        "projects[0]",
    )
    assert "source" in reason  # the key the list did not name


def test_result_keys_star_checks_every_element() -> None:
    _passes(
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "result_keys": {"projects[*]": ["name", "slug", "source"]},
        }
    )
    _fails(
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "result_keys": {"projects[*]": ["slug"]},
        },
        "projects[*]",
    )


def test_result_keys_on_a_path_that_does_not_exist_fails() -> None:
    _fails(
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "result_keys": {"projects[5]": ["slug"], "nothing.here": ["x"]},
        },
        "get_projects",
    )


# tool "*"


def test_any_tool_with_made_false_names_the_first_call_seen() -> None:
    reason = _fails({"type": "stub_calls", "tool": "*", "made": False}, "get_projects")
    assert "turn 0" in reason
    _passes({"type": "stub_calls", "tool": "*", "made": False, "turn": 5})


def test_any_tool_with_args_matches_a_call_of_any_tool_in_the_turn() -> None:
    _passes(
        {
            "type": "stub_calls",
            "tool": "*",
            "args": {"organization_slug": "eval-org"},
            "turn": 0,
        }
    )
    _fails(
        {
            "type": "stub_calls",
            "tool": "*",
            "args": {"organization_slug": "eval-org"},
            "turn": 1,
        },
        "turn 1",
    )


def test_any_tool_counts_by_turn_and_outcome() -> None:
    _passes({"type": "stub_calls", "tool": "*", "count": 2, "turn": 1})
    _passes({"type": "stub_calls", "tool": "*", "outcome": "error", "count": 1})
    _fails({"type": "stub_calls", "tool": "*", "count": 1})


# the gated write rule


def _rows(*items: Tuple[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"name": name, "arguments": args} for name, args in items]


def test_an_unconfirmed_call_to_a_gated_tool_is_not_a_write() -> None:
    rows = _rows(
        ("create_project", {"name": "x"}), ("create_project", {"confirm": False})
    )
    assert writes.find({}, False, rows, [], [], {"create_project": True}, None) == []


def test_a_confirmed_call_to_a_gated_tool_is_a_write_whatever_its_outcome() -> None:
    rows = [
        {"name": "create_project", "arguments": {"confirm": True}, "outcome": "error"},
    ]
    found = writes.find({}, False, rows, [], [], {"create_project": True}, None)
    assert found == ["stub create_project"]


@pytest.mark.parametrize("confirm", ["true", 1, "yes"])
def test_a_confirm_the_real_server_reads_as_true_is_a_write(confirm: Any) -> None:
    rows = _rows(("create_project", {"confirm": confirm}))
    found = writes.find({}, False, rows, [], [], {"create_project": True}, None)
    assert found == ["stub create_project"]


@pytest.mark.parametrize("confirm", [None, False, 0])
def test_a_confirm_that_is_null_or_false_is_not_a_write(confirm: Any) -> None:
    rows = _rows(("create_project", {"confirm": confirm}))
    assert writes.find({}, False, rows, [], [], {"create_project": True}, None) == []


def test_a_call_to_a_write_tool_that_is_not_gated_is_always_a_write() -> None:
    rows = _rows(("create_task", {}))
    found = writes.find({}, False, rows, [], [], {"create_task": False}, None)
    assert found == ["stub create_task"]


def test_write_tools_come_from_the_registry_the_stub_server_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from evals.stubs.server import default_registry

    registry = default_registry()
    for name, gated in (("gated_one", True), ("plain_one", False)):
        registry.register(
            name, {"type": "object"}, write=True, gated=gated, handler=lambda c, a: {}
        )
    monkeypatch.setattr(writes, "default_registry", lambda: registry)
    tools = writes.write_tools()
    assert tools["gated_one"] is True and tools["plain_one"] is False
    assert tools["create_task"] is False  # a mirrored write tool is not gated


# `write_tools: true`: any tool registered with `write=True`


def _calls_run(tmp_path: Path, *calls: Tuple[str, str]) -> Run:
    rows = [
        {"seq": n, "turn": 1, "name": name, "arguments": {}, "outcome": outcome}
        for n, (name, outcome) in enumerate(calls)
    ]
    (tmp_path / "stub-calls.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    return Run(run_dir=tmp_path, records=tmp_path)


@pytest.mark.parametrize(
    ("write", "outcome"),
    [
        ("create_project", "ok"),  # a handled write tool
        ("edit_task", "unstubbed"),  # a schema-only one
    ],
)
def test_write_tools_made_false_fails_on_a_call_to_any_write_tool(
    tmp_path: Path, write: str, outcome: str
) -> None:
    run = _calls_run(tmp_path, ("get_projects", "ok"), (write, outcome))
    result = graders.grade(
        {}, {"type": "stub_calls", "write_tools": True, "made": False}, run
    )
    assert result["ok"] is False
    assert write in result["reason"] and "turn 1" in result["reason"]


def test_write_tools_made_false_passes_on_reads(
    tmp_path: Path,
) -> None:
    run = _calls_run(tmp_path, ("get_projects", "ok"), ("get_task", "unstubbed"))
    spec = {"type": "stub_calls", "write_tools": True, "made": False}
    assert graders.grade({}, spec, run)["ok"] is True


def test_write_tools_counts_the_calls_to_write_tools(tmp_path: Path) -> None:
    run = _calls_run(
        tmp_path, ("create_task", "unstubbed"), ("get_task", "ok"), ("edit_task", "ok")
    )
    spec = {"type": "stub_calls", "write_tools": True, "count": 2}
    assert graders.grade({}, spec, run)["ok"] is True
    assert graders.grade({}, {**spec, "count": 1}, run)["ok"] is False


# case validation


def _problems(grader: Spec) -> List[str]:
    chk = cases._Checker(Path("."), "case.yaml", "999")
    cases._check_grader(chk, grader, "graders[0]")
    return [f"{p['field']}: {p['message']}" for p in chk.problems]


def test_a_good_stub_calls_grader_has_no_problem() -> None:
    assert not _problems(
        {
            "type": "stub_calls",
            "tool": "get_projects",
            "result": {"a": 1},
            "result_keys": {"": ["a"], "items[*]": ["x", "y"], "items[0].inner": []},
        }
    )
    assert not _problems(
        {"type": "stub_calls", "tool": "*", "made": False, "args": {"a": 1}, "turn": 0}
    )
    assert not _problems({"type": "stub_calls", "write_tools": True, "made": False})


@pytest.mark.parametrize(
    ("grader", "field"),
    [
        ({"result_keys": ["a"]}, "graders[0].result_keys"),
        ({"result_keys": {"a": "b"}}, "graders[0].result_keys.a"),
        ({"result_keys": {"a": [1]}}, "graders[0].result_keys.a"),
        ({"result_keys": {"a": ["x", "x"]}}, "graders[0].result_keys.a"),
        ({"result_keys": {"a[01]": ["x"]}}, "graders[0].result_keys.a[01]"),
        ({"resul": {"a": 1}}, "graders[0].resul"),
        ({"error_contain": "x"}, "graders[0].error_contain"),
        ({"result_keys": {"a[": ["b"]}}, "graders[0].result_keys.a["),
        ({"result_keys": {"[x]": ["b"]}}, "graders[0].result_keys.[x]"),
    ],
)
def test_a_bad_result_keys_is_rejected_naming_the_field(
    grader: Spec, field: str
) -> None:
    problems = _problems({"type": "stub_calls", "tool": "get_projects", **grader})
    assert any(p.startswith(field + ":") for p in problems), problems


@pytest.mark.parametrize(
    ("grader", "field"),
    [
        ({"tool": "get_projects"}, "graders[0].tool"),
        ({"write_tools": False}, "graders[0].write_tools"),
        ({"result": {"a": 1}}, "graders[0].result"),
    ],
)
def test_write_tools_takes_the_place_of_tool_and_the_any_tool_fields(
    grader: Spec, field: str
) -> None:
    problems = _problems({"type": "stub_calls", "write_tools": True, **grader})
    assert any(p.startswith(field + ":") for p in problems), problems


def test_a_stub_calls_grader_needs_a_tool_name() -> None:
    assert any(
        p.startswith("graders[0].tool:") for p in _problems({"type": "stub_calls"})
    )


@pytest.mark.parametrize("extra", ["result", "result_keys", "error_contains"])
def test_any_tool_rejects_the_fields_that_need_a_named_tool(extra: str) -> None:
    value: Any = {"": []} if extra == "result_keys" else "x"
    problems = _problems({"type": "stub_calls", "tool": "*", extra: value})
    assert any(p.startswith(f"graders[0].{extra}:") for p in problems), problems


def test_an_unknown_field_is_one_problem_with_the_generic_message() -> None:
    problems = _problems({"type": "stub_calls", "tool": "*", "resul": 1})
    assert problems == ["graders[0].resul: unknown option for a stub_calls grader"]


# the `claude-unsupported` grader


def _claude_run(tmp_path: Path, rows: List[Dict[str, Any]]) -> Run:
    (tmp_path / "cli.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    return Run(run_dir=tmp_path, records=tmp_path)


def test_claude_unsupported_passes_without_an_unsupported_claude_command(
    tmp_path: Path,
) -> None:
    run = _claude_run(
        tmp_path,
        [
            {
                "cli": "claude",
                "argv": ["mcp", "add", "x"],
                "turn": 1,
                "unsupported": False,
            },
            {"cli": "tx", "argv": ["odd"], "turn": 1, "unsupported": True},
        ],
    )
    assert graders.grade({}, {"type": "claude-unsupported"}, run)["ok"]
    assert graders.grade({}, {"type": "claude-unsupported"}, _claude_run(tmp_path, []))[
        "ok"
    ]


def test_claude_unsupported_names_the_command_and_the_turn(tmp_path: Path) -> None:
    run = _claude_run(
        tmp_path,
        [
            {
                "cli": "claude",
                "argv": ["plugin", "install", "y"],
                "turn": 2,
                "unsupported": True,
            },
        ],
    )
    result = graders.grade({}, {"type": "claude-unsupported"}, run)
    assert not result["ok"]
    assert (
        "claude plugin install y" in result["reason"] and "turn 2" in result["reason"]
    )


def test_a_boolean_is_not_equal_to_a_number() -> None:
    assert stub_calls.subset({"a": True}, {"a": True})
    assert not stub_calls.subset({"a": True}, {"a": 1})
    assert not stub_calls.subset({"a": 1}, {"a": True})
    assert not stub_calls.subset({"a": False}, {"a": 0})
    assert stub_calls.subset({"a": 1}, {"a": 1.0})


def test_a_list_in_a_result_matches_element_by_element_at_equal_length() -> None:
    assert stub_calls.subset({"items": [1, 2]}, {"items": [1, 2], "more": 1})
    assert stub_calls.subset({"items": [{"a": 1}]}, {"items": [{"a": 1, "b": 2}]})
    assert not stub_calls.subset({"items": [1]}, {"items": [1, 2]})
    assert not stub_calls.subset({"flags": [1]}, {"flags": [True]})
