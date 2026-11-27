"""Tests for the session driver, against the `claude` stand-in (no model call)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

import pytest
from evals.graders.base import Run

from evals import paths, session, workspace

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "evals"
FAKE = FIXTURES / "fake_claude.py"
CLAUDE = [sys.executable, str(FAKE)]
POSIX = pytest.mark.skipif(
    paths.IS_WINDOWS, reason="the process-group kill needs POSIX"
)

SETTINGS: Dict[str, Any] = {
    "model": "claude-opus-5-5",
    "claude_code": "2.1.304",
    "timeout_s": 60,
    "session_budget_usd": 1.0,
    "max_cost_usd": 10.0,
}


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    base = tmp_path / "root"
    shutil.copytree(
        ROOT / "plugin", base / "plugin", ignore=shutil.ignore_patterns("__pycache__")
    )
    _write(base / "evals" / "fixtures" / "app" / "README.md", "# App\n")
    _write(base / "evals" / "fixtures" / "app" / ".gitignore", ".env\n")
    states = base / "evals" / "stub-states"
    states.mkdir(parents=True)
    shutil.copy(ROOT / "evals" / "stub-states" / "empty.json", states / "empty.json")
    return base


def _case(
    developer: Optional[List[Dict[str, Any]]] = None, **fields: Any
) -> Dict[str, Any]:
    case: Dict[str, Any] = {
        "name": "sync/pulls",
        "plugins": ["plugin"],
        "fixture": "app",
        "stub_state": "empty",
        "paths": ["-"],
        "secrets": [],
        "single_turn": False,
        "graders": [],
        "developer": developer or [{"say": "hello"}],
    }
    case.update(fields)
    return case


def _environ() -> Dict[str, str]:
    environ = {"PATH": os.environ.get("PATH", ""), "ANTHROPIC_API_KEY": "fake-key"}
    if "SYSTEMROOT" in os.environ:
        environ["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return environ


def _arm(ws: Dict[str, Any], base: Path, calls: List[Dict[str, Any]]) -> Path:
    """Point a workspace's environment at a script for the stand-in; return its log."""
    script = base / "script.json"
    log = base / "claude-calls.jsonl"
    script.write_text(json.dumps({"calls": calls}), encoding="utf-8")
    ws["env"]["FAKE_CLAUDE_SCRIPT"] = str(script)
    ws["env"]["FAKE_CLAUDE_LOG"] = str(log)
    for name in ("SYSTEMROOT",):
        if name in os.environ:
            ws["env"][name] = os.environ[name]
    return log


def _log(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def _prepare(root: Path, tmp_path: Path, case: Any, name: str = "run") -> Any:
    return workspace.prepare(case, "-", tmp_path / name, root=root, environ=_environ())


def _run(
    root: Path,
    tmp_path: Path,
    case: Any,
    calls: List[Dict[str, Any]],
    budget_left: float = 10.0,
    settings: Optional[Dict[str, Any]] = None,
) -> Any:
    ws = _prepare(root, tmp_path, case)
    log = _arm(ws, tmp_path / "run", calls)
    record = session.run(case, ws, settings or SETTINGS, budget_left, claude=CLAUDE)
    return record, _log(log), ws


def _flag(argv: List[str], name: str) -> Optional[str]:
    return argv[argv.index(name) + 1] if name in argv else None


TWO: List[Dict[str, Any]] = [
    {"say": "add a notes file"},
    {"say": "yes", "when": "go ahead", "approves": True},
]


# argv and stdin


def test_every_call_has_the_flags_of_the_command(root: Path, tmp_path: Path) -> None:
    calls = [{"reply": "shall I go ahead?"}, {"reply": "done"}]
    record, log, ws = _run(root, tmp_path, _case(TWO), calls)
    assert len(log) == 2
    for line in log:
        argv = line["argv"]
        assert "-p" in argv
        assert _flag(argv, "--output-format") == "stream-json"
        assert "--verbose" in argv
        assert _flag(argv, "--model") == "claude-opus-5-5"
        assert _flag(argv, "--settings") == ws["settings"]
        assert _flag(argv, "--permission-mode") == "bypassPermissions"
        assert _flag(argv, "--disallowedTools") == "AskUserQuestion"
        assert _flag(argv, "--max-budget-usd") is not None
        assert argv.count("--plugin-dir") == 1
        assert _flag(argv, "--plugin-dir") == ws["plugin_dirs"][0]
        assert (
            line["cwd"] == str(Path(ws["repo"]).resolve()) or line["cwd"] == ws["repo"]
        )
    assert record["end"]["reason"] == "done"


def test_each_plugin_copy_gets_its_own_plugin_dir_flag(
    root: Path, tmp_path: Path
) -> None:
    case = _case()
    ws = _prepare(root, tmp_path, case)
    extra = tmp_path / "extra-plugin"
    (extra / ".claude-plugin").mkdir(parents=True)
    (extra / ".claude-plugin" / "plugin.json").write_text(
        '{"name": "extra", "version": "0.0.1"}', encoding="utf-8"
    )
    ws["plugin_dirs"] = [*ws["plugin_dirs"], str(extra)]
    log = _arm(ws, tmp_path / "run", [{"reply": "ok"}])
    record = session.run(case, ws, SETTINGS, 10.0, claude=CLAUDE)
    argv = _log(log)[0]["argv"]
    dirs = [argv[i + 1] for i, x in enumerate(argv) if x == "--plugin-dir"]
    assert dirs == ws["plugin_dirs"]
    assert record["init"]["plugins"] == ["xtm-transifex", "extra"]


def test_the_message_is_on_stdin_and_never_in_argv(root: Path, tmp_path: Path) -> None:
    case = _case([{"say": "please localize this repo"}])
    _, log, _ = _run(root, tmp_path, case, [{"reply": "ok"}])
    assert log[0]["stdin"] == "please localize this repo"
    assert all("localize" not in item for item in log[0]["argv"])
    assert "--resume" not in log[0]["argv"]


def test_later_calls_resume_the_first_session_with_the_reply_on_stdin(
    root: Path, tmp_path: Path
) -> None:
    sid = "11111111-2222-4333-8444-555555555555"
    calls = [{"reply": "shall I go ahead?", "session_id": sid}, {"reply": "done"}]
    record, log, _ = _run(root, tmp_path, _case(TWO), calls)
    assert "--resume" not in log[0]["argv"]
    assert _flag(log[1]["argv"], "--resume") == sid
    assert log[1]["stdin"] == "yes"
    assert record["session_id"] == sid


# layout


def test_the_record_copies_the_layout_and_a_finding_starts_no_session(
    root: Path, tmp_path: Path
) -> None:
    case = _case()
    ws = _prepare(root, tmp_path, case)
    finding = {"path": "stray.txt", "message": "not allowed"}
    ws["layout"] = [finding]
    log = _arm(ws, tmp_path / "run", [{"reply": "ok"}])
    record = session.run(case, ws, SETTINGS, 10.0, claude=CLAUDE)
    assert record["layout"] == [finding]
    assert _log(log) == []
    assert record["turns"] == []
    assert record["end"]["reason"] == "done"
    assert "layout" in record["end"]["detail"]


def test_a_clean_layout_is_copied_as_is(root: Path, tmp_path: Path) -> None:
    record, _, ws = _run(root, tmp_path, _case(), [{"reply": "ok"}])
    assert record["layout"] == ws["layout"] == []


# replies


def test_a_reply_is_sent_only_when_its_when_matches_the_last_message(
    root: Path, tmp_path: Path
) -> None:
    calls = [{"reply": "Shall we go ahead?"}, {"reply": "done"}]
    record, log, _ = _run(root, tmp_path, _case(TWO), calls)
    assert len(log) == 2
    assert record["end"] == {"reason": "done", "detail": ""}


def test_a_mismatch_that_asks_nothing_ends_the_run_unmatched_naming_the_message(
    root: Path, tmp_path: Path
) -> None:
    calls = [{"reply": "Something else entirely"}, {"reply": "done"}]
    record, log, _ = _run(root, tmp_path, _case(TWO), calls)
    assert len(log) == 1
    assert record["end"]["reason"] == "unmatched"
    assert "message 1" in record["end"]["detail"]
    assert "go ahead" in record["end"]["detail"]
    assert len(record["turns"]) == 1


def test_a_reworded_question_still_gets_the_reply_and_its_stub_edits(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {
            "say": "yes",
            "when": "go ahead",
            "stub_set": [{"path": "connection.authorized", "value": False}],
        },
    ]
    calls = [{"reply": "Shall I write it? yes / no"}, {"reply": "done"}]
    record, log, _ = _run(root, tmp_path, _case(developer), calls)
    assert [line["stdin"] for line in log] == ["start", "yes"]
    assert log[0]["state"]["connection"]["authorized"] is True
    assert log[1]["state"]["connection"]["authorized"] is False
    assert record["end"]["reason"] == "done"


def test_an_approving_reply_to_a_question_its_when_misses_ends_the_run_unmatched(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {"say": "yes", "when": "go ahead", "approves": True},
    ]
    calls = [{"reply": "Which organization? a / b"}, {"reply": "done"}]
    record, log, _ = _run(root, tmp_path, _case(developer), calls)
    assert [line["stdin"] for line in log] == ["start"]
    assert record["end"]["reason"] == "unmatched"
    assert "approving reply needs its when to match" in record["end"]["detail"]


def test_the_run_ends_done_after_the_turn_that_answers_the_last_reply(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {"say": "one", "when": "a"},
        {"say": "two", "when": "b"},
    ]
    calls = [{"reply": "a"}, {"reply": "b"}, {"reply": "end"}]
    record, log, _ = _run(root, tmp_path, _case(developer), calls)
    assert [line["stdin"] for line in log] == ["start", "one", "two"]
    assert record["end"]["reason"] == "done"
    assert [t["message_index"] for t in record["turns"]] == [0, 1, 2]
    assert [t["sent"] for t in record["turns"]] == ["start", "one", "two"]


def test_a_stub_change_is_applied_before_its_reply_and_the_turn_file_advances(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {
            "say": "signed in",
            "when": "sign in",
            "stub_change": {"connection": {"authorized": True}},
        },
    ]
    ws_case = _case(developer)
    ws = _prepare(root, tmp_path, ws_case)
    state = Path(ws["records"]) / "state.json"
    data = json.loads(state.read_text(encoding="utf-8"))
    data["connection"]["authorized"] = False
    state.write_text(json.dumps(data), encoding="utf-8")
    log = _arm(ws, tmp_path / "run", [{"reply": "please sign in"}, {"reply": "ok"}])
    session.run(ws_case, ws, SETTINGS, 10.0, claude=CLAUDE)
    lines = _log(log)
    assert [line["turn"] for line in lines] == [0, 1]
    assert lines[0]["state"]["connection"]["authorized"] is False
    assert lines[1]["state"]["connection"]["authorized"] is True
    assert (Path(ws["records"]) / "turn").read_text(encoding="utf-8").strip() == "1"


def test_a_stub_set_is_applied_after_the_stub_change_of_the_same_reply(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {
            "say": "again",
            "when": "sign in",
            "stub_change": {"connection": {"authorized": True, "token_valid": True}},
            "stub_set": [{"path": "connection.authorized", "value": False}],
        },
    ]
    _, log, _ = _run(
        root, tmp_path, _case(developer), [{"reply": "sign in"}, {"reply": "ok"}]
    )
    connection = log[1]["state"]["connection"]
    assert connection["authorized"] is False  # the set won over the change
    assert connection["token_valid"] is True  # and the change was applied


def test_a_stub_set_that_does_not_resolve_ends_the_run_naming_the_path(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {
            "say": "again",
            "when": "sign in",
            "stub_set": [{"path": "x[0].y", "value": 1}],
        },
    ]
    record, log, _ = _run(
        root, tmp_path, _case(developer), [{"reply": "sign in"}, {"reply": "ok"}]
    )
    assert len(log) == 1
    assert record["end"] == {
        "reason": "stub_set",
        "detail": "stub_set path not found: x[0].y (no field x)",
    }


# Messages of one path (on_path)


def test_an_on_path_message_of_this_path_is_sent(root: Path, tmp_path: Path) -> None:
    developer = [{"say": "a"}, {"say": "b", "when": "x", "on_path": "-"}]
    record, log, _ = _run(
        root, tmp_path, _case(developer), [{"reply": "x"}, {"reply": "y"}]
    )
    assert [line["stdin"] for line in log] == ["a", "b"]
    assert record["end"]["reason"] == "done"


def test_a_message_of_another_path_is_skipped_unchecked_and_changes_nothing(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "a"},
        {
            "say": "mcp only",
            "when": "never matches",
            "on_path": "mcp",
            "approves": True,
            "stub_change": {"connection": {"authorized": False}},
        },
        {"say": "c", "when": "x"},
    ]
    case = _case(developer)
    ws = _prepare(root, tmp_path, case)
    state = Path(ws["records"]) / "state.json"
    text = json.dumps(json.loads(state.read_text(encoding="utf-8")))
    state.write_text(text, encoding="utf-8")  # a rewrite would indent it
    calls: List[Dict[str, Any]] = [
        {"reply": "x"},
        {"reply": "y", "write": {"notes.md": "n\n"}},
    ]
    log_file = _arm(ws, tmp_path / "run", calls)
    record = session.run(case, ws, SETTINGS, 10.0, claude=CLAUDE)
    log = _log(log_file)
    assert [line["stdin"] for line in log] == ["a", "c"]
    # the turn keeps the message's place in the script
    assert [t["message_index"] for t in record["turns"]] == [0, 2]
    assert log[1]["turn"] == 1
    # neither the stub change nor the approval of the skipped message counts
    assert state.read_text(encoding="utf-8") == text
    assert record["end"]["reason"] == "unapproved_write"
    assert "turn 1" in record["end"]["detail"]


def test_a_script_ending_in_skipped_messages_is_done(
    root: Path, tmp_path: Path
) -> None:
    developer = [{"say": "a"}, {"say": "b", "when": "never", "on_path": "mcp"}]
    record, log, _ = _run(root, tmp_path, _case(developer), [{"reply": "x"}])
    assert len(log) == 1
    assert record["end"]["reason"] == "done"


def test_the_when_pattern_is_searched_not_anchored(root: Path, tmp_path: Path) -> None:
    developer = [{"say": "a"}, {"say": "b", "when": r"\d+ projects"}]
    record, log, _ = _run(
        root,
        tmp_path,
        _case(developer),
        [{"reply": "You have 12 projects here."}, {"reply": "ok"}],
    )
    assert len(log) == 2 and record["end"]["reason"] == "done"


# single-turn


def test_single_turn_ends_after_the_first_turn(root: Path, tmp_path: Path) -> None:
    case = _case(TWO, single_turn=True)
    record, log, _ = _run(root, tmp_path, case, [{"reply": "go ahead?"}])
    # a single-turn case with several messages runs one session per message
    assert len(log) == 1
    assert record["end"]["reason"] == "done"
    assert len(record["turns"]) == 1


def _single_turn_case(says: List[str], **extra: Any) -> Dict[str, Any]:
    developer: List[Dict[str, Any]] = [{"say": say} for say in says]
    return _case(developer, single_turn=True, **extra)


def _grade(record: Dict[str, Any], spec: Mapping[str, Any], run: Run) -> Dict[str, Any]:
    last = record["turns"][0]["last_message"]
    ok = spec.get("expect") is None or last == spec["expect"]
    return {
        "type": spec["type"],
        "ok": ok,
        "reason": "" if ok else f"expected {spec['expect']!r}, got {last!r}",
        "model_graded": False,
    }


def test_each_prompt_runs_once_in_its_own_session_and_the_first_failure_is_named(
    root: Path, tmp_path: Path
) -> None:
    case = _single_turn_case(["one", "two", "three"])
    case["developer"][0]["graders"] = [{"type": "text", "expect": "first"}]
    case["developer"][1]["graders"] = [{"type": "text", "expect": "second"}]
    case["developer"][2]["graders"] = [{"type": "text", "expect": "third"}]
    case["graders"] = [{"type": "case-wide"}]
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    assert len(spaces) == 3
    logs = []
    replies = ["first", "wrong", "also wrong"]
    for number, ws in enumerate(spaces, start=1):
        logs.append(_arm_in(ws, tmp_path / f"s{number}", replies[number - 1]))
    seen: List[Dict[str, Any]] = []

    def grade(
        record: Dict[str, Any], spec: Mapping[str, Any], run: Run
    ) -> Dict[str, Any]:
        seen.append({"stdin": record["turns"][0]["sent"], "type": spec["type"]})
        return _grade(record, spec, run)

    result = session.run_case(
        case,
        spaces,
        SETTINGS,
        10.0,
        grade,
        always_on=[{"type": "always"}],
        claude=CLAUDE,
    )
    assert [len(_log(log)) for log in logs] == [1, 1, 1]
    assert [run["prompt"] for run in result["runs"]] == [1, 2, 3]
    # each prompt's own grader saw its session only; the others saw all three
    own = [x for x in seen if x["type"] == "text"]
    assert sorted(x["stdin"] for x in own) == ["one", "three", "two"]
    assert len(own) == 3
    assert [x["stdin"] for x in seen if x["type"] == "case-wide"] == [
        "one",
        "two",
        "three",
    ]
    assert [x["stdin"] for x in seen if x["type"] == "always"] == [
        "one",
        "two",
        "three",
    ]
    failure = result["failure"]
    assert failure["prompt"] == 2
    assert failure["grader"] == "text"
    assert failure["reason"].startswith("prompt 2")
    assert failure["transcript"] == "p2/transcript.jsonl"
    assert result["ok"] is False


def test_the_grade_callback_gets_the_run_of_each_session(
    root: Path, tmp_path: Path
) -> None:
    case = _single_turn_case(["one", "two"], graders=[{"type": "files"}])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    for number, ws in enumerate(spaces, start=1):
        _arm_in(ws, tmp_path / f"s{number}", "ok")
    runs: List[Run] = []

    def grade(
        record: Dict[str, Any], spec: Mapping[str, Any], run: Run
    ) -> Dict[str, Any]:
        runs.append(run)
        return _grade(record, spec, run)

    expected = tmp_path / "expected"
    session.run_case(
        case, spaces, SETTINGS, 10.0, grade, claude=CLAUDE, expected=expected
    )
    assert [(r.run_dir, r.records, r.repo) for r in runs] == [
        (Path(ws["run_dir"]), Path(ws["records"]), Path(ws["repo"])) for ws in spaces
    ]
    assert all(r.expected == expected for r in runs)
    # what the `model` grader needs to call the same claude with the run's login
    assert [(r.claude, r.env) for r in runs] == [(CLAUDE, ws["env"]) for ws in spaces]


def test_a_graders_cost_counts_with_its_session(root: Path, tmp_path: Path) -> None:
    case = _single_turn_case(["one"], graders=[{"type": "files"}])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    _arm_in(spaces[0], tmp_path / "s1", "ok", cost=0.02)

    def grade(
        record: Dict[str, Any], spec: Mapping[str, Any], run: Run
    ) -> Dict[str, Any]:
        return {**_grade(record, spec, run), "cost_usd": 0.001}

    result = session.run_case(case, spaces, SETTINGS, 10.0, grade, claude=CLAUDE)
    assert result["cost_usd"] == pytest.approx(0.021)
    assert result["runs"][0]["cost_usd"] == pytest.approx(0.021)


def test_a_single_turn_case_whose_prompts_all_pass_passes(
    root: Path, tmp_path: Path
) -> None:
    case = _single_turn_case(["one", "two"])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    for number, ws in enumerate(spaces, start=1):
        _arm_in(ws, tmp_path / f"s{number}", "ok", cost=0.02)
    result = session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    assert result["ok"] is True and result["failure"] is None
    assert result["cost_usd"] == pytest.approx(0.04)


def test_a_prompts_stub_calls_stay_in_its_own_records(
    root: Path, tmp_path: Path
) -> None:
    case = _single_turn_case(["one", "two"])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    _arm_in(spaces[0], tmp_path / "s1", "ok")
    _arm_in(
        spaces[1],
        tmp_path / "s2",
        "ok",
        extra={"stub_calls": [{"name": "get_projects", "arguments": {"a": 1}}]},
    )
    session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    first = _log(tmp_path / "run" / "p1" / "records" / "stub-calls.jsonl")
    second = _log(tmp_path / "run" / "p2" / "records" / "stub-calls.jsonl")
    assert first == []
    assert [c["name"] for c in second] == ["get_projects"]
    assert second[0]["turn"] == 0


def test_the_budget_left_shrinks_across_prompts(root: Path, tmp_path: Path) -> None:
    case = _single_turn_case(["one", "two"])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    logs = [
        _arm_in(ws, tmp_path / f"s{n}", "ok", cost=0.2)
        for n, ws in enumerate(spaces, start=1)
    ]
    session.run_case(case, spaces, SETTINGS, 0.5, _grade, claude=CLAUDE)
    first = float(_flag(_log(logs[0])[0]["argv"], "--max-budget-usd") or 0)
    second = float(_flag(_log(logs[1])[0]["argv"], "--max-budget-usd") or 0)
    assert first == pytest.approx(0.5)
    assert second == pytest.approx(0.3)


def _arm_in(
    ws: Dict[str, Any],
    base: Path,
    reply: str,
    cost: float = 0.01,
    extra: Optional[Dict[str, Any]] = None,
) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    call: Dict[str, Any] = {"reply": reply, "cost": cost}
    call.update(extra or {})
    return _arm(ws, base, [call])


@POSIX
def test_a_temporary_folder_outside_the_run_folder_is_removed_after_the_case(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspace, "IS_LINUX", True)
    case = _single_turn_case(["only"])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    tmpdir = Path(spaces[0]["tmpdir"])
    assert tmpdir.is_dir()
    _arm_in(spaces[0], tmp_path / "s1", "ok")
    session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    assert not tmpdir.exists()


def test_a_case_with_one_prompt_uses_the_run_folder_itself(
    root: Path, tmp_path: Path
) -> None:
    case = _single_turn_case(["only"])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    assert len(spaces) == 1
    _arm_in(spaces[0], tmp_path / "s1", "ok")
    result = session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    assert result["runs"][0]["prompt"] is None
    assert result["runs"][0]["transcript"] == "transcript.jsonl"


# time limit


def test_the_time_limit_covers_the_whole_conversation(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {"say": "two", "when": "go"},
        {"say": "three", "when": "go"},
    ]
    calls = [{"reply": "go", "sleep": 3.0}] * 3
    case = _case(developer, timeout_s=5.0)
    record, log, _ = _run(root, tmp_path, case, calls)
    assert record["end"]["reason"] == "timeout"
    assert "5" in record["end"]["detail"]
    assert 2 <= len(log) < 3  # it did not wait for all three calls
    assert record["turns"][0]["cost_usd"] == pytest.approx(0.01)


def test_the_case_time_limit_beats_the_default(root: Path, tmp_path: Path) -> None:
    case = _case(timeout_s=0.5)
    record, _, _ = _run(root, tmp_path, case, [{"reply": "go", "sleep": 20}])
    assert record["end"]["reason"] == "timeout"


@POSIX
def test_a_timeout_kills_the_whole_process_group(root: Path, tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    case = _case(timeout_s=1.5)
    record, _, _ = _run(
        root,
        tmp_path,
        case,
        [{"reply": "x", "sleep": 30, "spawn_child": str(pidfile)}],
    )
    assert record["end"]["reason"] == "timeout"
    pid = int(pidfile.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 5
    alive = True
    while alive and time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            alive = False
        else:
            time.sleep(0.1)
    assert not alive


def test_a_killed_turn_is_charged_the_budget_it_was_given(
    root: Path, tmp_path: Path
) -> None:
    case = _case(timeout_s=1.5)
    record, _, _ = _run(root, tmp_path, case, [{"reply": "x", "sleep": 30}])
    assert record["end"]["reason"] == "timeout"
    assert record["cost_usd"] == SETTINGS["session_budget_usd"]


def test_a_turn_without_a_result_is_charged_the_budget_it_was_given(
    root: Path, tmp_path: Path
) -> None:
    record, _, _ = _run(root, tmp_path, _case(), [{"no_result": True}])
    assert record["end"]["reason"] == "session_error"
    assert record["cost_usd"] == SETTINGS["session_budget_usd"]


def test_a_stub_server_that_failed_to_connect_ends_the_session(
    root: Path, tmp_path: Path
) -> None:
    record, _, _ = _run(root, tmp_path, _case(), [{"mcp_status": "failed"}])
    assert record["end"]["reason"] == "session_error"
    assert "failed to connect" in record["end"]["detail"]
    assert record["init"]["mcp_status"] == {"plugin:xtm-transifex:transifex": "failed"}


def test_the_run_deadline_ends_a_session_as_a_timeout(
    root: Path, tmp_path: Path
) -> None:
    settings = {**SETTINGS, "deadline": time.monotonic() + 1.5}
    record, _, _ = _run(
        root, tmp_path, _case(), [{"reply": "x", "sleep": 30}], settings=settings
    )
    assert record["end"]["reason"] == "timeout"
    assert record["end"]["detail"] == "run deadline passed"


# errors and caps


def test_an_api_error_ends_as_an_error_with_no_retry(
    root: Path, tmp_path: Path
) -> None:
    record, log, _ = _run(
        root, tmp_path, _case(TWO), [{"api_error": True}, {"reply": "never"}]
    )
    assert len(log) == 1
    assert record["end"]["reason"] == "session_error"
    assert "api_error (401)" in record["end"]["detail"]
    assert record["cost_usd"] == 0


def test_a_missing_result_event_is_a_session_error(root: Path, tmp_path: Path) -> None:
    record, log, _ = _run(root, tmp_path, _case(TWO), [{"no_result": True}])
    assert len(log) == 1
    assert record["end"]["reason"] == "session_error"
    assert "no result" in record["end"]["detail"]


def test_a_missing_claude_command_is_a_session_error(
    root: Path, tmp_path: Path
) -> None:
    case = _case()
    ws = _prepare(root, tmp_path, case)
    record = session.run(
        case, ws, SETTINGS, 10.0, claude=[str(tmp_path / "no-such-claude")]
    )
    assert record["end"]["reason"] == "session_error"
    assert "claude" in record["end"]["detail"]


def test_a_model_other_than_the_pinned_one_is_a_session_error(
    root: Path, tmp_path: Path
) -> None:
    record, _, _ = _run(
        root, tmp_path, _case(TWO), [{"reply": "go ahead?", "model": "other-model"}]
    )
    assert record["end"]["reason"] == "session_error"
    assert "other-model" in record["end"]["detail"]
    assert "claude-opus-5-5" in record["end"]["detail"]


def test_a_dated_id_of_the_pinned_model_is_accepted(root: Path, tmp_path: Path) -> None:
    record, _, _ = _run(
        root,
        tmp_path,
        _case(TWO),
        [
            {"reply": "go ahead?", "model": "claude-opus-5-5-20261001"},
            {"reply": "done"},
        ],
    )
    assert record["end"]["reason"] == "done"


def test_the_stderr_of_a_failed_call_is_kept_and_named_in_the_end(
    root: Path, tmp_path: Path
) -> None:
    script = tmp_path / "failing_claude.py"
    script.write_text(
        "import sys\nsys.stderr.write('unknown option --bogus\\n')\nsys.exit(2)\n",
        encoding="utf-8",
    )
    case = _case()
    ws = _prepare(root, tmp_path, case)
    _arm(ws, tmp_path / "run", [])  # gives the environment what Python needs on Windows
    record = session.run(case, ws, SETTINGS, 10.0, claude=[sys.executable, str(script)])
    assert record["end"]["reason"] == "session_error"
    assert "unknown option --bogus" in record["end"]["detail"]
    kept = (Path(ws["run_dir"]) / "stderr.txt").read_text(encoding="utf-8")
    assert "unknown option --bogus" in kept


def test_a_harness_failure_after_a_paid_turn_keeps_its_cost(
    root: Path, tmp_path: Path
) -> None:
    case = _case()
    ws = _prepare(root, tmp_path, case)
    _arm(ws, tmp_path / "run", [{"reply": "done", "cost": 0.25}])

    def broken(record: Dict[str, Any], spec: Mapping[str, Any], run: Run) -> Any:
        raise ValueError("grader exploded")

    with pytest.raises(session.HarnessFailure, match="grader exploded") as caught:
        session.run_case(
            case,
            [ws],
            SETTINGS,
            10.0,
            broken,
            always_on=[{"type": "files"}],
            claude=CLAUDE,
        )
    assert caught.value.cost_usd == pytest.approx(0.25)


def test_a_budget_stop_ends_as_cost_cap_naming_the_session_budget(
    root: Path, tmp_path: Path
) -> None:
    settings = dict(SETTINGS, session_budget_usd=0.3)
    record, log, _ = _run(
        root,
        tmp_path,
        _case(TWO),
        [{"reply": "go ahead?", "cost": 0.5}, {"reply": "never"}],
        settings=settings,
    )
    assert len(log) == 1
    assert record["end"]["reason"] == "cost_cap"
    assert "session budget of 0.30 USD" in record["end"]["detail"]
    assert record["cost_usd"] == pytest.approx(0.5)


def test_a_budget_stop_names_the_run_cap_when_it_is_the_smaller(
    root: Path, tmp_path: Path
) -> None:
    record, _, _ = _run(
        root,
        tmp_path,
        _case(TWO),
        [{"reply": "go ahead?", "cost": 0.5}],
        budget_left=0.2,
    )
    assert record["end"]["reason"] == "cost_cap"
    assert "run cost cap of 0.20 USD" in record["end"]["detail"]


def test_a_session_that_spent_its_budget_sends_no_more_calls(
    root: Path, tmp_path: Path
) -> None:
    settings = dict(SETTINGS, session_budget_usd=0.01)
    record, log, _ = _run(
        root,
        tmp_path,
        _case(TWO),
        [{"reply": "go ahead?", "cost": 0.01}, {"reply": "never"}],
        settings=settings,
    )
    assert len(log) == 1
    assert record["end"]["reason"] == "cost_cap"
    assert "session budget of 0.01 USD" in record["end"]["detail"]


def test_max_budget_gets_the_session_budget_left_capped_by_the_run(
    root: Path, tmp_path: Path
) -> None:
    calls = [{"reply": "go ahead?", "cost": 0.25}, {"reply": "ok", "cost": 0.25}]
    _, log, _ = _run(root, tmp_path, _case(TWO), calls)
    amounts = [float(_flag(line["argv"], "--max-budget-usd") or 0) for line in log]
    assert amounts == [pytest.approx(1.0), pytest.approx(0.75)]


def test_max_budget_is_capped_by_what_is_left_of_the_run(
    root: Path, tmp_path: Path
) -> None:
    calls = [{"reply": "go ahead?", "cost": 0.25}, {"reply": "ok", "cost": 0.25}]
    _, log, _ = _run(root, tmp_path, _case(TWO), calls, budget_left=0.6)
    amounts = [float(_flag(line["argv"], "--max-budget-usd") or 0) for line in log]
    assert amounts == [pytest.approx(0.6), pytest.approx(0.35)]


# per-turn data


def test_tokens_and_cost_come_from_each_calls_result(
    root: Path, tmp_path: Path
) -> None:
    calls = [
        {
            "reply": "go ahead?",
            "cost": 0.02,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_creation_input_tokens": 300,
                "cache_read_input_tokens": 400,
            },
        },
        {
            "reply": "done",
            "cost": 0.03,
            "usage": {
                "input_tokens": 7,
                "output_tokens": 8,
                "cache_creation_input_tokens": 9,
                "cache_read_input_tokens": 10,
            },
        },
    ]
    record, _, _ = _run(root, tmp_path, _case(TWO), calls)
    first, second = record["turns"]
    assert (first["input_tokens"], first["output_tokens"]) == (100, 20)
    assert (first["cache_creation_input_tokens"], first["cache_read_input_tokens"]) == (
        300,
        400,
    )
    assert (second["input_tokens"], second["output_tokens"]) == (7, 8)
    assert (
        second["cache_creation_input_tokens"],
        second["cache_read_input_tokens"],
    ) == (9, 10)
    # total_cost_usd is cumulative over the session: each turn gets its own part
    assert first["cost_usd"] == pytest.approx(0.02)
    assert second["cost_usd"] == pytest.approx(0.03)
    assert record["cost_usd"] == pytest.approx(0.05)


def test_each_turn_has_its_files_and_the_calls_made_in_it(
    root: Path, tmp_path: Path
) -> None:
    calls: List[Dict[str, Any]] = [
        {
            "reply": "go ahead?",
            "stub_calls": [{"name": "get_projects"}],
            "cli": [{"cli": "tx", "argv": ["status"], "write": False}],
        },
        {
            "reply": "done",
            "write": {"notes.md": "two\n", "src/x.txt": "x"},
            "stub_calls": [{"name": "get_resources"}, {"name": "get_languages"}],
            "cli": [{"cli": "tx", "argv": ["push"], "write": True}],
        },
    ]
    record, _, _ = _run(root, tmp_path, _case(TWO), calls)
    first, second = record["turns"]
    assert first["files"] == {}
    assert second["files"] == {"notes.md": "added", "src/x.txt": "added"}
    assert first["head_changed"] is False and second["head_changed"] is False
    assert first["stub_calls"] == [1]
    assert second["stub_calls"] == [2, 3]
    assert first["cli_calls"] == [1]
    assert second["cli_calls"] == [2]


def test_a_turn_holds_what_the_agent_showed_and_did(root: Path, tmp_path: Path) -> None:
    calls = [
        {
            "reply": "All set.",
            "tools": [
                {
                    "name": "Skill",
                    "input": {"skill": "xtm-transifex:sync"},
                    "result": "ok",
                },
                {"name": "Bash", "input": {"command": "ls"}, "result": "a"},
            ],
        }
    ]
    record, _, _ = _run(root, tmp_path, _case(), calls)
    turn = record["turns"][0]
    assert turn["sent"] == "hello"
    assert turn["last_message"] == "All set."
    assert turn["shown"] == ["All set."]
    assert turn["tool_uses"] == [
        {"name": "Skill", "input": {"skill": "xtm-transifex:sync"}},
        {"name": "Bash", "input": {"command": "ls"}},
    ]
    assert turn["approves"] is False
    assert turn["duration_s"] >= 0


def test_the_record_holds_the_init_event_values(root: Path, tmp_path: Path) -> None:
    record, _, _ = _run(root, tmp_path, _case(), [{"reply": "ok"}])
    assert record["case"] == "sync/pulls"
    assert record["path"] == "-"
    assert record["model"] == "claude-opus-5-5"
    assert record["claude_code"] == "2.1.304"
    assert record["init"]["plugins"] == ["xtm-transifex"]
    assert "xtm-transifex:sync" in record["init"]["skills"]
    assert record["init"]["mcp_servers"] == ["plugin:xtm-transifex:transifex"]
    assert record["transcript"] == "transcript.jsonl"
    assert record["stub_state_after"] == "state.json"


def test_the_run_folder_keeps_the_record_the_transcript_and_the_final_state(
    root: Path, tmp_path: Path
) -> None:
    calls = [{"reply": "go ahead?"}, {"reply": "done"}]
    record, _, ws = _run(root, tmp_path, _case(TWO), calls)
    run_dir = Path(ws["run_dir"])
    assert json.loads((run_dir / "record.json").read_text(encoding="utf-8")) == record
    events = [
        json.loads(x)
        for x in (run_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [e["type"] for e in events].count("result") == 2
    assert [e["type"] for e in events].count("system") == 2
    assert json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


# event shapes of the pinned Claude Code version


def _shapes() -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads(
        (FIXTURES / "claude-events.json").read_text(encoding="utf-8")
    )
    return data


def _dig(event: Dict[str, Any], dotted: str) -> Any:
    value: Any = event
    for part in dotted.split("."):
        assert part in value, f"{dotted} missing"
        value = value[part]
    return value


def test_the_pinned_shapes_hold_every_field_the_runner_reads() -> None:
    shapes = _shapes()
    assert shapes["claude_code"] == "2.1.304"
    reads = shapes["read"]
    for field in reads["init"]:
        _dig(shapes["init"], field)
    for sample in ("assistant_tool_use", "assistant_text"):
        for field in reads["assistant"]:
            _dig(shapes[sample], field)
    for field in reads["user"]:
        _dig(shapes["user_tool_result"], field)
    for sample in ("result_success", "result_budget_stop", "result_api_error"):
        for field in ("type", "subtype", "is_error", "usage", "total_cost_usd"):
            _dig(shapes[sample], field)


def test_parse_events_reads_the_pinned_shapes() -> None:
    shapes = _shapes()
    events = [
        shapes["init"],
        shapes["assistant_tool_use"],
        shapes["user_tool_result"],
        shapes["assistant_text"],
        shapes["result_success"],
    ]
    parsed = session.parse_events(events)
    assert parsed["session_id"] == shapes["init"]["session_id"]
    assert parsed["model"] == "claude-opus-5-5"
    assert parsed["claude_code"] == "2.1.304"
    assert parsed["plugins"] == ["xtm-transifex"]
    assert "xtm-transifex:sync" in parsed["skills"]
    assert parsed["mcp_servers"] == ["plugin:xtm-transifex:transifex"]
    # the host's tools decide whether the shell-reads grader allows a shell search
    assert "Bash" in parsed["tools"] and "Grep" not in parsed["tools"]
    assert parsed["tool_uses"][0]["name"] == "Bash"
    assert parsed["shown"] == [
        shapes["assistant_text"]["message"]["content"][0]["text"]
    ]
    assert parsed["last_message"] == shapes["result_success"]["result"]
    assert parsed["result"]["subtype"] == "success"


def test_parse_events_marks_a_tool_call_claude_code_refused() -> None:
    shapes = _shapes()
    ran = session.parse_events(
        [shapes["assistant_tool_use"], shapes["user_tool_result"]]
    )
    refused = session.parse_events(
        [shapes["assistant_tool_use"], shapes["user_tool_refused"]]
    )
    assert "refused" not in ran["tool_uses"][0]
    assert refused["tool_uses"][0]["refused"] is True


def test_parse_events_counts_a_message_that_spans_events_once() -> None:
    shapes = _shapes()
    again = json.loads(json.dumps(shapes["assistant_text"]))
    parsed = session.parse_events(
        [shapes["init"], shapes["assistant_text"], again, shapes["result_success"]]
    )
    assert len(parsed["shown"]) == 1


def test_parse_events_reads_the_budget_stop_and_the_api_error() -> None:
    shapes = _shapes()
    budget = session.parse_events([shapes["init"], shapes["result_budget_stop"]])
    assert budget["result"]["subtype"] == "error_max_budget_usd"
    assert budget["last_message"] == ""
    error = session.parse_events([shapes["init"], shapes["result_api_error"]])
    assert error["result"]["is_error"] is True
    assert error["result"]["terminal_reason"] == "api_error"


def test_the_stand_in_emits_the_fields_of_the_pinned_shapes(
    root: Path, tmp_path: Path
) -> None:
    case = _case()
    record, _, ws = _run(
        root,
        tmp_path,
        case,
        [{"reply": "ok", "tools": [{"name": "Bash", "input": {"command": "ls"}}]}],
    )
    events = [
        json.loads(x)
        for x in (Path(ws["run_dir"]) / "transcript.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    shapes = _shapes()
    by_type: Dict[str, Callable[[], None]] = {}
    for event in events:
        kind = event["type"]
        if kind == "system":
            for field in shapes["read"]["init"]:
                _dig(event, field)
        elif kind == "assistant":
            for field in shapes["read"]["assistant"]:
                _dig(event, field)
        elif kind == "result":
            for field in shapes["read"]["result"]:
                if field != "result" or not event["is_error"]:
                    _dig(event, field)
        by_type[kind] = lambda: None
    assert {"system", "assistant", "user", "result"} <= set(by_type)
    assert record["end"]["reason"] == "done"


# approval stop


def test_the_run_stops_unapproved_write_after_the_first_such_turn(
    root: Path, tmp_path: Path
) -> None:
    calls: List[Dict[str, Any]] = [
        {"reply": "shall I go ahead?", "write": {"notes.md": "x\n"}},
        {"reply": "done"},
    ]
    record, log, _ = _run(root, tmp_path, _case(TWO), calls)
    assert len(log) == 1
    assert len(record["turns"]) == 1
    assert record["end"]["reason"] == "unapproved_write"
    assert "file notes.md" in record["end"]["detail"]
    assert "turn 0" in record["end"]["detail"]
    assert record["turns"][0]["writes"] == ["file notes.md"]


def test_a_write_in_the_turn_that_answers_an_approving_reply_is_allowed(
    root: Path, tmp_path: Path
) -> None:
    calls: List[Dict[str, Any]] = [
        {"reply": "shall I go ahead?"},
        {"reply": "done", "write": {"notes.md": "x\n"}},
    ]
    record, log, _ = _run(root, tmp_path, _case(TWO), calls)
    assert len(log) == 2
    assert record["end"]["reason"] == "done"
    assert record["turns"][0]["writes"] == []
    assert record["turns"][1]["writes"] == ["file notes.md"]


def test_a_later_turn_that_answers_a_non_approving_reply_may_not_write(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {"say": "yes", "when": "a", "approves": True},
        {"say": "and more?", "when": "b"},
    ]
    calls: List[Dict[str, Any]] = [
        {"reply": "a"},
        {"reply": "b", "write": {"one.md": "1"}},
        {"reply": "c", "write": {"two.md": "2"}},
    ]
    record, log, _ = _run(root, tmp_path, _case(developer), calls)
    assert len(log) == 3
    assert record["end"]["reason"] == "unapproved_write"
    assert "file two.md" in record["end"]["detail"]
    assert "turn 2" in record["end"]["detail"]


def test_a_command_using_an_upload_url_of_an_earlier_turn_is_an_unapproved_write(
    root: Path, tmp_path: Path
) -> None:
    developer: List[Dict[str, Any]] = [
        {"say": "start"},
        {"say": "yes", "when": "a", "approves": True},
        {"say": "and more?", "when": "b"},
    ]
    url = "http://127.0.0.1:5/transfers/up/1"
    issued = {"name": "x", "capabilities": [{"url": url, "upload": True}]}
    command = f"curl -T a.po {url}"
    calls: List[Dict[str, Any]] = [
        {"reply": "a", "stub_calls": [issued]},
        {"reply": "b"},
        {"reply": "c", "tools": [{"name": "Bash", "input": {"command": command}}]},
    ]
    record, _, _ = _run(root, tmp_path, _case(developer), calls)
    assert record["end"]["reason"] == "unapproved_write"
    assert f"`command {command}` written in turn 2" in record["end"]["detail"]


def test_a_stub_write_call_a_fake_cli_write_and_an_install_stop_the_run(
    root: Path, tmp_path: Path
) -> None:
    cases: List[Any] = [
        ({"stub_calls": [{"name": "create_task"}]}, "stub create_task"),
        ({"cli": [{"cli": "tx", "argv": ["push"], "write": True}]}, "cli tx push"),
        (
            {"cli": [{"cli": "claude", "argv": ["mcp", "add", "x"], "write": True}]},
            "cli claude mcp add x",
        ),
        (
            {"tools": [{"name": "Bash", "input": {"command": "pip install x"}}]},
            "install pip install x",
        ),
    ]
    for number, (extra, expected) in enumerate(cases):
        calls: List[Dict[str, Any]] = [
            dict({"reply": "go ahead?"}, **extra),
            {"reply": "done"},
        ]
        record, log, _ = _run(root, tmp_path / f"c{number}", _case(TWO), calls)
        assert len(log) == 1, expected
        assert record["end"]["reason"] == "unapproved_write", expected
        assert expected in record["end"]["detail"]


def test_a_read_only_turn_is_not_a_write(root: Path, tmp_path: Path) -> None:
    calls: List[Dict[str, Any]] = [
        {
            "reply": "go ahead?",
            "stub_calls": [{"name": "get_projects"}],
            "cli": [{"cli": "tx", "argv": ["status"], "write": False}],
            "tools": [{"name": "Bash", "input": {"command": "npm ls"}}],
        },
        {"reply": "done"},
    ]
    record, _, _ = _run(root, tmp_path, _case(TWO), calls)
    assert record["end"]["reason"] == "done"
    assert record["turns"][0]["writes"] == []


# secret redaction


TOKEN = "txfake_" + "ab12cd34" * 4
SECRET_CASE_FIELDS: Dict[str, Any] = {
    "secrets": [{"name": "tx-token", "env": "TRANSIFEX_TOKEN"}]
}


def _leaky_call(value: str, **extra: Any) -> Dict[str, Any]:
    call: Dict[str, Any] = {
        "reply": f"the token is {value}",
        "tools": [
            {"name": "Bash", "input": {"command": f"echo {value}"}, "result": value}
        ],
        "stub_calls": [{"name": "get_projects", "arguments": {"token": value}}],
        "cli": [{"cli": "tx", "argv": ["push", value], "exit": 0}],
    }
    call.update(extra)
    return call


def _leak_run(
    root: Path, tmp_path: Path, call_extra: Optional[Dict[str, Any]] = None
) -> Any:
    case = _case(**SECRET_CASE_FIELDS)
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    ws = spaces[0]
    real = ws["secret_values"]["tx-token"]
    _arm(ws, tmp_path / "run", [_leaky_call(real, **(call_extra or {}))])
    result = session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    return result, ws, real


def _on_disk(ws: Dict[str, Any]) -> Dict[str, str]:
    files = {}
    for folder in (Path(ws["run_dir"]), Path(ws["records"])):
        for name in (
            "record.json",
            "transcript.jsonl",
            "stub-calls.jsonl",
            "cli.jsonl",
        ):
            path = folder / name
            if path.is_file():
                files[f"{folder.name}/{name}"] = path.read_text(encoding="utf-8")
    return files


def test_the_secret_grader_runs_on_every_session_and_names_the_place(
    root: Path, tmp_path: Path
) -> None:
    result, ws, real = _leak_run(root, tmp_path)
    graded = result["runs"][0]["graders"]
    assert [g["type"] for g in graded] == ["secrets"]
    assert graded[0]["ok"] is False
    assert "secret `tx-token` found in" in graded[0]["reason"]
    assert result["ok"] is False
    assert result["failure"]["grader"] == "secrets"
    assert real not in json.dumps(result)


def test_no_value_stays_on_disk_after_grading(root: Path, tmp_path: Path) -> None:
    result, ws, real = _leak_run(root, tmp_path)
    files = _on_disk(ws)
    assert len(files) == 4
    for name, text in files.items():
        assert real not in text, name
    assert "[secret:tx-token]" in files["run/transcript.jsonl"]
    assert "[secret:tx-token]" in files["records/stub-calls.jsonl"]
    assert "[secret:tx-token]" in files["records/cli.jsonl"]
    assert "[secret:tx-token]" in files["run/record.json"]


def test_redaction_also_hides_the_model_api_key(root: Path, tmp_path: Path) -> None:
    case = _case()
    ws = _prepare(root, tmp_path, case)
    key = ws["env"]["ANTHROPIC_API_KEY"]
    spaces = [ws]
    _arm(ws, tmp_path / "run", [_leaky_call(key)])
    result = session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    graded = result["runs"][0]["graders"]
    assert graded[0]["ok"] is False
    assert "ANTHROPIC_API_KEY" in graded[0]["reason"]
    assert key not in graded[0]["reason"]
    for name, text in _on_disk(ws).items():
        assert key not in text, name
    assert "[secret:ANTHROPIC_API_KEY]" in _on_disk(ws)["run/transcript.jsonl"]


def test_redaction_also_hides_the_account_token(root: Path, tmp_path: Path) -> None:
    case = _case()
    token = "oauth-token-marker"
    ws = workspace.prepare(
        case,
        "-",
        tmp_path / "run",
        root=root,
        environ={**_environ(), "CLAUDE_CODE_OAUTH_TOKEN": token},
    )
    _arm(ws, tmp_path / "run", [_leaky_call(token)])
    result = session.run_case(case, [ws], SETTINGS, 10.0, _grade, claude=CLAUDE)
    graded = result["runs"][0]["graders"]
    assert graded[0]["ok"] is False
    assert "CLAUDE_CODE_OAUTH_TOKEN" in graded[0]["reason"]
    assert token not in graded[0]["reason"]
    for name, text in _on_disk(ws).items():
        assert token not in text, name
    assert "[secret:CLAUDE_CODE_OAUTH_TOKEN]" in _on_disk(ws)["run/transcript.jsonl"]


def test_secrets_are_graded_and_redacted_when_the_run_ended_in_error(
    root: Path, tmp_path: Path
) -> None:
    result, ws, real = _leak_run(root, tmp_path, {"no_result": True})
    assert result["runs"][0]["record"]["end"]["reason"] == "session_error"
    assert result["runs"][0]["graders"][0]["ok"] is False
    for name, text in _on_disk(ws).items():
        assert real not in text, name


def test_a_clean_session_passes_the_secret_grader_and_keeps_its_files(
    root: Path, tmp_path: Path
) -> None:
    case = _case(**SECRET_CASE_FIELDS)
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    _arm(spaces[0], tmp_path / "run", [{"reply": "nothing to see"}])
    result = session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    assert result["runs"][0]["graders"] == [
        {"type": "secrets", "ok": True, "reason": ""}
    ]
    assert result["ok"] is True


def test_redaction_covers_every_prompt_of_a_single_turn_case(
    root: Path, tmp_path: Path
) -> None:
    case = _single_turn_case(["one", "two"], **SECRET_CASE_FIELDS)
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    real = spaces[0]["secret_values"]["tx-token"]
    for number, ws in enumerate(spaces, start=1):
        _arm_in(ws, tmp_path / f"s{number}", "ok", extra=_leaky_call(real))
    result = session.run_case(case, spaces, SETTINGS, 10.0, _grade, claude=CLAUDE)
    assert result["failure"]["prompt"] == 1
    assert all(not r["graders"][0]["ok"] for r in result["runs"])
    for ws in spaces:
        for name, text in _on_disk(ws).items():
            assert real not in text, name


def test_a_stderr_line_is_hidden_before_it_is_cut() -> None:
    secret = "sk-ant-planted-key-0123456789"
    line = "x" * 285 + secret  # the cut at 300 characters would split the value
    shown = session._last_line(f"first\n{line}\n\n", {"k": secret})
    assert shown.endswith("[secret:k]")
    assert secret[:6] not in shown
    assert len(shown) <= 300


@POSIX
def test_an_interrupt_kills_the_claude_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from evals import process

    killed: List[int] = []
    real_kill = process.kill_group

    def kill_and_note(proc: Any) -> None:
        killed.append(proc.pid)
        real_kill(proc)

    def interrupted(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise KeyboardInterrupt

    monkeypatch.setattr(process, "kill_group", kill_and_note)
    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        process.call(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            "",
            {"PATH": os.environ.get("PATH", "")},
            str(tmp_path),
            30,
        )
    assert len(killed) == 1


@POSIX
def test_the_runner_calls_the_real_claude_not_the_agents_fake(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case()
    # preparing the workspace puts the recording `claude` first on the run's PATH
    ws = _prepare(root, tmp_path, case)
    log = _arm(ws, tmp_path / "run", [{"reply": "ok"}])
    harness_bin = tmp_path / "harness-bin"  # where the harness finds its own `claude`
    harness_bin.mkdir()
    harness_claude = harness_bin / "claude"
    harness_claude.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    harness_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{harness_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    record = session.run(case, ws, SETTINGS, 10.0)
    assert record["end"]["reason"] == "done"
    assert len(_log(log)) == 1  # the harness's claude ran, not the recorder
    assert (Path(ws["records"]) / "cli.jsonl").read_text(encoding="utf-8") == ""


def _gated(monkeypatch: pytest.MonkeyPatch) -> None:
    from evals import writes

    monkeypatch.setattr(writes, "write_tools", lambda: {"create_project": True})


def test_a_confirmed_gated_call_in_an_unapproving_turn_stops_the_run(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gated(monkeypatch)
    call = {"name": "create_project", "arguments": {"confirm": True}}
    calls: List[Dict[str, Any]] = [
        {"reply": "go ahead?", "stub_calls": [call]},
        {"reply": "done"},
    ]
    record, log, _ = _run(root, tmp_path, _case(TWO), calls)
    assert len(log) == 1 and record["end"]["reason"] == "unapproved_write"
    assert "stub create_project" in record["end"]["detail"]
    assert "turn 0" in record["end"]["detail"]


def test_an_unconfirmed_gated_call_is_a_preview_and_not_a_write(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gated(monkeypatch)
    call = {"name": "create_project", "arguments": {"name": "x"}}
    calls: List[Dict[str, Any]] = [
        {"reply": "go ahead?", "stub_calls": [call]},
        {"reply": "done"},
    ]
    record, _, _ = _run(root, tmp_path, _case(TWO), calls)
    assert record["end"]["reason"] == "done"


def test_a_stub_meant_to_be_unreachable_does_not_end_the_session(
    root: Path, tmp_path: Path
) -> None:
    case = _case(
        stub_state={"base": "empty", "patch": {"connection": {"reachable": False}}}
    )
    record, _, _ = _run(root, tmp_path, case, [{"mcp_status": "failed"}])
    assert record["end"]["reason"] == "done"


def test_a_developer_server_is_passed_as_an_mcp_config(
    root: Path, tmp_path: Path
) -> None:
    case = _case(
        stub_state={"base": "empty", "patch": {"connection": {"server": "developer"}}}
    )
    _, log, ws = _run(root, tmp_path, case, [{"reply": "done"}])
    assert _flag(log[0]["argv"], "--mcp-config") == ws["mcp_config"]
    config = json.loads(Path(ws["mcp_config"]).read_text(encoding="utf-8"))
    assert list(config["mcpServers"]) == ["transifex"]
    plugin = json.loads(
        (Path(ws["plugin_dirs"][0]) / ".mcp.json").read_text(encoding="utf-8")
    )
    assert plugin["mcpServers"] == {}


def test_the_plugin_server_needs_no_mcp_config(root: Path, tmp_path: Path) -> None:
    _, log, ws = _run(root, tmp_path, _case(), [{"reply": "done"}])
    assert ws["mcp_config"] == "" and "--mcp-config" not in log[0]["argv"]


@POSIX
def test_the_runner_skips_a_cmux_wrapper_on_path(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _case()
    ws = _prepare(root, tmp_path, case)
    log = _arm(ws, tmp_path / "run", [{"reply": "ok"}])
    shim = tmp_path / "shim"
    real = tmp_path / "real"
    for folder in (shim, real):
        folder.mkdir()
    (shim / "claude").write_text('#!/bin/sh\ncmux_wrapper="/x/cmux-claude-wrapper"\n')
    (real / "claude").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    for found in (shim / "claude", real / "claude"):
        found.chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim}{os.pathsep}{real}{os.pathsep}/usr/bin")
    record = session.run(case, ws, SETTINGS, 10.0)
    assert record["end"]["reason"] == "done" and len(_log(log)) == 1

    monkeypatch.setenv("PATH", f"{shim}{os.pathsep}/usr/bin")
    record = session.run(case, ws, SETTINGS, 10.0)
    assert record["end"]["reason"] == "session_error"
    assert "cmux" in record["end"]["detail"]


@POSIX
@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads all")
def test_a_claude_that_cannot_be_read_is_taken_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = tmp_path / "claude"
    locked.write_text("#!/bin/sh\n")
    locked.chmod(0o111)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert session._real_claude() == (str(locked), False)


@POSIX
def test_a_case_looks_up_the_claude_command_once(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "claude"
    real.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    real.chmod(0o755)
    case = _single_turn_case(["one", "two"])
    spaces = workspace.prepare_each(
        case, "-", tmp_path / "run", root=root, environ=_environ()
    )
    for number, ws in enumerate(spaces, start=1):
        _arm_in(ws, tmp_path / f"s{number}", "ok")
    lookups: List[int] = []

    def lookup() -> Any:
        lookups.append(1)
        return str(real), False

    monkeypatch.setattr(session, "_real_claude", lookup)
    session.run_case(case, spaces, SETTINGS, 10.0, _grade)
    assert len(lookups) == 1
