"""Tests for the fingerprints of passing eval runs and the stale cases they give."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pytest
import run_evals
from evals.stubs import server

from evals import cases, fingerprints

ROOT = Path(__file__).resolve().parents[2]
READ_TOOL = next(
    t.name
    for t in server.default_registry().tools()
    if t.handler is not None and t.handler.__module__.endswith("transifex_read")
)


PIN = json.loads((ROOT / "evals/harness.json").read_text(encoding="utf-8"))[
    "claude_code"
]


def _put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _case(name: str, paths: Sequence[str] = ("-",)) -> Dict[str, Any]:
    return {
        "name": name,
        "file": f"evals/cases/{name}.yaml",
        "fixture": "app",
        "stub_state": "empty",
        "plugins": ["plugin"],
        "paths": list(paths),
        "status": "active",
    }


def _harness(model: str = "m") -> str:
    return json.dumps({"model": model, "gate_cases": ["sync/a"]})


@pytest.fixture
def root(tmp_path: Path) -> Path:
    base = tmp_path / "repo"
    _put(base / "tools/run_evals.py", "# runner\n")
    _put(base / "tools/evals/session.py", "# session\n")
    _put(base / "tools/evals/stubs/transifex_read.py", "# read tools\n")
    _put(base / "tools/evals/stubs/transifex_stats.py", "# stats tools\n")
    _put(base / "evals/harness.json", _harness())
    _put(base / "plugin/.mcp.json", "{}\n")
    _put(base / "plugin/.claude-plugin/plugin.json", "{}\n")
    for skill in ("sync", "connect"):
        _put(
            base / f"plugin/skills/{skill}/SKILL.md", f"---\nname: {skill}\n---\nbody\n"
        )
        _put(base / f"plugin/skills/{skill}/references/r.md", "reference\n")
    _put(
        base / "plugin/skills/sync/scripts/run.py",
        "import helper\n\ndef later():\n    try:\n        from lazy import x\n"
        "    except ImportError:\n        pass\n",
    )
    for module in ("helper", "lazy", "other"):
        _put(base / f"plugin/scripts/{module}.py", f"# {module}\n")
    for name in ("sync/a", "connect/b"):
        _put(base / f"evals/cases/{name}.yaml", "status: active\n")
    _put(base / "evals/fixtures/app/README.md", "# App\n")
    _put(base / "evals/stub-states/empty.json", "{}\n")
    return base


def _run(
    root: Path,
    name: str,
    skill: Optional[str] = None,
    script: Optional[str] = None,
    tool: Optional[str] = None,
) -> Path:
    """A run folder of a session that started `skill`, ran `script`, called `tool`."""
    folder = root / "evals/runs/T" / name / "-"
    uses = (
        [{"name": "Skill", "input": {"skill": f"tx-skills:{skill}"}}] if skill else []
    )
    record = {"init": {"skills": ["tx-skills:sync"]}, "turns": [{"tool_uses": uses}]}
    _put(folder / "record.json", json.dumps(record))
    cli = {"cli": "python3", "script": script} if script else None
    _put(folder / "records/cli.jsonl", json.dumps(cli) + "\n" if cli else "")
    call = json.dumps({"name": tool}) + "\n" if tool else ""
    _put(folder / "records/stub-calls.jsonl", call)
    return folder


def _row(name: str, path: str = "-", status: str = "pass", **extra: Any) -> Any:
    row = {"name": name, "path": path, "status": status}
    return {"claude_code": [PIN], "model": ["m"], **row, **extra}


def _passed(root: Path, case: Dict[str, Any], *folders: Path, **row: Any) -> None:
    rows = [(case, _row(case["name"], **row), list(folders))]
    fingerprints.record(rows, root)


def test_a_gate_case_is_due_only_when_a_skill_its_run_started_changed(
    root: Path,
) -> None:
    a = _case("sync/a")
    _passed(root, a, _run(root, "a", skill="sync"))
    _put(root / "plugin/skills/connect/references/r.md", "changed\n")
    assert fingerprints.due(a, root) == {}
    _put(root / "plugin/skills/sync/references/r.md", "changed\n")
    assert fingerprints.due(a, root) == {"-": "stale"}


@pytest.mark.parametrize("change", ["add", "delete"])
def test_a_file_added_to_or_deleted_from_a_started_skill_stales_it(
    root: Path, change: str
) -> None:
    a = _case("sync/a")
    _passed(root, a, _run(root, "a", skill="sync"))
    if change == "add":
        _put(root / "plugin/skills/sync/references/new.md", "new\n")
    else:
        (root / "plugin/skills/sync/references/r.md").unlink()
    assert fingerprints.due(a, root) == {"-": "stale"}


def test_the_harness_and_the_skill_descriptions_are_no_fingerprint_keys(
    root: Path,
) -> None:
    a = _case("sync/a")
    _passed(root, a, _run(root, "a", skill="sync"))
    _put(root / "tools/evals/session.py", "# changed\n")
    _put(root / "tools/run_evals.py", "# changed\n")
    _put(root / "plugin/skills/connect/SKILL.md", "---\nname: connect\nnew: x\n---\n")
    assert fingerprints.due(a, root) == {}
    keys = set(fingerprints.load(root, "sync/a")["-"]["fingerprint"])
    assert keys == {
        *fingerprints._case_keys(a, root, fingerprints.gate_cases(root)),
        "plugin/skills/sync/",
    }
    assert "model" in keys


def test_a_model_change_stales_a_gate_case_and_no_other(root: Path) -> None:
    gate, other = _case("sync/a"), _case("connect/b")
    _passed(root, gate, _run(root, "a"))
    _passed(root, other, _run(root, "b"))
    assert "model" not in fingerprints.load(root, "connect/b")["-"]["fingerprint"]
    _put(root / "evals/harness.json", _harness("n"))
    assert fingerprints.due(gate, root) == {"-": "stale"}
    assert fingerprints.due(other, root) == {}


@pytest.mark.parametrize(
    "file",
    [
        "tools/evals/stubs/transifex_read.py",
        "tools/evals/stubs/transifex_stats.py",  # imported by the read handlers
        "plugin/scripts/helper.py",  # imported by the stats handlers
    ],
)
def test_a_stub_handler_change_stales_only_the_cases_that_called_its_tools(
    root: Path, file: str
) -> None:
    _put(
        root / "tools/evals/stubs/transifex_read.py",
        "from evals.stubs import transifex_stats\n",
    )
    _put(root / "tools/evals/stubs/transifex_stats.py", "import helper\n")
    a, b = _case("sync/a"), _case("connect/b")
    _passed(root, a, _run(root, "a", tool=READ_TOOL))
    _passed(root, b, _run(root, "b"))
    _put(root / file, "# changed\n")
    assert fingerprints.due(a, root) == {"-": "stale"}
    assert fingerprints.due(b, root) == {}


@pytest.mark.parametrize(
    ("module", "stale"), [("helper", True), ("lazy", True), ("other", False)]
)
def test_a_script_stales_with_the_plugin_modules_it_imports(
    root: Path, module: str, stale: bool
) -> None:
    a = _case("sync/a")
    _passed(root, a, _run(root, "a", script="skills/sync/scripts/run.py"))
    _put(root / f"plugin/scripts/{module}.py", "# changed\n")
    assert fingerprints.due(a, root) == ({"-": "stale"} if stale else {})


@pytest.mark.parametrize(
    "file",
    [
        "evals/cases/sync/a.yaml",
        "evals/fixtures/app/README.md",
        "evals/stub-states/empty.json",
        "evals/cases/sync/expected/a/en.json",
    ],
)
def test_a_change_to_a_case_file_stales_that_case(root: Path, file: str) -> None:
    _put(root / "evals/cases/sync/expected/a/en.json", "{}\n")
    a = _case("sync/a")
    _passed(root, a, _run(root, "a"))
    _put(root / file, "changed\n")
    assert fingerprints.due(a, root) == {"-": "stale"}


def test_a_new_case_and_a_path_with_no_result_are_missing(root: Path) -> None:
    a = _case("sync/a", paths=["-", "mcp"])
    assert fingerprints.due(a, root) == {"-": "missing", "mcp": "missing"}
    _passed(root, a, _run(root, "a"))
    assert fingerprints.due(a, root) == {"mcp": "missing"}


B_FILE = "evals/cases/connect/b.yaml"


def _pass_once(root: Path, case: Dict[str, Any]) -> None:
    fingerprints.record([(case, _row(case["name"]), [_run(root, "b")])], root)


def test_an_edited_case_needs_one_pass_on_its_current_files(root: Path) -> None:
    b = _case("connect/b")
    assert fingerprints.due(b, root, {B_FILE}) == {"-": "missing"}
    _pass_once(root, b)
    assert fingerprints.due(b, root, {B_FILE}) == {}
    _put(root / B_FILE, "status: active\n# edited again\n")
    assert fingerprints.due(b, root, {B_FILE}) == {"-": "edited"}


def test_a_case_nobody_edited_needs_no_result_and_a_stale_one_is_fine(
    root: Path,
) -> None:
    b = _case("connect/b")
    assert fingerprints.due(b, root) == {}
    _pass_once(root, b)
    _put(root / "plugin/skills/connect/references/r.md", "changed\n")
    assert fingerprints.due(b, root, {"plugin/skills/connect/references/r.md"}) == {}


def test_every_checks_any_case_like_a_gate_case(root: Path) -> None:
    b = _case("connect/b")
    assert fingerprints.due(b, root, every=True) == {"-": "missing"}
    _passed(root, b, _run(root, "b", skill="connect"))
    assert fingerprints.due(b, root, every=True) == {}
    _put(root / "plugin/skills/connect/references/r.md", "changed\n")
    assert fingerprints.due(b, root) == {}
    assert fingerprints.due(b, root, every=True) == {"-": "stale"}
    _put(root / B_FILE, "status: active\n# edited\n")
    assert fingerprints.due(b, root, every=True) == {"-": "edited"}


def test_a_pass_that_took_a_retry_does_not_count(root: Path) -> None:
    b = _case("connect/b")
    retried = [{"status": "fail"}, {"status": "pass"}]
    folder = _run(root, "b")
    rows = [(b, _row("connect/b", attempts=retried), [folder])]
    fingerprints.record(rows, root)
    assert fingerprints.due(b, root, {B_FILE}) == {"-": "few_runs"}


def test_a_gate_case_needs_a_first_try_pass_too(root: Path) -> None:
    _put(
        root / "evals/harness.json",
        json.dumps({"model": "m", "gate_cases": ["connect/b"]}),
    )
    b = _case("connect/b")
    retried = [{"status": "fail"}, {"status": "pass"}]
    rows = [(b, _row("connect/b", attempts=retried), [_run(root, "b")])]
    fingerprints.record(rows, root)
    assert fingerprints.due(b, root) == {"-": "few_runs"}


def test_one_first_try_pass_among_retried_passes_is_one_run(root: Path) -> None:
    b = _case("connect/b")
    retried = [{"status": "fail"}, {"status": "pass"}]
    rows = [
        (b, _row("connect/b", repeat=1), [_run(root, "b1")]),
        (b, _row("connect/b", repeat=2, attempts=retried), [_run(root, "b2")]),
        (b, _row("connect/b", repeat=3, attempts=retried), [_run(root, "b3")]),
    ]
    fingerprints.record(rows, root)
    entry = fingerprints.load(root, "connect/b")["-"]
    assert (entry["runs"], entry["attempts"]) == (1, 5)
    assert fingerprints.due(b, root, {B_FILE}) == {}


def test_a_gate_entry_without_a_key_the_case_needs_now_is_stale(root: Path) -> None:
    b = _case("connect/b")
    _passed(root, b, _run(root, "b"))
    assert fingerprints.due(b, root) == {}
    _put(
        root / "evals/harness.json",
        json.dumps({"model": "m", "gate_cases": ["connect/b"]}),
    )
    assert fingerprints.due(b, root) == {"-": "stale"}


def test_a_legacy_result_holds_until_its_case_is_edited(root: Path) -> None:
    b = _case("connect/b")
    _pass_once(root, b)
    path = root / "evals/results/connect/b.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["-"]["runs"] = "legacy"
    _put(path, json.dumps(data))
    assert fingerprints.due(b, root) == {}
    assert fingerprints.due(b, root, {B_FILE}) == {"-": "few_runs"}


def test_a_case_edited_while_it_runs_is_recorded_with_the_hash_before_the_run(
    root: Path,
) -> None:
    b = _case("connect/b")
    before = fingerprints.hashes(b, root)
    _put(root / B_FILE, "status: active\n# edited during the run\n")
    folder = _run(root, "b")
    rows = [(b, _row("connect/b", repeat=n), [folder]) for n in (1, 2, 3)]
    fingerprints.record(rows, root, before)
    assert fingerprints.due(b, root, {B_FILE}) == {"-": "edited"}


def test_the_case_hash_ignores_line_endings_and_covers_the_expected_folder(
    root: Path,
) -> None:
    b = _case("connect/b")
    before = fingerprints.case_hash(b, root)
    (root / B_FILE).write_bytes(b"status: active\r\n")
    assert fingerprints.case_hash(b, root) == before
    _put(root / "evals/cases/connect/expected/b/en.json", "{}\n")
    assert fingerprints.case_hash(b, root) != before


def test_a_failed_or_errored_run_drops_the_entry_and_one_never_started_keeps_it(
    root: Path,
) -> None:
    a = _case("sync/a", paths=["-", "mcp"])
    _passed(root, a, _run(root, "a"))
    _passed(root, a, _run(root, "a"), path="mcp")
    _passed(root, a, root / "evals/runs/T/never", path="mcp", status="error")
    assert fingerprints.due(a, root) == {}
    _passed(root, a, _run(root, "a"), path="mcp", status="error")
    _passed(root, a, _run(root, "a"), status="fail")
    assert fingerprints.due(a, root) == {"-": "missing", "mcp": "missing"}


def test_the_hashes_are_the_ones_taken_before_the_first_session(root: Path) -> None:
    a = _case("sync/a")
    before = fingerprints.hashes(a, root)
    folder = _run(root, "a", skill="sync", script="skills/sync/scripts/run.py")
    _put(root / "plugin/skills/sync/references/r.md", "edited during the run\n")
    _put(root / "plugin/scripts/helper.py", "# edited during the run\n")
    fingerprints.record([(a, _row("sync/a"), [folder])], root, before)
    assert fingerprints.due(a, root) == {"-": "stale"}


def test_the_hashes_before_a_run_cover_every_key_a_run_can_use(root: Path) -> None:
    a = _case("sync/a")
    folder = _run(
        root, "a", skill="sync", script="skills/sync/scripts/run.py", tool=READ_TOOL
    )
    used = fingerprints._run_keys(folder, root)
    assert used and used <= set(fingerprints.hashes(a, root))


def test_an_expected_folder_added_after_the_run_stales_the_case(root: Path) -> None:
    a = _case("sync/a")
    _passed(root, a, _run(root, "a"))
    _put(root / "evals/cases/sync/expected/a/en.json", "{}\n")
    assert fingerprints.due(a, root) == {"-": "stale"}


def test_the_result_holds_the_attempts_per_path_and_no_run_details(
    root: Path,
) -> None:
    a = _case("sync/a", paths=["-", "mcp"])
    retried = [{"status": "fail"}, {"status": "pass"}]
    rows = [
        (a, _row("sync/a", repeat=1), [_run(root, "a1", skill="sync")]),
        (a, _row("sync/a", repeat=2, attempts=retried), [_run(root, "a2")]),
        (a, _row("sync/a", path="mcp"), [_run(root, "a3")]),
    ]
    fingerprints.record(rows, root)
    text = (root / "evals/results/sync/a.json").read_text(encoding="utf-8")
    data = json.loads(text)
    assert text == json.dumps(data, indent=2, sort_keys=True) + "\n"
    assert data["-"]["attempts"] == 3
    assert (data["-"]["runs"], data["mcp"]["runs"]) == (1, 1)
    assert data["-"]["case_hash"] == fingerprints.case_hash(a, root)
    assert data["-"]["first_attempt"] == {"passed": 1, "total": 2}
    assert data["mcp"]["first_attempt"] == {"passed": 1, "total": 1}
    assert (data["-"]["claude_code"], data["-"]["model"]) == (PIN, "m")
    assert "plugin/skills/sync/" in data["-"]["fingerprint"]
    assert "plugin/skills/sync/" not in data["mcp"]["fingerprint"]
    assert "skipped_run" not in data["-"] and str(root) not in text


SCRIPTS = sorted(
    p.relative_to(ROOT).as_posix()
    for p in (ROOT / "plugin").rglob("*.py")
    if "scripts" in p.parts and "__pycache__" not in p.parts
)
LOADED = (
    "import json, runpy, sys\n"
    "sys.path[:0] = sys.argv[2:]\n"
    "runpy.run_path(sys.argv[1], run_name='probe')\n"
    "print(json.dumps(sorted({m.__file__ for m in list(sys.modules.values())"
    " if getattr(m, '__file__', None)})))\n"
)


@pytest.mark.parametrize("script", SCRIPTS)
def test_the_parsed_imports_hold_every_plugin_module_a_real_import_loads(
    script: str,
) -> None:
    out = subprocess.run(
        # the folders a script puts first on its `sys.path`
        [
            sys.executable,
            "-I",
            "-c",
            LOADED,
            *(str(ROOT / f) for f in (script, Path(script).parent, "plugin/scripts")),
        ],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    plugin = ROOT / "plugin"
    loaded = {
        Path(f).resolve().relative_to(ROOT).as_posix()
        for f in json.loads(out)
        if plugin in Path(f).resolve().parents
    }
    assert loaded <= fingerprints.plugin_modules(ROOT / script, ROOT)


# The command


def _git(repo: Path, *argv: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", *argv], cwd=repo, env=env, check=True, capture_output=True)


def _repo(tmp_path: Path) -> Path:
    """A git repo whose `main` branch holds the cases `sync/a` (the gate), `sync/b`
    and the pending `sync/c`, without results."""
    base = tmp_path / "cmd"
    shutil.copytree(
        ROOT / "plugin", base / "plugin", ignore=shutil.ignore_patterns("__pycache__")
    )
    _put(base / "evals/fixtures/app/README.md", "# App\n")
    config = json.loads((ROOT / "evals/harness.json").read_text(encoding="utf-8"))
    _put(base / "evals/harness.json", json.dumps({**config, "gate_cases": ["sync/a"]}))
    (base / "evals/stub-states").mkdir()
    shutil.copy(ROOT / "evals/stub-states/empty.json", base / "evals/stub-states/")
    case = "plugins: [plugin]\nfixture: app\nstub_state: empty\n"
    case += "developer:\n  - say: hello\ngraders:\n  - {type: files, none: true}\n"
    for name, status in (("sync/a", "active"), ("sync/b", "active")):
        _put(base / f"evals/cases/{name}.yaml", f"status: {status}\n{case}")
    _put(base / "evals/cases/sync/c.yaml", f"status: pending\n{case}")
    _git(base, "init", "-q", "-b", "main")
    _git(base, "add", "-A")
    _git(base, "commit", "-q", "-m", "base")
    _git(base, "checkout", "-q", "-b", "work")
    return base


def _cmd(repo: Path, argv: List[str]) -> Any:
    out = io.StringIO()
    base = [] if "--base" in argv else ["--base", "main"]
    run_evals.main([*argv, *base], root=repo, environ={}, stdout=out)
    text = out.getvalue()
    return json.loads(text)["exit_code"], json.loads(text)


def _edit(case_file: Path) -> None:
    _put(case_file, case_file.read_text(encoding="utf-8") + "# edited\n")


def _stale_gate(repo: Path) -> None:
    """The gate case passed on the sync skill, which has changed since."""
    _passed(repo, _case("sync/a"), _run(repo, "a", skill="sync"))
    _put(repo / "plugin/skills/sync/references/r.md", "changed\n")


def test_check_asks_nothing_of_a_case_that_is_neither_gate_nor_edited(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"))  # sync/b has no result
    assert _cmd(repo, ["check"]) == (0, {"exit_code": 0})


def test_check_lists_each_due_path_with_the_command_that_runs_them(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _stale_gate(repo)
    _edit(repo / "evals/cases/sync/b.yaml")
    code, out = _cmd(repo, ["check"])
    assert code == 1
    assert out["stale"] == ["sync/a -"]
    assert out["missing"] == ["sync/b -"]
    assert out["run"] == "make evals"


def test_check_writes_each_due_path_to_the_job_summary(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _stale_gate(repo)
    _edit(repo / "evals/cases/sync/b.yaml")
    summary = tmp_path / "summary.md"
    environ = {"GITHUB_STEP_SUMMARY": str(summary)}
    run_evals.main(
        ["check", "--base", "main"], root=repo, environ=environ, stdout=io.StringIO()
    )
    assert summary.read_text(encoding="utf-8").splitlines() == [
        "- stale: `sync/a -`",
        "- missing: `sync/b -`",
        "Run `make evals` to run only these.",
    ]


def test_check_lists_a_result_of_another_claude_code_and_still_passes(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"), claude_code=["2.0.1"])
    assert _cmd(repo, ["check"]) == (
        0,
        {"exit_code": 0, "other_claude_code": ["sync/a - (2.0.1)"]},
    )


def test_an_unreadable_result_is_exit_2(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    for broken in ("{", '{"-": null}', '{"-": {}}'):
        _put(repo / "evals/results/sync/b.json", broken)
        code, out = _cmd(repo, ["check"])
        assert code == 2 and "evals/results/sync/b.json" in out["error"]


def test_a_base_that_cannot_be_read_is_exit_2(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    code, out = _cmd(repo, ["check", "--base", "nope"])
    assert code == 2 and "nope" in out["error"]


def test_a_removed_case_asks_for_nothing_and_an_untracked_one_is_new(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"))
    _passed(repo, _case("sync/b"), _run(repo, "b"))
    (repo / "evals/cases/sync/b.yaml").unlink()  # its result stays behind
    assert _cmd(repo, ["check"]) == (0, {"exit_code": 0})
    shutil.copy(repo / "evals/cases/sync/a.yaml", repo / "evals/cases/sync/d.yaml")
    code, out = _cmd(repo, ["check"])
    assert (code, out["missing"]) == (1, ["sync/d -"])


def test_a_renamed_case_is_a_new_case(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"))
    _git(repo, "mv", "evals/cases/sync/b.yaml", "evals/cases/sync/e.yaml")
    code, out = _cmd(repo, ["check"])
    assert (code, out["missing"]) == (1, ["sync/e -"])


def test_with_no_selection_exactly_what_check_lists_is_listed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _stale_gate(repo)
    _edit(repo / "evals/cases/sync/b.yaml")
    code, out = _cmd(repo, ["--list"])
    assert code == 0
    assert [c["name"] for c in out["cases"]] == ["sync/a", "sync/b", "sync/c"]
    code, out = _cmd(repo, ["--list", "--case", "sync/a"])
    assert [c["name"] for c in out["cases"]] == ["sync/a"]


def test_an_edited_case_and_a_stale_gate_case_each_run_once(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _stale_gate(repo)
    _edit(repo / "evals/cases/sync/b.yaml")
    selected = [
        c for c in cases.load({}, root=repo)["cases"] if c["status"] == "active"
    ]
    due = run_evals._due_only(selected, repo, fingerprints.changed_files(repo, "main"))
    plan = run_evals._plan(due, [], 1, False)
    assert {name: len(n) for (name, _), (_, n) in plan.items()} == {
        "sync/a": 1,
        "sync/b": 1,
    }


def test_stale_takes_every_stale_case_not_only_the_gate_cases(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"))
    _passed(repo, _case("sync/b"), _run(repo, "b", skill="sync"))
    _put(repo / "plugin/skills/sync/references/r.md", "changed\n")
    assert _cmd(repo, ["check"]) == (0, {"exit_code": 0})
    code, out = _cmd(repo, ["check", "--stale"])
    assert (code, out["stale"], out["run"]) == (
        1,
        ["sync/b -"],
        "make evals ARGS=--stale",
    )
    code, out = _cmd(repo, ["--list", "--stale"])
    assert [c["name"] for c in out["cases"]] == ["sync/b", "sync/c"]
    code, out = _cmd(repo, ["--list", "--stale", "--case", "sync/a"])
    assert out["cases"] == []


@pytest.mark.parametrize("flag", [["--repeat", "3"], ["--release"]])
def test_repeat_and_release_list_every_case_also_fresh_ones(
    tmp_path: Path, flag: List[str]
) -> None:
    repo = _repo(tmp_path)
    code, out = _cmd(repo, ["--list", *flag])
    assert code == 0
    assert [c["name"] for c in out["cases"]] == ["sync/a", "sync/b", "sync/c"]


def test_an_imported_name_matches_a_module_file_only_in_the_same_case(
    tmp_path: Path,
) -> None:
    # `Registry` is a class of `registry.py`: on a case-insensitive disk the
    # file still answers to `Registry.py`, which another system then lacks
    scripts = tmp_path / "plugin" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "registry.py").write_text("class Registry: ...\n", encoding="utf-8")
    script = scripts / "main.py"
    script.write_text("from registry import Registry\n", encoding="utf-8")
    assert fingerprints.plugin_modules(script, tmp_path) == {
        "plugin/scripts/main.py",
        "plugin/scripts/registry.py",
    }
