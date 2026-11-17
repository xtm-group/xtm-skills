"""Tests for the fingerprints of passing eval runs and the stale cases they give."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import pytest
import run_evals
from evals.stubs import server

from evals import fingerprints

ROOT = Path(__file__).resolve().parents[2]
READ_TOOL = next(
    t.name
    for t in server.default_registry().tools()
    if t.handler is not None and t.handler.__module__.endswith("transifex_read")
)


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


@pytest.fixture
def root(tmp_path: Path) -> Path:
    base = tmp_path / "repo"
    _put(base / "tools/run_evals.py", "# runner\n")
    _put(base / "tools/evals/session.py", "# session\n")
    _put(base / "tools/evals/stubs/transifex_read.py", "# read tools\n")
    _put(base / "tools/evals/stubs/transifex_stats.py", "# stats tools\n")
    _put(base / "evals/harness.json", json.dumps({"model": "m", "max_cost_usd": 35}))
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
    return {"claude_code": ["2.1.304"], "model": ["m"], **row, **extra}


def _passed(root: Path, case: Dict[str, Any], *folders: Path, **row: Any) -> None:
    rows = [(case, _row(case["name"], **row), list(folders))]
    fingerprints.record(rows, root)


def test_a_reference_change_stales_only_the_cases_that_started_that_skill(
    root: Path,
) -> None:
    a, b = _case("sync/a"), _case("connect/b")
    _passed(root, a, _run(root, "a", skill="sync"))
    _passed(root, b, _run(root, "b", skill="connect"))
    assert fingerprints.stale(a, root) == fingerprints.stale(b, root) == {}
    _put(root / "plugin/skills/sync/references/r.md", "changed\n")
    assert fingerprints.stale(a, root) == {"-": "stale"}
    assert fingerprints.stale(b, root) == {}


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
    assert fingerprints.stale(a, root) == {"-": "stale"}


def test_every_skill_description_is_in_every_fingerprint(root: Path) -> None:
    b = _case("connect/b")
    _passed(root, b, _run(root, "b"))  # started no skill
    _put(root / "plugin/skills/sync/SKILL.md", "---\nname: sync\nnew: x\n---\nbody\n")
    assert fingerprints.stale(b, root) == {"-": "stale"}


@pytest.mark.parametrize(
    ("file", "text", "stale"),
    [
        ("tools/evals/session.py", "# changed\n", True),
        ("tools/run_evals.py", "# changed\n", True),
        ("evals/harness.json", json.dumps({"model": "n", "max_cost_usd": 35}), True),
        ("evals/harness.json", json.dumps({"model": "m", "max_cost_usd": 9}), False),
        ("evals/harness.json", json.dumps({"model": "m", "retries": 5}), False),
        ("tools/evals/stubs/transifex_stats.py", "# changed\n", False),
    ],
)
def test_a_harness_change_stales_every_case_but_spend_knobs_and_stub_handlers(
    root: Path, file: str, text: str, stale: bool
) -> None:
    a, b = _case("sync/a"), _case("connect/b")
    _passed(root, a, _run(root, "a", skill="sync"))
    _passed(root, b, _run(root, "b"))
    _put(root / file, text)
    want = {"-": "stale"} if stale else {}
    assert fingerprints.stale(a, root) == fingerprints.stale(b, root) == want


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
    assert fingerprints.stale(a, root) == {"-": "stale"}
    assert fingerprints.stale(b, root) == {}


@pytest.mark.parametrize(
    ("module", "stale"), [("helper", True), ("lazy", True), ("other", False)]
)
def test_a_script_stales_with_the_plugin_modules_it_imports(
    root: Path, module: str, stale: bool
) -> None:
    a = _case("sync/a")
    _passed(root, a, _run(root, "a", script="skills/sync/scripts/run.py"))
    _put(root / f"plugin/scripts/{module}.py", "# changed\n")
    assert fingerprints.stale(a, root) == ({"-": "stale"} if stale else {})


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
    assert fingerprints.stale(a, root) == {"-": "stale"}


def test_a_new_case_and_a_path_with_no_result_are_missing(root: Path) -> None:
    a = _case("sync/a", paths=["-", "mcp"])
    assert fingerprints.stale(a, root) == {"-": "missing", "mcp": "missing"}
    _passed(root, a, _run(root, "a"))
    assert fingerprints.stale(a, root) == {"mcp": "missing"}


def test_a_failed_or_errored_run_drops_the_entry_and_one_never_started_keeps_it(
    root: Path,
) -> None:
    a = _case("sync/a", paths=["-", "mcp"])
    _passed(root, a, _run(root, "a"))
    _passed(root, a, _run(root, "a"), path="mcp")
    _passed(root, a, root / "evals/runs/T/never", path="mcp", status="error")
    assert fingerprints.stale(a, root) == {}
    _passed(root, a, _run(root, "a"), path="mcp", status="error")
    _passed(root, a, _run(root, "a"), status="fail")
    assert fingerprints.stale(a, root) == {"-": "missing", "mcp": "missing"}


def test_the_hashes_are_the_ones_taken_before_the_first_session(root: Path) -> None:
    a = _case("sync/a")
    before = fingerprints.hashes(a, root)
    folder = _run(root, "a", skill="sync", script="skills/sync/scripts/run.py")
    _put(root / "plugin/skills/sync/references/r.md", "edited during the run\n")
    _put(root / "plugin/scripts/helper.py", "# edited during the run\n")
    fingerprints.record([(a, _row("sync/a"), [folder])], root, before)
    assert fingerprints.stale(a, root) == {"-": "stale"}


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
    assert fingerprints.stale(a, root) == {"-": "stale"}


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
    assert data["-"]["first_attempt"] == {"passed": 1, "total": 2}
    assert data["mcp"]["first_attempt"] == {"passed": 1, "total": 1}
    assert (data["-"]["claude_code"], data["-"]["model"]) == ("2.1.304", "m")
    assert "plugin/skills/sync/" in data["-"]["fingerprint"]
    assert "plugin/skills/sync/" not in data["mcp"]["fingerprint"]
    assert "skipped_run" not in data["-"] and str(root) not in text


def test_skip_run_restamps_a_moved_entry_and_a_real_run_clears_it(
    root: Path,
) -> None:
    a = _case("sync/a")
    _passed(root, a, _run(root, "a", skill="sync"))
    assert fingerprints.restamp(a, root) == []  # nothing moved
    _put(root / "plugin/skills/sync/references/r.md", "changed\n")
    assert fingerprints.restamp(a, root) == ["-"]
    assert fingerprints.stale(a, root) == {}
    entry = fingerprints.load(root, "sync/a")["-"]
    assert entry["skipped_run"] == ["plugin/skills/sync/"]
    assert fingerprints.over_plugin(entry) == ["plugin/skills/sync/"]
    # a later re-stamp keeps the keys the earlier one moved past
    _edit(root / "evals/cases/sync/a.yaml")
    assert fingerprints.restamp(a, root) == ["-"]
    assert fingerprints.load(root, "sync/a")["-"]["skipped_run"] == [
        "evals/cases/sync/a.yaml",
        "plugin/skills/sync/",
    ]
    _passed(root, a, _run(root, "a", skill="sync"))
    assert "skipped_run" not in fingerprints.load(root, "sync/a")["-"]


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


def _repo(tmp_path: Path) -> Path:
    base = tmp_path / "cmd"
    shutil.copytree(
        ROOT / "plugin", base / "plugin", ignore=shutil.ignore_patterns("__pycache__")
    )
    _put(base / "evals/fixtures/app/README.md", "# App\n")
    shutil.copy(ROOT / "evals/harness.json", base / "evals/harness.json")
    (base / "evals/stub-states").mkdir()
    shutil.copy(ROOT / "evals/stub-states/empty.json", base / "evals/stub-states/")
    case = "plugins: [plugin]\nfixture: app\nstub_state: empty\n"
    case += "developer:\n  - say: hello\ngraders:\n  - {type: files, none: true}\n"
    for name, status in (("sync/a", "active"), ("sync/b", "active")):
        _put(base / f"evals/cases/{name}.yaml", f"status: {status}\n{case}")
    _put(base / "evals/cases/sync/c.yaml", f"status: pending\n{case}")
    return base


def _cmd(repo: Path, argv: List[str]) -> Any:
    out = io.StringIO()
    code = run_evals.main(argv, root=repo, environ={}, stdout=out)
    return code, json.loads(out.getvalue())


def _edit(case_file: Path) -> None:
    _put(case_file, case_file.read_text(encoding="utf-8") + "# edited\n")


def _pass_all(repo: Path) -> None:
    for name in ("sync/a", "sync/b"):
        _passed(repo, _case(name), _run(repo, name))


def test_check_passes_when_every_active_case_is_fresh(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _pass_all(repo)
    assert _cmd(repo, ["check"]) == (0, {"exit_code": 0})


def test_check_lists_stale_and_missing_paths_with_the_command_that_runs_them(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"))
    _edit(repo / "evals/cases/sync/a.yaml")
    code, out = _cmd(repo, ["check"])
    assert code == 1
    assert out["stale"] == ["sync/a -"]
    assert out["missing"] == ["sync/b -"]
    assert out["run"] == "make evals"


def test_check_writes_each_stale_and_missing_case_to_the_job_summary(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"))
    _edit(repo / "evals/cases/sync/a.yaml")
    summary = tmp_path / "summary.md"
    environ = {"GITHUB_STEP_SUMMARY": str(summary)}
    code = run_evals.main(["check"], root=repo, environ=environ, stdout=io.StringIO())
    assert code == 1
    assert summary.read_text(encoding="utf-8").splitlines() == [
        "- stale: `sync/a -`",
        "- missing: `sync/b -`",
        "Run `make evals` to run only these.",
    ]


def test_check_lists_a_result_of_another_claude_code_and_still_passes(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _pass_all(repo)
    _passed(repo, _case("sync/a"), _run(repo, "a"), claude_code=["2.0.1"])
    assert _cmd(repo, ["check"]) == (
        0,
        {"exit_code": 0, "other_claude_code": ["sync/a - (2.0.1)"]},
    )


def test_check_lists_skipped_runs_and_an_unreadable_result_is_exit_2(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _pass_all(repo)
    _edit(repo / "evals/cases/sync/a.yaml")
    code, out = _cmd(repo, ["skip-run", "--case", "sync/a"])
    assert (code, out["skipped_run"]) == (0, ["sync/a -"])
    assert _cmd(repo, ["check"]) == (0, {"exit_code": 0, "skipped_run": ["sync/a -"]})
    summary = tmp_path / "summary.md"
    environ = {"GITHUB_STEP_SUMMARY": str(summary)}
    run_evals.main(["check"], root=repo, environ=environ, stdout=io.StringIO())
    assert summary.read_text(encoding="utf-8") == "- skipped_run: `sync/a -`\n"
    _put(repo / "plugin/.claude-plugin/plugin.json", "{}\n")
    code, out = _cmd(repo, ["skip-run", "--case", "sync/b"])
    assert (code, out["skipped_run"]) == (0, ["sync/b -"])
    # a re-stamp over a plugin change is listed apart, naming what it skipped
    summary.unlink()
    run_evals.main(["check"], root=repo, environ=environ, stdout=io.StringIO())
    assert summary.read_text(encoding="utf-8").splitlines()[:3] == [
        "- stale: `sync/a -`",
        "- skipped_run_over_plugin: `sync/b - (plugin/.claude-plugin/plugin.json)`",
        "- skipped_run: `sync/a -`",
    ]
    for broken in ("{", '{"-": null}', '{"-": {}}'):
        _put(repo / "evals/results/sync/b.json", broken)
        code, out = _cmd(repo, ["check"])
        assert code == 2 and "evals/results/sync/b.json" in out["error"]


def test_skip_run_drops_the_results_of_cases_that_are_gone(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _pass_all(repo)
    (repo / "evals/cases/sync/b.yaml").unlink()
    assert _cmd(repo, ["skip-run"])[0] == 0
    assert not (repo / "evals/results/sync/b.json").exists()
    assert (repo / "evals/results/sync/a.json").exists()


def test_with_no_selection_only_stale_and_missing_cases_are_listed(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _passed(repo, _case("sync/a"), _run(repo, "a"))
    code, out = _cmd(repo, ["--list"])
    assert code == 0
    assert [c["name"] for c in out["cases"]] == ["sync/b", "sync/c"]
    code, out = _cmd(repo, ["--list", "--case", "sync/a"])
    assert [c["name"] for c in out["cases"]] == ["sync/a"]


@pytest.mark.parametrize("flag", [["--repeat", "3"], ["--release"]])
def test_repeat_and_release_list_every_case_also_fresh_ones(
    tmp_path: Path, flag: List[str]
) -> None:
    repo = _repo(tmp_path)
    _pass_all(repo)
    code, out = _cmd(repo, ["--list", *flag])
    assert code == 0
    assert [c["name"] for c in out["cases"]] == ["sync/a", "sync/b", "sync/c"]


def test_skip_run_on_a_broken_fixture_is_exit_2_not_a_traceback(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _pass_all(repo)
    _put(repo / "evals/fixtures/app/_fixture.json", "{")
    code, out = _cmd(repo, ["skip-run"])
    assert code == 2 and "_fixture.json" in json.dumps(out)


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
