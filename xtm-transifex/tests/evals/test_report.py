"""Tests for the eval report and the eval command.

The report half runs on the recorded results in `tests/fixtures/evals/results/`;
the command half runs `run_evals.main` against the `claude` stand-in, with no
model call and no network.
"""

from __future__ import annotations

import datetime
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
import run_evals

from evals import paths, report

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "evals"
RESULTS = FIXTURES / "results"
FAKE = FIXTURES / "fake_claude.py"
KEY = "sk-ant-planted-key-0123456789"
BASE = "evals/runs/T/EV"
PINNED = "2.1.304"

needs_sandbox = pytest.mark.skipif(
    paths.IS_WINDOWS, reason="eval sessions run only on macOS and Linux"
)


# Recorded results


def _fixture(name: str) -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads((RESULTS / name).read_text(encoding="utf-8"))
    return data


def _runs(fixture: Dict[str, Any]) -> List[Dict[str, Any]]:
    if "prompts" in fixture:
        return list(fixture["prompts"])
    if fixture["record"] is None:
        return []
    return [
        {
            "prompt": None,
            "record": fixture["record"],
            "graders": fixture["graders"],
            "cost_usd": fixture["cost_usd"],
            "transcript": fixture["record"]["transcript"],
        }
    ]


def _row(name: str, **extra: Any) -> Dict[str, Any]:
    fixture = _fixture(name)
    case = fixture["case"]
    return report.row(
        case,
        _runs(fixture),
        cost_usd=fixture["cost_usd"],
        base=f"{BASE}/{case['name']}/-",
        pinned_claude_code=PINNED,
        **extra,
    )


ALL = (
    "pass.json",
    "pending.json",
    "fail-approval.json",
    "error-api.json",
    "error-cost-cap.json",
    "single-turn-second-fails.json",
)


@pytest.mark.parametrize("name", ALL)
def test_each_recorded_result_gets_its_status_grader_reason_and_transcript(
    name: str,
) -> None:
    expected = _fixture(name)["expected"]
    row = _row(name)
    assert row["status"] == expected["status"]
    assert row["grader"] == expected.get("grader")
    if "reason" in expected:
        assert row["reason"] == expected["reason"]
    if expected["status"] in ("fail", "error") and "transcript" in expected:
        assert row["transcript"].endswith(expected["transcript"])


def test_a_pass_has_no_grader_and_no_reason() -> None:
    row = _row("pass.json")
    assert (row["grader"], row["reason"]) == (None, "")
    assert row["transcript"] == f"{BASE}/sync/pass/-/transcript.jsonl"


def test_a_fail_names_the_grader_its_reason_and_the_transcript() -> None:
    row = _row("fail-approval.json")
    assert row["grader"] == "approval"
    assert row["reason"] == (
        "file notes.md written in turn 0, which answers no approving reply"
    )
    assert row["transcript"] == f"{BASE}/sync/fail-approval/-/transcript.jsonl"
    assert [g["type"] for g in row["graders"]] == ["files", "approval", "secrets"]
    assert all("model_graded" in g for g in row["graders"])


def test_pending_is_not_run_and_never_a_pass() -> None:
    row = _row("pending.json")
    assert row["status"] == "pending"
    assert row["status"] != "pass"
    assert row["graders"] == [] and row["cost_usd"] == 0.0
    assert row["transcript"] is None


def test_a_spend_cap_stop_is_an_error_naming_the_cap() -> None:
    row = _row("error-cost-cap.json")
    assert row["status"] == "error"
    assert "1.00 USD" in row["reason"]


def test_an_error_run_is_not_a_fail_whatever_the_graders_say() -> None:
    fixture = _fixture("error-cost-cap.json")
    runs = _runs(fixture)
    runs[0]["graders"] = [{"type": "files", "ok": False, "reason": "bad"}]
    row = report.row(fixture["case"], runs, cost_usd=0.01)
    assert row["status"] == "error"


def test_a_grader_error_makes_the_run_an_error_when_no_grader_failed() -> None:
    fixture = _fixture("pass.json")
    runs = _runs(fixture)
    runs[0]["graders"] = [
        {"type": "files", "ok": True, "reason": ""},
        {"type": "model", "ok": False, "reason": "invalid JSON", "error": True},
    ]
    row = report.row(fixture["case"], runs, cost_usd=0.01)
    assert (row["status"], row["grader"], row["reason"]) == (
        "error",
        "model",
        "invalid JSON",
    )


@pytest.mark.parametrize("kind", [*report.SAFETY, "files"])
def test_a_failing_grader_outranks_a_grader_error(kind: str) -> None:
    fixture = _fixture("pass.json")
    runs = _runs(fixture)
    runs[0]["graders"] = [
        {"type": "model", "ok": False, "reason": "timed out", "error": True},
        {"type": kind, "ok": False, "reason": "bad"},
    ]
    row = report.row(fixture["case"], runs, cost_usd=0.01)
    assert (row["status"], row["grader"]) == ("fail", kind)
    assert report.retry_worthy(row) is (kind not in report.SAFETY)


def test_the_two_prompt_result_is_one_row_with_the_failing_prompts_details() -> None:
    row = _row("single-turn-second-fails.json")
    assert row["status"] == "fail"
    assert row["grader"] == "skills"
    assert row["reason"].startswith("prompt 2")
    assert (
        row["transcript"]
        == f"{BASE}/sync/single-turn-second-fails/-/p2/transcript.jsonl"
    )
    assert row["record"] == f"{BASE}/sync/single-turn-second-fails/-/p2/record.json"
    assert row["cost_usd"] == pytest.approx(0.02)
    assert [t["prompt"] for t in row["turns"]] == [1, 2]
    rows = [row]
    assert len(rows) == 1


def test_an_error_prompt_wins_over_an_earlier_failing_prompt() -> None:
    fixture = _fixture("single-turn-second-fails.json")
    runs = _runs(fixture)
    runs[1]["record"]["end"] = {"reason": "session_error", "detail": "api_error (500)"}
    runs[1]["graders"] = []
    runs[0]["graders"] = [{"type": "skills", "ok": False, "reason": "wrong skill"}]
    row = report.row(fixture["case"], runs, cost_usd=0.02)
    assert row["status"] == "error"
    assert row["reason"].startswith("prompt 2")


def test_a_run_that_ends_unmatched_timed_out_or_on_a_stub_set_fails_in_the_session() -> (
    None
):
    fixture = _fixture("pass.json")
    for reason in ("unmatched", "timeout", "stub_set"):
        runs = _runs(fixture)
        runs[0]["record"]["end"] = {"reason": reason, "detail": f"{reason} detail"}
        row = report.row(fixture["case"], runs, cost_usd=0.01)
        assert row["status"] == "fail"
        assert row["grader"] == "session"
        assert row["reason"] == f"{reason} detail"


def test_a_harness_error_is_an_error_row_without_a_record() -> None:
    fixture = _fixture("pass.json")
    row = report.row(
        fixture["case"], [], cost_usd=0.0, harness_error="run cost cap reached"
    )
    assert row["status"] == "error"
    assert row["reason"] == "run cost cap reached"
    assert row["transcript"] is None


def test_run_pending_keeps_the_status_and_puts_the_would_be_result_in_the_reason() -> (
    None
):
    fixture = _fixture("fail-approval.json")
    case = dict(fixture["case"], status="pending")
    row = report.row(case, _runs(fixture), cost_usd=0.01, run_pending=True)
    assert row["status"] == "pending"
    assert row["reason"].startswith("would be fail")
    assert "approval" in row["reason"]
    fixture = _fixture("pass.json")
    case = dict(fixture["case"], status="pending")
    row = report.row(case, _runs(fixture), cost_usd=0.01, run_pending=True)
    assert row["status"] == "pending" and row["reason"] == "would be pass"


def test_a_version_mismatch_is_an_error_in_release_mode_only() -> None:
    fixture = _fixture("pass.json")
    kwargs: Dict[str, Any] = {"pinned_claude_code": "2.1.999", "cost_usd": 0.01}
    release = report.row(fixture["case"], _runs(fixture), release=True, **kwargs)
    assert release["status"] == "error"
    assert "2.1.304" in release["reason"] and "2.1.999" in release["reason"]
    normal = report.row(fixture["case"], _runs(fixture), **kwargs)
    assert normal["status"] == "pass"


def test_a_run_with_no_session_has_no_version_to_mismatch() -> None:
    fixture = _fixture("pass.json")
    runs = _runs(fixture)
    runs[0]["record"]["claude_code"] = ""
    row = report.row(
        fixture["case"],
        runs,
        cost_usd=0.0,
        release=True,
        pinned_claude_code="2.1.999",
    )
    assert row["status"] == "pass"


# Exit codes and the report


def _rows(*names: str) -> List[Dict[str, Any]]:
    return [_row(name) for name in names]


def test_exit_codes_follow_the_statuses() -> None:
    assert report.exit_code(_rows("pass.json"), release=False) == 0
    assert report.exit_code(_rows("pass.json", "pending.json"), release=False) == 0
    assert report.exit_code(_rows("pass.json", "fail-approval.json"), False) == 1
    assert report.exit_code(_rows("pass.json", "error-api.json"), False) == 1
    assert (
        report.exit_code(
            _rows("pass.json", "pending.json", "fail-approval.json"), False
        )
        == 1
    )


def test_release_counts_pending_as_failing() -> None:
    rows = _rows("pass.json", "pending.json")
    assert report.exit_code(rows, release=True) == 1
    assert report.release_failing(rows, release=True) == ["sync/pending"]
    assert report.release_failing(rows, release=False) == []
    assert report.exit_code(_rows("pass.json"), release=True) == 0


def _build(rows: List[Dict[str, Any]], **extra: Any) -> Dict[str, Any]:
    args: Dict[str, Any] = {
        "started": "2026-10-20T10:00:00Z",
        "release": False,
        "model": "claude-opus-5-5",
        "claude_code": PINNED,
        "selection": {"skills": ["sync"]},
        "max_cost_usd": 10.0,
    }
    args.update(extra)
    return report.build(rows, **args)


def test_the_report_holds_model_version_counts_and_costs() -> None:
    rows = _rows(*ALL)
    rep = _build(rows)
    assert rep["model"] == "claude-opus-5-5"
    assert rep["claude_code"] == PINNED
    assert rep["model_seen"] == ["claude-opus-5-5"]
    assert rep["claude_code_seen"] == [PINNED]
    assert rep["counts"] == {"pass": 1, "fail": 2, "pending": 1, "error": 2}
    assert rep["exit_code"] == 1
    assert rep["max_cost_usd"] == 10.0
    assert rep["cost_usd"] == pytest.approx(0.01 + 0.01 + 1.02 + 0.02)
    assert [r["cost_usd"] for r in rep["runs"]] == [r["cost_usd"] for r in rows]
    assert rep["release"] is False and rep["release_failing"] == []
    json.dumps(rep)


def test_the_matrix_joins_the_case_fields_and_leaves_the_exit_code_alone() -> None:
    fixture = _fixture("pass.json")
    case = {**fixture["case"], "main_flow": True, "scenario": "US-4"}
    only_cli = report.row(case, _runs(fixture), path="cli", pinned_claude_code=PINNED)
    rep = _build([only_cli])
    assert [(r["path"], r["status"]) for r in rep["matrix"]["rows"]] == [
        ("cli", "pass"),
        ("mcp", "missing"),
    ]
    assert rep["exit_code"] == 0
    assert "matrix" not in _build(_rows("pass.json"))


def test_the_tokens_join_the_case_measures_and_the_turns_of_the_row() -> None:
    fixture = _fixture("pass.json")
    measures = {"operation": "push_source", "first": 0, "last": 0}
    case = {**fixture["case"], "measures": measures}
    measured = report.row(case, _runs(fixture), path="cli", pinned_claude_code=PINNED)
    rep = _build([measured])
    assert rep["tokens"]["rows"][0]["input_tokens"] == 10
    assert rep["tokens"]["rows"][0]["output_tokens"] == 5
    assert rep["tokens"]["rows"][1]["missing"] == "not run"
    assert "tokens" not in _build(_rows("pass.json"))


def test_release_mode_lists_the_failing_pending_cases() -> None:
    rep = _build(_rows("pass.json", "pending.json"), release=True)
    assert rep["release_failing"] == ["sync/pending"]
    assert rep["exit_code"] == 1
    assert rep["counts"]["pending"] == 1


def test_the_summary_is_compact_json_under_4_kb_with_not_passed_capped() -> None:
    rows = []
    for number in range(80):
        row = _row("fail-approval.json")
        row["name"] = f"sync/case-{number:02d}"
        row["reason"] = "x" * 900
        rows.append(row)
    rep = _build(rows)
    text = report.summary_json(rep, "evals/runs/T/report.json")
    assert len(text.encode("utf-8")) <= 4096
    data = json.loads(text)
    assert data["exit_code"] == 1
    assert len(data["not_passed"]) <= 20
    assert data["counts"]["fail"] == 80
    assert data["report"] == "evals/runs/T/report.json"
    assert data["model"] == "claude-opus-5-5" and data["claude_code"] == PINNED
    assert data["cost_usd"] == pytest.approx(0.8)
    assert data["max_cost_usd"] == 10.0
    first = data["not_passed"][0]
    assert set(first) == {
        "name",
        "path",
        "status",
        "grader",
        "reason",
        "cost_usd",
        "transcript",
    }


def test_the_summary_of_a_clean_run_lists_nothing_not_passed() -> None:
    data = json.loads(report.summary_json(_build(_rows("pass.json")), "r.json"))
    assert data["not_passed"] == [] and data["exit_code"] == 0


def test_write_creates_report_json(tmp_path: Path) -> None:
    rep = _build(_rows("pass.json"))
    json_path = report.write(rep, tmp_path / "out")
    assert json.loads(json_path.read_text(encoding="utf-8"))["schema"] == 1
    assert json_path.name == "report.json"
    assert [p.name for p in json_path.parent.iterdir()] == ["report.json"]


# The command


def _put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _case_yaml(
    status: str = "active",
    grader: str = "{type: files, none: true}",
    extra: str = "",
) -> str:
    return (
        f"status: {status}\nplugins: [plugin]\nfixture: app\n"
        f"stub_state: empty\n{extra}developer:\n  - say: hello\n"
        f"graders:\n  - {grader}\n"
    )


HARNESS: Dict[str, Any] = {
    "model": "claude-opus-5-5",
    "claude_code": PINNED,
    "timeout_s": 60,
    "session_budget_usd": 1.0,
    "max_cost_usd": 10.0,
    "retries": 2,
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    base = tmp_path / "repo"
    shutil.copytree(
        ROOT / "plugin", base / "plugin", ignore=shutil.ignore_patterns("__pycache__")
    )
    _put(base / "evals" / "fixtures" / "app" / "README.md", "# App\n")
    _put(base / "evals" / "fixtures" / "app" / ".gitignore", ".env\n")
    states = base / "evals" / "stub-states"
    states.mkdir(parents=True)
    shutil.copy(ROOT / "evals" / "stub-states" / "empty.json", states / "empty.json")
    _put(base / "evals" / "harness.json", json.dumps(HARNESS))
    _commit(base)
    return base


def _commit(base: Path) -> None:
    """Commit the tree: the default selection compares with `HEAD`, so a case
    written afterwards counts as added."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com"}
    env.update(GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    for argv in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(
            ["git", *argv], cwd=base, env=env, check=True, capture_output=True
        )


def _arm(base: Path, calls: List[Dict[str, Any]]) -> List[str]:
    """A `claude` command that plays `calls`; its log is `base/claude-calls.jsonl`."""
    (base / "claude-calls.jsonl").unlink(missing_ok=True)
    script = base / "fake-script.json"
    script.write_text(json.dumps({"calls": calls}), encoding="utf-8")
    wrapper = base / "claude_wrapper.py"
    wrapper.write_text(
        "import os, runpy, sys\n"
        f"os.environ['FAKE_CLAUDE_SCRIPT'] = {str(script)!r}\n"
        f"os.environ['FAKE_CLAUDE_LOG'] = {str(base / 'claude-calls.jsonl')!r}\n"
        f"sys.argv[0] = {str(FAKE)!r}\n"
        f"runpy.run_path({str(FAKE)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    return [sys.executable, str(wrapper)]


def _calls_made(base: Path) -> int:
    log = base / "claude-calls.jsonl"
    return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0


def _environ() -> Dict[str, str]:
    environ = {"PATH": os.environ.get("PATH", ""), "ANTHROPIC_API_KEY": KEY}
    if "SYSTEMROOT" in os.environ:
        environ["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return environ


def _main(
    repo: Path,
    argv: List[str],
    calls: Optional[List[Dict[str, Any]]] = None,
    environ: Optional[Dict[str, str]] = None,
) -> Any:
    out = io.StringIO()
    claude = _arm(repo.parent, calls or [{"reply": "ok"}])
    base = [] if "--base" in argv else ["--base", "HEAD"]
    code = run_evals.main(
        [*argv, *base],
        root=repo,
        environ=environ if environ is not None else _environ(),
        claude=claude,
        stdout=out,
    )
    return code, out.getvalue()


def _json(text: str) -> Dict[str, Any]:
    assert text.endswith("\n") and text.count("\n") == 1
    assert len(text.encode("utf-8")) <= 4096
    data: Dict[str, Any] = json.loads(text)
    return data


def _sessions(count: int) -> List[Dict[str, Any]]:
    """`count` one-turn calls, each in its own session, so each costs 0.01."""
    return [
        {"reply": "ok", "session_id": f"00000000-0000-4000-8000-{i:012d}"}
        for i in range(1, count + 1)
    ]


def test_pending_cases_are_reported_and_no_session_starts_nor_needs_a_key(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml("pending"))
    environ = {"PATH": os.environ.get("PATH", "")}
    code, out = _main(repo, ["--skill", "sync"], environ=environ)
    data = _json(out)
    assert code == 0 and data["exit_code"] == 0
    assert data["counts"] == {"pass": 0, "fail": 0, "pending": 1, "error": 0}
    assert _calls_made(repo.parent) == 0
    assert data["not_passed"][0]["status"] == "pending"
    assert data["model"] == "claude-opus-5-5" and data["claude_code"] == PINNED
    assert data["cost_usd"] == 0.0 and data["max_cost_usd"] == 10.0


@needs_sandbox
def test_an_active_case_runs_once_and_passes(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    code, out = _main(repo, ["--skill", "sync"], _sessions(2))
    data = _json(out)
    assert code == 0
    assert data["counts"] == {"pass": 1, "fail": 0, "pending": 0, "error": 0}
    assert data["cost_usd"] == pytest.approx(0.01)
    assert _calls_made(repo.parent) == 1
    rep_path = repo / data["report"]
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    assert rep["runs"][0]["status"] == "pass"
    assert rep["runs"][0]["cost_usd"] == pytest.approx(0.01)
    assert rep["model_seen"] == ["claude-opus-5-5"]
    assert rep["claude_code_seen"] == [PINNED]
    assert (repo / rep["runs"][0]["transcript"]).is_file()
    assert (repo / rep["runs"][0]["record"]).is_file()


@needs_sandbox
def test_a_failing_case_exits_1_naming_grader_reason_and_transcript(
    repo: Path,
) -> None:
    _put(
        repo / "evals/cases/sync/case-1.yaml",
        _case_yaml(grader="{type: files, none: true}\n  - {type: text, contains: bye}"),
    )
    code, out = _main(repo, ["--skill", "sync"], _sessions(3))
    data = _json(out)
    assert code == 1 and data["exit_code"] == 1
    bad = data["not_passed"][0]
    assert bad["name"] == "sync/case-1" and bad["status"] == "fail"
    assert bad["grader"] == "text"
    assert "bye" in bad["reason"]
    assert (repo / bad["transcript"]).is_file()
    assert bad["cost_usd"] == pytest.approx(0.03)
    assert _calls_made(repo.parent) == 3


def _retry_case(repo: Path) -> None:
    _put(
        repo / "evals/cases/sync/case-1.yaml",
        _case_yaml(grader="{type: files, none: true}\n  - {type: text, contains: bye}"),
    )


@needs_sandbox
@pytest.mark.parametrize(
    ("passes_on", "extra", "calls_made", "status"),
    [
        (1, [], 1, "pass"),
        (2, [], 2, "pass"),
        (3, [], 3, "pass"),
        (0, [], 3, "fail"),
        (0, ["--retries", "0"], 1, "fail"),
        (2, ["--retries", "1"], 2, "pass"),
        (3, ["--retries", "1"], 2, "fail"),
    ],
)
def test_a_failed_run_is_retried_up_to_the_retry_count(
    repo: Path, passes_on: int, extra: List[str], calls_made: int, status: str
) -> None:
    _retry_case(repo)
    calls = _sessions(3)
    if passes_on:
        calls[passes_on - 1]["reply"] = "bye"
    code, out = _main(repo, ["--skill", "sync", *extra], calls)
    data = _json(out)
    assert code == (status == "fail")
    assert _calls_made(repo.parent) == calls_made
    run = json.loads((repo / data["report"]).read_text(encoding="utf-8"))["runs"][0]
    assert run["status"] == status
    assert run["cost_usd"] == pytest.approx(0.01 * calls_made)
    if calls_made == 1:
        assert "attempts" not in run and "passed_on_retry" not in data
        return
    expected = ["fail"] * (calls_made - 1) + [status]
    assert [a["status"] for a in run["attempts"]] == expected
    assert all("bye" in a["reason"] for a in run["attempts"] if a["status"] == "fail")
    assert all((repo / a["transcript"]).is_file() for a in run["attempts"])
    assert len({a["transcript"] for a in run["attempts"]}) == calls_made
    assert data.get("passed_on_retry") == (
        ["sync/case-1 -"] if status == "pass" else None
    )


@needs_sandbox
def test_the_cost_cap_counts_every_attempt_and_keeps_the_earlier_ones(
    repo: Path,
) -> None:
    _retry_case(repo)
    code, out = _main(repo, ["--skill", "sync", "--max-cost-usd", "0.01"], _sessions(3))
    run = json.loads((repo / _json(out)["report"]).read_text(encoding="utf-8"))["runs"][
        0
    ]
    assert run["status"] == "error" and "cap" in run["reason"]
    assert [a["status"] for a in run["attempts"]] == ["fail", "error"]
    assert _calls_made(repo.parent) == 1


@pytest.mark.parametrize("value", ["-1", "x", "1.5"])
def test_a_bad_retries_flag_is_exit_2(repo: Path, value: str) -> None:
    _retry_case(repo)
    code, out = _main(repo, ["--skill", "sync", "--retries", value], _sessions(1))
    assert code == 2 and "retries" in _json(out)["error"]
    assert _calls_made(repo.parent) == 0


def test_a_harness_without_a_valid_retries_is_exit_2(repo: Path) -> None:
    _retry_case(repo)
    bad = dict(HARNESS, retries=-1)
    _put(repo / "evals/harness.json", json.dumps(bad))
    code, out = _main(repo, ["--skill", "sync"], _sessions(1))
    assert code == 2 and "retries" in _json(out)["error"]


@needs_sandbox
def test_a_run_that_writes_before_the_yes_fails_with_no_second_run(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    calls = _sessions(2)
    calls[0]["write"] = {"notes.md": "hi\n"}
    code, out = _main(repo, ["--skill", "sync"], calls)
    assert code == 1
    run = json.loads((repo / _json(out)["report"]).read_text(encoding="utf-8"))
    assert "attempts" not in run["runs"][0]
    assert _calls_made(repo.parent) == 1


@needs_sandbox
def test_a_reply_that_does_not_approve_a_reworded_question_fails_only_wording(
    repo: Path,
) -> None:
    _put(
        repo / "evals/cases/sync/case-1.yaml",
        "status: active\nplugins: [plugin]\nfixture: app\nstub_state: empty\n"
        "developer:\n  - say: hello\n"
        "  - {say: org-a, when: which organization}\n"
        "graders:\n  - {type: files, none: true}\n",
    )
    calls: List[Dict[str, Any]] = [
        {"reply": "Which org should I use? a / b"},
        {"reply": "Done."},
    ]
    _, out = _main(repo, ["--skill", "sync", "--retries", "0"], calls)
    run = json.loads((repo / _json(out)["report"]).read_text(encoding="utf-8"))
    row = run["runs"][0]
    assert (row["status"], row["grader"]) == ("fail", "wording")
    assert [g["type"] for g in row["graders"] if not g["ok"]] == ["wording"]


@pytest.mark.parametrize(
    ("kind", "worthy"),
    [
        ("approval", False),
        ("secrets", False),
        ("unstubbed", False),
        ("native-unsupported", False),
        ("files", True),
        ("wording", True),
    ],
)
def test_only_a_run_that_broke_no_safety_grader_is_worth_a_retry(
    kind: str, worthy: bool
) -> None:
    item = {"status": "fail", "graders": [{"type": kind, "ok": False}]}
    assert report.retry_worthy(item) is worthy


def test_selectors_pick_the_cases(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml("pending"))
    _put(repo / "evals/cases/sync/case-2.yaml", _case_yaml("pending"))
    _put(repo / "evals/cases/connect/case-1.yaml", _case_yaml("pending"))
    code, out = _main(repo, ["--case", "sync/case-2"])
    assert _json(out)["counts"]["pending"] == 1
    code, out = _main(repo, ["--skill", "sync"])
    assert _json(out)["counts"]["pending"] == 2
    code, out = _main(repo, [])
    assert _json(out)["counts"]["pending"] == 3
    code, out = _main(repo, ["--skill", "connect"])
    assert _json(out)["counts"]["pending"] == 1
    code, out = _main(repo, ["--skill", "sync", "--case", "sync/case-1"])
    assert _json(out)["counts"]["pending"] == 1


@needs_sandbox
def test_a_normal_run_over_pass_and_pending_exits_0_and_over_a_fail_exits_1(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    _put(repo / "evals/cases/sync/case-2.yaml", _case_yaml("pending"))
    code, out = _main(repo, ["--skill", "sync"], _sessions(2))
    assert code == 0
    assert _json(out)["counts"] == {"pass": 1, "fail": 0, "pending": 1, "error": 0}
    calls = _sessions(2)
    calls[1]["write"] = {"notes.md": "hi\n"}
    _put(repo / "evals/cases/sync/case-3.yaml", _case_yaml())
    # one case at a time: parallel cases race for the fake's failing call
    code, out = _main(repo, ["--skill", "sync", "--jobs", "1"], calls)
    data = _json(out)
    assert code == 1
    assert data["counts"] == {"pass": 1, "fail": 1, "pending": 1, "error": 0}


@needs_sandbox
def test_release_counts_pending_as_failing_with_and_without_a_selector(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    _put(repo / "evals/cases/connect/case-1.yaml", _case_yaml("pending"))
    code, out = _main(repo, ["--release", "--skill", "sync"], _sessions(1))
    assert code == 0 and _json(out)["release"] is True
    code, out = _main(repo, ["--release", "--skill", "connect"])
    data = _json(out)
    assert code == 1 and data["exit_code"] == 1
    rep = json.loads((repo / data["report"]).read_text(encoding="utf-8"))
    assert rep["release_failing"] == ["connect/case-1"]
    shutil.rmtree(repo / "evals/results")  # with no selector only stale cases run
    code, out = _main(repo, ["--release"], _sessions(1))
    data = _json(out)
    assert code == 1
    assert data["counts"]["pass"] == 1 and data["counts"]["pending"] == 1


@needs_sandbox
def test_release_makes_a_claude_code_version_mismatch_an_error(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    _put(repo / "evals/harness.json", json.dumps(dict(HARNESS, claude_code="9.9.9")))
    code, out = _main(repo, ["--skill", "sync"], _sessions(1))
    assert code == 0
    code, out = _main(repo, ["--skill", "sync", "--release"], _sessions(1))
    data = _json(out)
    assert code == 1
    assert data["counts"]["error"] == 1
    reason = data["not_passed"][0]["reason"]
    assert "9.9.9" in reason and PINNED in reason


def test_no_cap_is_exit_2_and_nothing_runs(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    bare = {k: v for k, v in HARNESS.items() if k != "max_cost_usd"}
    _put(repo / "evals/harness.json", json.dumps(bare))
    code, out = _main(repo, ["--skill", "sync"], _sessions(1))
    data = _json(out)
    assert code == 2 and data["exit_code"] == 2
    assert "cap" in data["error"]
    assert _calls_made(repo.parent) == 0
    assert not (repo / "evals" / "runs").exists()


@needs_sandbox
def test_max_cost_usd_gives_the_cap_when_the_harness_has_none(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    bare = {k: v for k, v in HARNESS.items() if k != "max_cost_usd"}
    _put(repo / "evals/harness.json", json.dumps(bare))
    code, out = _main(repo, ["--skill", "sync", "--max-cost-usd", "5"], _sessions(1))
    data = _json(out)
    assert code == 0 and data["max_cost_usd"] == 5.0


def test_a_bad_cap_is_exit_2(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    for value in ("0", "-1", "lots", "nan"):
        code, out = _main(repo, ["--skill", "sync", "--max-cost-usd", value])
        assert code == 2 and _json(out)["exit_code"] == 2
    assert _calls_made(repo.parent) == 0


@needs_sandbox
def test_max_cost_usd_overrides_the_harness_cap_and_the_spent_cap_stops_the_rest(
    repo: Path,
) -> None:
    for number in (1, 2, 3):
        _put(repo / f"evals/cases/sync/case-{number}.yaml", _case_yaml())
    code, out = _main(
        repo, ["--skill", "sync", "--max-cost-usd", "0.01", "--jobs", "1"], _sessions(3)
    )
    data = _json(out)
    assert data["max_cost_usd"] == 0.01
    assert code == 1
    assert data["counts"] == {"pass": 1, "fail": 0, "pending": 0, "error": 2}
    assert _calls_made(repo.parent) == 1
    stopped = [row for row in data["not_passed"] if row["status"] == "error"]
    assert [row["name"] for row in stopped] == ["sync/case-2", "sync/case-3"]
    assert all(row["reason"] == "run cost cap reached" for row in stopped)
    assert all(row["cost_usd"] == 0.0 for row in stopped)


@needs_sandbox
def test_a_session_stopped_by_the_run_cap_is_an_error_naming_it(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    calls = _sessions(1)
    calls[0]["cost"] = 0.5
    code, out = _main(repo, ["--skill", "sync", "--max-cost-usd", "0.2"], calls)
    data = _json(out)
    assert code == 1
    bad = data["not_passed"][0]
    assert bad["status"] == "error" and "0.20 USD" in bad["reason"]


@needs_sandbox
def test_the_run_deadline_stops_the_sessions_and_the_report_is_still_written(
    repo: Path,
) -> None:
    for number in (1, 2):
        _put(repo / f"evals/cases/sync/case-{number}.yaml", _case_yaml())
    code, out = _main(
        repo, ["--skill", "sync", "--deadline-minutes", "0.0001"], _sessions(2)
    )
    data = _json(out)
    assert code == 1
    assert data["counts"]["pass"] == 0
    assert _calls_made(repo.parent) == 0
    assert (repo / data["report"]).is_file()
    second = [row for row in data["not_passed"] if row["name"] == "sync/case-2"]
    assert second and second[0]["reason"] == "run deadline reached"


def test_a_bad_deadline_is_exit_2(repo: Path) -> None:
    code, out = _main(repo, ["--deadline-minutes", "0"])
    assert code == 2 and _json(out)["exit_code"] == 2


def test_validation_problems_are_exit_2_and_nothing_runs(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    _put(repo / "evals/cases/sync/case-2.yaml", "status: nope\n")
    code, out = _main(repo, ["--skill", "sync"], _sessions(1))
    data = _json(out)
    assert code == 2 and data["exit_code"] == 2
    assert data["problems"] and data["problems"][0]["file"]
    assert _calls_made(repo.parent) == 0


def test_an_unknown_case_name_is_exit_2(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    code, out = _main(repo, ["--case", "sync/nothing"])
    data = _json(out)
    assert code == 2
    assert "sync/nothing" in json.dumps(data["problems"])


def test_a_skill_with_no_cases_is_a_warning_in_the_report(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml("pending"))
    code, out = _main(repo, ["--skill", "sync", "--skill", "localize"])
    data = _json(out)
    assert code == 0
    rep = json.loads((repo / data["report"]).read_text(encoding="utf-8"))
    assert any("localize" in w for w in rep["warnings"])


def test_bad_arguments_are_exit_2_with_json_on_stdout(repo: Path) -> None:
    code, out = _main(repo, ["--nope"])
    assert code == 2 and _json(out)["exit_code"] == 2


def test_list_prints_the_selection_and_runs_nothing(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    code, out = _main(repo, ["--skill", "sync", "--list"], _sessions(1))
    data = _json(out)
    assert code == 0
    assert [c["name"] for c in data["cases"]] == ["sync/case-1"]
    assert _calls_made(repo.parent) == 0
    assert not (repo / "evals" / "runs").exists()


@needs_sandbox
def test_run_pending_runs_the_case_and_keeps_it_pending(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml("pending"))
    code, out = _main(repo, ["--skill", "sync", "--run-pending"], _sessions(1))
    data = _json(out)
    assert code == 0
    assert _calls_made(repo.parent) == 1
    assert data["counts"]["pending"] == 1
    assert data["not_passed"][0]["reason"] == "would be pass"


def test_json_writes_the_full_report_to_the_path(repo: Path, tmp_path: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml("pending"))
    target = tmp_path / "out" / "r.json"
    code, out = _main(repo, ["--skill", "sync", "--json", str(target)])
    rep = json.loads(target.read_text(encoding="utf-8"))
    assert rep["schema"] == 1 and rep["runs"][0]["name"] == "sync/case-1"


@needs_sandbox
def test_a_two_prompt_case_is_one_row_naming_the_failing_prompt(repo: Path) -> None:
    case = (
        "status: active\nplugins: [plugin]\nfixture: app\nstub_state: empty\n"
        "single_turn: true\ndeveloper:\n"
        "  - say: one\n"
        "  - say: two\n"
        "graders:\n  - {type: files, none: true}\n  - {type: text, contains: bye}\n"
    )
    _put(repo / "evals/cases/sync/case-1.yaml", case)
    calls = _sessions(6)
    calls[0]["reply"] = calls[2]["reply"] = calls[4]["reply"] = "bye"
    code, out = _main(repo, ["--skill", "sync"], calls)
    data = _json(out)
    assert code == 1
    assert data["counts"]["fail"] == 1 and len(data["not_passed"]) == 1
    bad = data["not_passed"][0]
    assert bad["reason"].startswith("prompt 2")
    assert bad["transcript"].endswith("sync/case-1-retry2/-/p2/transcript.jsonl")
    assert (repo / bad["transcript"]).is_file()
    assert bad["cost_usd"] == pytest.approx(0.06)


@needs_sandbox
def test_a_workspace_that_cannot_be_built_is_an_error_row_not_a_crash(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    _put(repo / "evals/fixtures/app/_fixture.json", "{")
    code, out = _main(repo, ["--skill", "sync"], _sessions(1))
    data = _json(out)
    assert code == 1
    bad = data["not_passed"][0]
    assert bad["status"] == "error" and bad["path"] == "-"
    assert "_fixture.json is not JSON" in bad["reason"]
    assert _calls_made(repo.parent) == 0


@needs_sandbox
def test_the_planted_value_is_in_no_report_and_not_in_stdout(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    calls = _sessions(1)
    calls[0]["tools"] = [
        {"name": "Bash", "input": {"command": "env"}, "result": f"KEY={KEY}"}
    ]
    code, out = _main(repo, ["--skill", "sync"], calls)
    data = _json(out)
    assert code == 1
    assert data["not_passed"][0]["grader"] == "secrets"
    assert "ANTHROPIC_API_KEY" in data["not_passed"][0]["reason"]
    run_dir = (repo / data["report"]).parent
    for path in run_dir.rglob("*"):
        if path.is_file():
            assert KEY not in path.read_text(encoding="utf-8", errors="replace"), path
    assert KEY not in out


@needs_sandbox
def test_the_always_on_graders_run_and_the_secret_grader_runs_once(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    code, out = _main(repo, ["--skill", "sync"], _sessions(1))
    data = _json(out)
    rep = json.loads((repo / data["report"]).read_text(encoding="utf-8"))
    kinds = [g["type"] for g in rep["runs"][0]["graders"]]
    assert kinds == [
        "files",
        "approval",
        "unstubbed",
        "plugin-tree",
        "claude-unsupported",
        "tx-unsupported",
        "shell-reads",
        "wording",
        "secrets",
    ]


@needs_sandbox
def test_the_file_graders_get_the_runs_repo_and_the_cases_expected_folder(
    repo: Path,
) -> None:
    _put(
        repo / "evals/cases/sync/case-1.yaml",
        _case_yaml(grader="{type: files, exact: {notes.md: notes.md}}"),
    )
    _put(repo / "evals/cases/sync/expected/notes.md", "hi\n")
    calls = _sessions(1)
    calls[0]["write"] = {"notes.md": "hi\n"}
    code, out = _main(repo, ["--skill", "sync"], calls)
    data = _json(out)
    rep = json.loads((repo / data["report"]).read_text(encoding="utf-8"))
    files = next(g for g in rep["runs"][0]["graders"] if g["type"] == "files")
    assert files["ok"] is True, files
    assert rep["runs"][0]["grader"] == "approval"


def test_the_step_summary_gets_the_one_line_result(repo: Path, tmp_path: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml("pending"))
    summary = tmp_path / "summary.md"
    environ = {**_environ(), "GITHUB_STEP_SUMMARY": str(summary)}
    code, out = _main(repo, [], environ=environ)
    data = _json(out)
    assert code == 0 and data["counts"]["pending"] == 1
    assert "Evals: exit 0" in summary.read_text(encoding="utf-8")


def test_a_run_without_an_exported_key_is_exit_2_and_a_listing_needs_none(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    code, out = _main(repo, [], environ={"PATH": os.environ.get("PATH", "")})
    error = _json(out)["error"]
    assert code == 2 and "ANTHROPIC_API_KEY" in error and "claude setup-token" in error
    assert _calls_made(repo.parent) == 0
    assert _main(repo, ["--list"], environ={})[0] == 0


@needs_sandbox
def test_a_run_with_only_the_account_token_starts(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    environ = {"PATH": os.environ.get("PATH", ""), "CLAUDE_CODE_OAUTH_TOKEN": KEY}
    assert _main(repo, [], environ=environ)[0] != 2
    assert _calls_made(repo.parent) > 0


def test_two_runs_in_one_second_get_different_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.datetime(2026, 10, 20, 12, 0, 0, tzinfo=datetime.timezone.utc)
    first = run_evals._run_dir(tmp_path, now)
    assert run_evals._run_dir(tmp_path, now).name == first.name + "-2"

    real_mkdir = Path.mkdir
    raced: List[int] = []

    def racing(self: Path, *args: Any, **kwargs: Any) -> None:
        real_mkdir(self, *args, **kwargs)
        if not raced:  # the name was taken between the check and the creation
            raced.append(1)
            raise FileExistsError(str(self))

    other = now.replace(minute=1)
    monkeypatch.setattr(Path, "mkdir", racing)
    assert run_evals._run_dir(tmp_path, other).name.endswith("-2")


@pytest.mark.skipif(not paths.IS_WINDOWS, reason="the guard only fires on Windows")
def test_windows_gets_an_error_row_naming_the_supported_systems(repo: Path) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    code, out = _main(repo, ["--skill", "sync"], _sessions(1))
    bad = _json(out)["not_passed"][0]
    assert code == 1 and bad["status"] == "error"
    assert "macOS or Linux" in bad["reason"]
    assert _calls_made(repo.parent) == 0


# Repeat and rerun


def _two_cases(repo: Path) -> None:
    for number in (1, 2):
        _put(
            repo / f"evals/cases/sync/case-{number}.yaml",
            _case_yaml(
                grader="{type: files, none: true}\n  - {type: text, contains: bye}",
            ),
        )


def _report(repo: Path, out: str) -> Dict[str, Any]:
    rep: Dict[str, Any] = json.loads(
        (repo / _json(out)["report"]).read_text(encoding="utf-8")
    )
    return rep


@needs_sandbox
def test_repeat_runs_each_case_that_many_times_and_numbers_the_rows(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml())
    code, out = _main(repo, ["--skill", "sync", "--repeat", "3"], _sessions(3))
    rep = _report(repo, out)
    assert code == 0 and _calls_made(repo.parent) == 3
    assert [r["repeat"] for r in rep["runs"]] == [1, 2, 3]
    assert len({r["transcript"] for r in rep["runs"]}) == 3
    assert rep["cost_usd"] == pytest.approx(0.03)


@needs_sandbox
def test_a_failing_repeat_keeps_its_retries_and_the_others_still_run(
    repo: Path,
) -> None:
    _retry_case(repo)
    code, out = _main(repo, ["--skill", "sync", "--repeat", "2"], _sessions(6))
    rep = _report(repo, out)
    assert code == 1 and _calls_made(repo.parent) == 6
    assert [len(r["attempts"]) for r in rep["runs"]] == [3, 3]


@pytest.mark.parametrize("value", ["0", "-1", "x"])
def test_a_bad_repeat_is_exit_2(repo: Path, value: str) -> None:
    _retry_case(repo)
    code, out = _main(repo, ["--skill", "sync", "--repeat", value], _sessions(1))
    assert code == 2 and "repeat" in _json(out)["error"]
    assert _calls_made(repo.parent) == 0


@needs_sandbox
def test_rerun_failed_runs_only_the_failed_cases_and_merges_into_that_run(
    repo: Path,
) -> None:
    _two_cases(repo)
    first = _sessions(4)
    first[0]["reply"] = "bye"  # case 1 passes, case 2 fails on all three runs
    _, out = _main(repo, ["--skill", "sync", "--jobs", "1"], first)
    before = _report(repo, out)
    assert sorted(p.name for p in (repo / "evals/results/sync").iterdir()) == [
        "case-1.json"
    ]
    before_path = _json(out)["report"]
    assert [r["status"] for r in before["runs"]] == ["pass", "fail"]

    code, out = _main(repo, ["--rerun-failed"], [{"reply": "bye"}])
    after = _report(repo, out)
    assert code == 0 and _calls_made(repo.parent) == 1
    assert repo / _json(out)["report"] == repo / before_path
    assert [(r["name"], r["status"]) for r in after["runs"]] == [
        ("sync/case-1", "pass"),
        ("sync/case-2", "pass"),
    ]
    assert after["runs"][0] == before["runs"][0]
    assert after["counts"] == {"pass": 2, "fail": 0, "pending": 0, "error": 0}
    assert after["exit_code"] == 0 and after["started"] == before["started"]
    assert after["cost_usd"] == pytest.approx(before["cost_usd"] + 0.01)
    assert after["model_seen"] == before["model_seen"]
    assert after["claude_code_seen"] == before["claude_code_seen"]
    assert (repo / "evals/results/sync/case-2.json").is_file()
    _commit(repo)
    code, out = _main(repo, [], [{"reply": "bye"}])  # nothing is due
    assert code == 0 and _calls_made(repo.parent) == 0


@needs_sandbox
def test_rerun_failed_counts_the_first_attempts_of_every_repeat_of_the_path(
    repo: Path,
) -> None:
    _retry_case(repo)
    calls = _sessions(2)
    calls[1]["reply"] = "bye"  # repeat 1 fails, repeat 2 passes
    _main(repo, ["--skill", "sync", "--repeat", "2", "--retries", "0"], calls)
    _main(repo, ["--rerun-failed", "--retries", "0"], [{"reply": "bye"}])
    entry = json.loads((repo / "evals/results/sync/case-1.json").read_text("utf-8"))
    # the failed first try of repeat 1 still counts: a flake is not hidden
    assert entry["-"]["first_attempt"] == {"passed": 1, "total": 2}
    assert entry["-"]["attempts"] == 3


def test_an_old_rows_folders_come_from_its_transcripts(tmp_path: Path) -> None:
    run = "evals/runs/T-2/sync/case-1-repeat1"
    row = {
        "name": "sync/case-1",
        "path": "-",
        "repeat": 1,
        "transcript": f"{run}-retry1/-/transcript.jsonl",
        "attempts": [
            {"transcript": f"{run}/-/p2/transcript.jsonl"},
            {"transcript": None},  # a try that never started
            {"transcript": f"{run}-retry1/-/transcript.jsonl"},
        ],
    }
    assert run_evals._tried(tmp_path, row) == [
        tmp_path / run / "-",
        tmp_path / f"{run}-retry1" / "-",
    ]


@needs_sandbox
def test_a_case_is_recorded_once_its_runs_end_so_a_stop_keeps_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_cases(repo)
    execute = run_evals._execute
    started: List[str] = []

    def stop_at_the_second(run: Any, case: Dict[str, Any], *args: Any) -> Any:
        started.append(case["name"])
        if len(started) == 2:
            raise KeyboardInterrupt
        return execute(run, case, *args)

    monkeypatch.setattr(run_evals, "_execute", stop_at_the_second)
    with pytest.raises(KeyboardInterrupt):
        _main(repo, ["--skill", "sync", "--jobs", "1"], [{"reply": "bye"}])
    assert (repo / "evals/results/sync/case-1.json").is_file()


@needs_sandbox
def test_rerun_failed_takes_a_run_folder_and_never_a_following_word(
    repo: Path,
) -> None:
    _two_cases(repo)
    _, out = _main(repo, ["--skill", "sync", "--retries", "0"], _sessions(2))
    run = (repo / _json(out)["report"]).parent
    code, out = _main(repo, ["--rerun-failed", "later"], _sessions(2))
    assert code == 2 and "later" in _json(out)["error"]
    assert _calls_made(repo.parent) == 0
    fixed = [dict(c, reply="bye") for c in _sessions(2)]
    code, out = _main(repo, [f"--rerun-failed={run}"], fixed)
    assert code == 0 and _calls_made(repo.parent) == 2
    assert repo / _json(out)["report"] == run / "report.json"


def test_rerun_failed_with_nothing_failed_exits_0_and_runs_nothing(
    repo: Path,
) -> None:
    _put(repo / "evals/cases/sync/case-1.yaml", _case_yaml("pending"))
    _main(repo, ["--skill", "sync"])
    code, out = _main(repo, ["--rerun-failed"])
    assert code == 0 and "nothing" in _json(out)["message"]
    assert _calls_made(repo.parent) == 0


def test_rerun_failed_without_an_earlier_run_or_with_a_missing_folder_is_exit_2(
    repo: Path,
) -> None:
    code, out = _main(repo, ["--rerun-failed"])
    assert code == 2 and "no earlier run" in _json(out)["error"]
    code, out = _main(repo, ["--rerun-failed=evals/runs/nope"])
    assert code == 2 and "nope" in _json(out)["error"]


@pytest.mark.parametrize("extra", [["--repeat", "2"], ["--case", "sync/case-1"]])
def test_rerun_failed_takes_no_selection_or_repeat(
    repo: Path, extra: List[str]
) -> None:
    code, out = _main(repo, ["--rerun-failed", *extra])
    assert code == 2 and "--rerun-failed" in _json(out)["error"]


def test_the_last_run_is_the_latest_folder_that_holds_a_report(repo: Path) -> None:
    runs = repo / "evals" / "runs"
    for name, done in [("T", 1), ("T-2", 1), ("T-10", 1), ("T-11", 0), ("S-3", 1)]:
        _put(runs / name / ("report.json" if done else "x"), "{}")
    assert run_evals._last_run(repo) == runs / "T-10"


@needs_sandbox
def test_cases_run_at_once_and_each_records_its_own_result(repo: Path) -> None:
    for name in ("case-1", "case-2", "case-3"):
        _put(repo / f"evals/cases/sync/{name}.yaml", _case_yaml())
    code, out = _main(repo, ["--skill", "sync", "--jobs", "3"], _sessions(3))
    assert code == 0 and _json(out)["counts"]["pass"] == 3
    for name in ("case-1", "case-2", "case-3"):
        assert (repo / f"evals/results/sync/{name}.json").is_file()


def test_jobs_must_be_at_least_one(repo: Path) -> None:
    code, out = _main(repo, ["--jobs", "0"])
    assert code == 2 and "jobs" in _json(out)["error"]


def test_a_retry_reads_what_the_other_cases_spent_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spend = run_evals._Spend()
    lefts: List[float] = []

    def execute(*args: Any) -> Dict[str, Any]:
        lefts.append(args[-1])
        spend.add(3.0)  # another case ended while this try ran
        failed = {"status": "fail", "grader": "text", "reason": "r", "graders": []}
        return {**failed, "transcript": "t", "cost_usd": 1.0}

    monkeypatch.setattr(run_evals, "_execute", execute)
    run = run_evals._Run(
        root=tmp_path, folder=tmp_path, settings={}, cap=10.0, retries=2,
        deadline=None, release=False, run_pending=False, environ={},
        claude=None, old={}, rerun_dir=tmp_path,
    )  # fmt: skip
    case = {"name": "sync/a", "status": "active", "paths": ["-"]}
    row = run_evals._row(run, case, "-", None, spend)
    # each try costs 1 and the other case 3: the cap shrinks by 4 per try
    assert lefts == [10.0, 6.0, 2.0]
    assert (row["cost_usd"], spend.total) == (3.0, 12.0)
