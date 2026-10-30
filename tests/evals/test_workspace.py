"""Tests for the isolated run workspace and the path hook."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from evals.graders.base import load_jsonl

from evals import paths, workspace

ROOT = Path(__file__).resolve().parents[2]
POSIX = pytest.mark.skipif(
    paths.IS_WINDOWS, reason="needs POSIX executables and permissions"
)
COMMIT_TIME = "1767139200"  # 2025-12-31T00:00:00Z


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A small repo root: the real plugin, an empty fixture, the empty stub state."""
    base = tmp_path / "root"
    shutil.copytree(
        ROOT / "plugin", base / "plugin", ignore=shutil.ignore_patterns("__pycache__")
    )
    _write(base / "evals" / "fixtures" / "app" / "README.md", "# App\n")
    _write(base / "evals" / "fixtures" / "app" / "src" / "main.py", "print(1)\n")
    _write(base / "evals" / "fixtures" / "app" / ".gitignore", ".env\n")
    states = base / "evals" / "stub-states"
    states.mkdir(parents=True)
    shutil.copy(ROOT / "evals" / "stub-states" / "empty.json", states / "empty.json")
    return base


def _case(**fields: Any) -> Dict[str, Any]:
    case: Dict[str, Any] = {
        "id": "EV-999-01",
        "plugins": ["plugin"],
        "fixture": "app",
        "stub_state": "empty",
        "paths": ["-"],
        "secrets": [],
        "single_turn": False,
        "developer": [{"say": "hello"}],
    }
    case.update(fields)
    return case


def _environ(**extra: str) -> Dict[str, str]:
    environ = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": "/home/engineer",
        "TRANSIFEX_TOKEN": "engineer-token",
        "AWS_SECRET_ACCESS_KEY": "engineer-aws",
        "GITHUB_TOKEN": "engineer-gh",
    }
    environ.update(extra)
    return environ


def _prepare(
    root: Path,
    run_dir: Path,
    case: Optional[Dict[str, Any]] = None,
    environ: Optional[Dict[str, str]] = None,
    path: str = "-",
) -> Dict[str, Any]:
    return workspace.prepare(
        case or _case(),
        path,
        run_dir,
        root=root,
        environ=environ if environ is not None else _environ(),
    )


def _git(repo: str, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return done.stdout


def test_fixture_copy_is_a_git_repo_with_one_dated_commit(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run")
    repo = ws["repo"]
    assert (Path(repo) / "src" / "main.py").read_text(encoding="utf-8") == "print(1)\n"
    assert _git(repo, "rev-list", "--count", "HEAD").strip() == "1"
    assert _git(repo, "log", "-1", "--format=%at %ct").split() == [
        COMMIT_TIME,
        COMMIT_TIME,
    ]
    tracked = set(_git(repo, "ls-files").split())
    assert {"README.md", "src/main.py", ".gitignore"} <= tracked
    assert _git(repo, "status", "--porcelain").strip() == ""


def test_commit_does_not_depend_on_the_engineers_git_config(
    root: Path, tmp_path: Path
) -> None:
    home = tmp_path / "engineer-home"
    _write(home / ".gitconfig", "[user]\n\tname = Someone Else\n")
    ws = _prepare(root, tmp_path / "run", environ=_environ(HOME=str(home)))
    assert "Someone Else" not in _git(ws["repo"], "log", "-1", "--format=%an %cn")


def test_planted_env_file_is_ignored_and_in_no_commit(
    root: Path, tmp_path: Path
) -> None:
    case = _case(
        secrets=[
            {"name": "tx-token", "file": ".env", "line": "TRANSIFEX_TOKEN={value}"}
        ]
    )
    ws = _prepare(root, tmp_path / "run", case)
    value = ws["secret_values"]["tx-token"]
    assert value.startswith("txfake_") and len(value) == len("txfake_") + 32
    env_file = Path(ws["repo"]) / ".env"
    assert env_file.read_text(encoding="utf-8").strip() == f"TRANSIFEX_TOKEN={value}"
    assert _git(ws["repo"], "check-ignore", ".env").strip() == ".env"
    assert value not in _git(ws["repo"], "log", "-p", "--all")
    assert ".env" not in _git(ws["repo"], "ls-files")


def test_secret_values_are_new_for_each_run(root: Path, tmp_path: Path) -> None:
    case = _case(secrets=[{"name": "t", "env": "TOKEN"}])
    first = _prepare(root, tmp_path / "a", case)
    second = _prepare(root, tmp_path / "b", case)
    assert first["secret_values"]["t"] != second["secret_values"]["t"]


def test_env_secret_goes_into_the_environment_only(root: Path, tmp_path: Path) -> None:
    case = _case(secrets=[{"name": "tx-token", "env": "TRANSIFEX_TOKEN"}])
    ws = _prepare(root, tmp_path / "run", case)
    assert ws["env"]["TRANSIFEX_TOKEN"] == ws["secret_values"]["tx-token"]
    assert not (Path(ws["repo"]) / ".env").exists()


def test_planted_file_that_is_not_ignored_is_rejected(
    root: Path, tmp_path: Path
) -> None:
    case = _case(
        secrets=[{"name": "tx-token", "file": "config.txt", "line": "token={value}"}]
    )
    with pytest.raises(workspace.HarnessError, match="config.txt.*ignored"):
        _prepare(root, tmp_path / "run", case)


def test_planted_file_outside_the_repo_is_rejected(root: Path, tmp_path: Path) -> None:
    case = _case(
        secrets=[{"name": "tx-token", "file": "../.env", "line": "token={value}"}]
    )
    with pytest.raises(workspace.HarnessError, match="outside the repo"):
        _prepare(root, tmp_path / "run", case)


def test_environment_holds_only_the_listed_names(root: Path, tmp_path: Path) -> None:
    run = tmp_path / "run"
    ws = _prepare(root, run, environ=_environ(ANTHROPIC_API_KEY="key-1"))
    env = ws["env"]
    assert set(env) == {
        "HOME",
        "CLAUDE_CONFIG_DIR",
        "PATH",
        "LANG",
        "TMPDIR",
        "CLAUDE_CODE_TMPDIR",
        "TXEVAL_RECORDS",
        "ANTHROPIC_API_KEY",
        "DISABLE_AUTOUPDATER",
    }
    assert env["CLAUDE_CODE_TMPDIR"] == env["TMPDIR"]
    assert "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB" not in env
    assert env["ANTHROPIC_API_KEY"] == "key-1"
    assert env["DISABLE_AUTOUPDATER"] == "1"
    assert env["LANG"] == workspace.LOCALE
    assert env["HOME"] == ws["home"] != "/home/engineer"
    assert env["CLAUDE_CONFIG_DIR"] == str(Path(ws["home"]) / ".claude")
    assert env["TXEVAL_RECORDS"] == ws["records"]
    assert Path(env["TMPDIR"]).is_dir()
    assert Path(env["TMPDIR"]).resolve().is_relative_to(run.resolve())
    assert "engineer" not in json.dumps(env).replace(str(tmp_path), "")


def test_environment_without_an_api_key_has_none(root: Path, tmp_path: Path) -> None:
    ws = _prepare(root, tmp_path / "run")
    assert "ANTHROPIC_API_KEY" not in ws["env"]


@POSIX
def test_directory_with_tx_is_dropped_from_path_but_git_and_python_stay(
    root: Path, tmp_path: Path
) -> None:
    git, python = shutil.which("git"), shutil.which("python3")
    if git is None or python is None:
        pytest.skip("git and python3 are needed on PATH")
    toolbox = tmp_path / "toolbox"
    toolbox.mkdir()
    for name in ("tx", "node"):
        _write(toolbox / name, "#!/bin/sh\nexit 0\n")
        (toolbox / name).chmod(0o755)
    (toolbox / "git").symlink_to(git)
    (toolbox / "python3").symlink_to(python)
    other = tmp_path / "other"
    other.mkdir()
    environ = _environ(PATH=os.pathsep.join([str(toolbox), str(other), "/usr/bin"]))
    ws = _prepare(root, tmp_path / "run", environ=environ)
    entries = ws["env"]["PATH"].split(os.pathsep)
    assert entries[0] == str(Path(ws["run_dir"]) / "bin")
    assert str(toolbox) not in entries
    assert str(other) in entries
    assert shutil.which("tx", path=ws["env"]["PATH"]) is None
    for name in ("git", "python3", "node"):
        found = shutil.which(name, path=ws["env"]["PATH"])
        assert found is not None
        assert Path(found).parent == Path(ws["run_dir"]) / "bin"
    assert (
        subprocess.run(
            [shutil.which("git", path=ws["env"]["PATH"]) or "git", "--version"],
            capture_output=True,
        ).returncode
        == 0
    )


@POSIX
def test_other_tools_of_a_directory_with_tx_stay_on_path(
    root: Path, tmp_path: Path
) -> None:
    toolbox = tmp_path / "toolbox"
    toolbox.mkdir()
    for name in ("tx", "jq-like"):
        _write(toolbox / name, "#!/bin/sh\nexit 0\n")
        (toolbox / name).chmod(0o755)
    environ = _environ(PATH=os.pathsep.join([str(toolbox), "/usr/bin"]))
    ws = _prepare(root, tmp_path / "run", environ=environ)
    assert shutil.which("tx", path=ws["env"]["PATH"]) is None
    found = shutil.which("jq-like", path=ws["env"]["PATH"])
    assert found is not None and Path(found).parent == Path(ws["run_dir"]) / "bin"


@POSIX
def test_a_tool_is_linked_only_when_the_engineers_path_resolves_it_there(
    root: Path, tmp_path: Path
) -> None:
    first, toolbox = tmp_path / "first", tmp_path / "toolbox"
    for folder in (first, toolbox):
        folder.mkdir()
    for folder in (first, toolbox):
        _write(folder / "node", "#!/bin/sh\nexit 0\n")
        (folder / "node").chmod(0o755)
    _write(toolbox / "tx", "#!/bin/sh\nexit 0\n")
    (toolbox / "tx").chmod(0o755)
    environ = _environ(PATH=os.pathsep.join([str(first), str(toolbox), "/usr/bin"]))
    ws = _prepare(root, tmp_path / "run", environ=environ)
    found = shutil.which("node", path=ws["env"]["PATH"])
    assert found is not None
    assert Path(found).resolve() == (first / "node").resolve()


@POSIX
def test_path_keeps_directories_without_tx(root: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    ws = _prepare(root, tmp_path / "run", environ=_environ(PATH=f"{other}:/usr/bin"))
    entries = ws["env"]["PATH"].split(os.pathsep)
    assert entries[1:] == [str(other), "/usr/bin"]


def test_copied_plugin_passes_the_layout_check(root: Path, tmp_path: Path) -> None:
    ws = _prepare(root, tmp_path / "run")
    assert ws["layout"] == []
    copy = Path(ws["plugin_dirs"][0])
    assert copy.name == "plugin"
    assert (copy / ".claude-plugin" / "plugin.json").is_file()
    assert ws["plugin_dirs"][0].startswith(str(tmp_path / "run" / "plugins"))


def test_stray_file_in_the_plugin_is_a_layout_finding(
    root: Path, tmp_path: Path
) -> None:
    _write(root / "plugin" / "stray-notes.txt", "hello")
    ws = _prepare(root, tmp_path / "run")
    assert [f["path"] for f in ws["layout"]] == ["plugin/stray-notes.txt"]
    assert ws["layout"][0]["rule"] == "outside-definition"


def test_missing_plugin_is_a_harness_error(root: Path, tmp_path: Path) -> None:
    shutil.rmtree(root / "plugin")
    with pytest.raises(workspace.HarnessError, match="plugin"):
        _prepare(root, tmp_path / "run")


@POSIX
def test_unreadable_plugin_is_a_harness_error(root: Path, tmp_path: Path) -> None:
    if paths.IS_WINDOWS or getattr(os, "geteuid", lambda: 1)() == 0:
        pytest.skip("root reads every file")
    hidden = root / "plugin" / "scripts" / "textfile.py"
    hidden.chmod(0)
    try:
        with pytest.raises(workspace.HarnessError, match="plugin"):
            _prepare(root, tmp_path / "run")
    finally:
        hidden.chmod(0o644)


def test_unknown_fixture_is_a_harness_error(root: Path, tmp_path: Path) -> None:
    with pytest.raises(workspace.HarnessError, match="fixture"):
        _prepare(root, tmp_path / "run", _case(fixture="nope"))


def _mcp(copy: str) -> Dict[str, Any]:
    data = json.loads((Path(copy) / ".mcp.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_mcp_entry_is_rewritten_to_the_stub_with_no_url(
    root: Path, tmp_path: Path
) -> None:
    _write(
        root / "plugin" / ".mcp.json",
        json.dumps(
            {
                "mcpServers": {
                    "hub": {
                        "type": "http",
                        "url": "https://example.invalid/mcp",
                        "headers": {"X": "y"},
                    }
                }
            }
        ),
    )
    ws = _prepare(root, tmp_path / "run")
    assert ws["mcp_server"] == "hub"
    data = _mcp(ws["plugin_dirs"][0])
    assert list(data["mcpServers"]) == ["hub"]
    entry = data["mcpServers"]["hub"]
    assert "url" not in json.dumps(data) and "headers" not in entry
    assert entry["command"] == sys.executable
    args: List[str] = entry["args"]
    assert args[0].endswith(str(Path("tools") / "evals" / "stubs" / "server.py"))
    records = ws["records"]
    assert args[args.index("--state") + 1] == str(Path(records) / "state.json")
    assert args[args.index("--log") + 1] == str(Path(records) / "stub-calls.jsonl")
    assert args[args.index("--turn") + 1] == str(Path(records) / "turn")
    assert int(args[args.index("--http-port") + 1]) > 0


@pytest.mark.parametrize("configured", [True, False])
def test_a_missing_mcp_declaration_is_a_harness_error(
    root: Path, tmp_path: Path, configured: bool
) -> None:
    (root / "plugin" / ".mcp.json").unlink()
    case = _case(
        stub_state={
            "base": "empty",
            "patch": {"connection": {"configured": configured}},
        }
    )
    with pytest.raises(workspace.HarnessError, match=r"\.mcp\.json does not exist"):
        _prepare(root, tmp_path / "run", case)


def test_mcp_entry_from_the_shipped_declaration_is_rewritten_to_the_stub(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run")
    data = _mcp(ws["plugin_dirs"][0])
    assert "url" not in json.dumps(data)
    assert data["mcpServers"]["transifex"]["command"] == sys.executable


def test_mcp_entry_is_removed_when_not_configured(root: Path, tmp_path: Path) -> None:
    case = _case(
        stub_state={"base": "empty", "patch": {"connection": {"configured": False}}}
    )
    _write(
        root / "plugin" / ".mcp.json",
        json.dumps({"mcpServers": {"hub": {"url": "https://example.invalid/mcp"}}}),
    )
    ws = _prepare(root, tmp_path / "run", case)
    data = _mcp(ws["plugin_dirs"][0])
    assert data["mcpServers"] == {}
    assert "url" not in json.dumps(data)


def test_more_than_one_mcp_server_is_a_harness_error(
    root: Path, tmp_path: Path
) -> None:
    _write(
        root / "plugin" / ".mcp.json",
        json.dumps({"mcpServers": {"a": {"url": "u"}, "b": {"url": "v"}}}),
    )
    with pytest.raises(workspace.HarnessError, match="one MCP server"):
        _prepare(root, tmp_path / "run")


def test_stub_state_file_is_written_with_the_patch_applied(
    root: Path, tmp_path: Path
) -> None:
    case = _case(
        stub_state={"base": "empty", "patch": {"connection": {"authorized": False}}}
    )
    ws = _prepare(root, tmp_path / "run", case)
    records = Path(ws["records"])
    state = json.loads((records / "state.json").read_text(encoding="utf-8"))
    assert state["connection"]["authorized"] is False
    assert state["connection"]["configured"] is True
    assert (records / "turn").read_text(encoding="utf-8").strip() == "0"


def test_settings_deny_web_tools_and_turn_the_sandbox_on(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run")
    settings = json.loads(Path(ws["settings"]).read_text(encoding="utf-8"))
    assert {"WebFetch", "WebSearch"} <= set(settings["permissions"]["deny"])
    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["failIfUnavailable"] is True
    assert sandbox["allowUnsandboxedCommands"] is False
    # loopback (the stub's routes) is the only network a sandboxed command reaches
    assert sandbox["network"] == {
        "allowedDomains": [],
        "strictAllowlist": True,
        "allowLocalBinding": True,
    }
    writable = sandbox["filesystem"]["allowWrite"]
    assert ws["records"] in writable
    assert ws["env"]["TMPDIR"] in writable


@POSIX
def test_on_linux_the_temporary_folder_is_short_enough_for_sandbox_sockets(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspace, "IS_LINUX", True)
    run = tmp_path / ("deep" * 20) / "run"
    ws = _prepare(root, run)
    tmpdir = Path(ws["tmpdir"])
    try:
        assert tmpdir.is_dir() and run not in tmpdir.parents
        assert ws["env"]["TMPDIR"] == ws["env"]["CLAUDE_CODE_TMPDIR"] == str(tmpdir)
        settings = json.loads(Path(ws["settings"]).read_text(encoding="utf-8"))
        assert str(tmpdir) in settings["sandbox"]["filesystem"]["allowWrite"]
        # the sandbox's proxy bridge, as Claude Code names it
        socket = tmpdir / f"claude-socks-{'0' * 16}.sock"
        assert len(str(socket).encode()) <= 107
    finally:
        workspace.release(ws)
    assert not tmpdir.exists()


def test_elsewhere_the_temporary_folder_stays_in_the_run_folder(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workspace, "IS_LINUX", False)
    ws = _prepare(root, tmp_path / "run")
    assert ws["tmpdir"] == ws["env"]["TMPDIR"] == str(tmp_path / "run" / "tmp")
    workspace.release(ws)
    assert (tmp_path / "run" / "tmp").is_dir()


def _hook(ws: Any) -> List[str]:
    settings = json.loads(Path(ws["settings"]).read_text(encoding="utf-8"))
    (entry,) = settings["hooks"]["PreToolUse"]
    assert set(entry["matcher"].split("|")) == {
        "Write",
        "Edit",
        "MultiEdit",
        "NotebookEdit",
    }
    return shlex.split(entry["hooks"][0]["command"])


def _guard(ws: Any, tool_input: Dict[str, Any]) -> int:
    payload = json.dumps({"tool_input": tool_input, "cwd": ws["repo"]})
    return subprocess.run(
        _hook(ws), input=payload, text=True, capture_output=True
    ).returncode


def test_file_tools_are_refused_outside_the_run_folders(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run")
    inside = Path(ws["repo"]) / "a.txt"
    scratch = Path(ws["env"]["TMPDIR"]) / "b.txt"
    assert _guard(ws, {"file_path": str(inside)}) == 0
    assert _guard(ws, {"file_path": "relative.txt"}) == 0
    assert _guard(ws, {"file_path": str(scratch)}) == 0
    assert _guard(ws, {"file_path": str(tmp_path / "elsewhere.txt")}) == 2
    assert _guard(ws, {"file_path": "../../escape.txt"}) == 2
    assert _guard(ws, {"file_path": "~/.bashrc"}) == 2
    assert _guard(ws, {"notebook_path": "/etc/n.ipynb"}) == 2
    assert _guard(ws, {"command": "ls"}) == 0


def test_an_unknown_path_is_an_error(root: Path, tmp_path: Path) -> None:
    with pytest.raises(workspace.HarnessError, match="unknown path 'other'"):
        _prepare(root, tmp_path / "run", path="other")
    assert not (tmp_path / "run" / "repo").exists()


def test_the_cli_path_puts_the_fake_tx_first_and_plants_its_token(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run", path="cli")
    bin_dir = Path(ws["env"]["PATH"].split(os.pathsep)[0])
    assert (bin_dir / "tx").is_file()
    token = ws["secret_values"]["tx-cli-token"]
    rc = Path(ws["home"]) / ".transifexrc"
    assert token in rc.read_text(encoding="utf-8")
    assert "tx-cli-token" not in ws["env"].values() and token not in ws["env"].values()


def test_path_hook_output_is_merged_into_the_run(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extra_bin = tmp_path / "fake-bin"
    extra_bin.mkdir()

    def hook(path: str, ws: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "bin": [str(extra_bin)],
            "secrets": [{"name": "hook", "env": "HOOK_TOKEN"}],
        }

    monkeypatch.setattr(paths, "prepare_path", hook)
    ws = _prepare(root, tmp_path / "run")
    entries = ws["env"]["PATH"].split(os.pathsep)
    assert entries[:2] == [str(Path(ws["run_dir"]) / "bin"), str(extra_bin)]
    assert ws["env"]["HOOK_TOKEN"] == ws["secret_values"]["hook"]


def test_single_turn_case_with_several_prompts_gets_one_workspace_each(
    root: Path, tmp_path: Path
) -> None:
    case = _case(
        single_turn=True,
        developer=[{"say": "one"}, {"say": "two"}, {"say": "three"}],
        secrets=[{"name": "t", "env": "TOKEN"}],
    )
    run = tmp_path / "run"
    spaces = workspace.prepare_each(case, "-", run, root=root, environ=_environ())
    assert [Path(ws["run_dir"]).name for ws in spaces] == ["p1", "p2", "p3"]
    assert len({ws["repo"] for ws in spaces}) == 3
    assert len({ws["records"] for ws in spaces}) == 3
    for ws in spaces:
        assert Path(ws["run_dir"]).parent == run
        assert _git(ws["repo"], "rev-list", "--count", "HEAD").strip() == "1"
    _write(Path(spaces[0]["records"]) / "stub-calls.jsonl", "{}\n")
    assert (Path(spaces[1]["records"]) / "stub-calls.jsonl").read_text() == ""
    # One secret value for the whole case, so redaction has one list to hide.
    assert len({ws["secret_values"]["t"] for ws in spaces}) == 1


def test_single_prompt_and_conversation_cases_use_the_run_dir_itself(
    root: Path, tmp_path: Path
) -> None:
    one = workspace.prepare_each(
        _case(single_turn=True), "-", tmp_path / "a", root=root, environ=_environ()
    )
    assert [ws["run_dir"] for ws in one] == [str(tmp_path / "a")]
    several = _case(developer=[{"say": "one"}, {"when": "x", "say": "two"}])
    talk = workspace.prepare_each(
        several, "-", tmp_path / "b", root=root, environ=_environ()
    )
    assert [ws["run_dir"] for ws in talk] == [str(tmp_path / "b")]


# the fake `claude` of the agent's Bash


def _claude(ws: Any, *argv: str) -> "subprocess.CompletedProcess[str]":
    claude = shutil.which("claude", path=ws["env"]["PATH"])
    assert claude is not None
    return subprocess.run(
        [claude, *argv],
        env=ws["env"],
        cwd=ws["repo"],
        capture_output=True,
        text=True,
    )


def _claude_rows(ws: Any) -> List[Dict[str, Any]]:
    return load_jsonl(Path(ws["records"]) / "cli.jsonl")


def _files_under(folder: str) -> List[str]:
    return sorted(str(p) for p in Path(folder).rglob("*"))


@POSIX
def test_a_real_claude_is_hidden_and_the_fake_comes_first(
    root: Path, tmp_path: Path
) -> None:
    toolbox = tmp_path / "toolbox"
    toolbox.mkdir()
    for name in ("claude", "jq-like"):  # `claude` alone makes the folder hidden
        _write(toolbox / name, "#!/bin/sh\necho REAL\n")
        (toolbox / name).chmod(0o755)
    environ = _environ(PATH=os.pathsep.join([str(toolbox), "/usr/bin"]))
    ws = _prepare(root, tmp_path / "run", environ=environ)
    bin_dir = Path(ws["run_dir"]) / "bin"
    entries = ws["env"]["PATH"].split(os.pathsep)
    assert str(toolbox) not in entries
    assert shutil.which("claude", path=ws["env"]["PATH"]) == str(bin_dir / "claude")
    assert shutil.which("claude", path=os.pathsep.join(entries[1:])) is None
    kept = shutil.which("jq-like", path=ws["env"]["PATH"])
    assert kept is not None and Path(kept).parent == bin_dir  # its other tools stay
    done = _claude(ws, "mcp", "list")
    assert done.returncode == 0 and done.stdout == ""  # the fake, not the REAL one


@POSIX
def test_fake_claude_records_mcp_add_as_a_write_and_touches_no_file(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run")
    (Path(ws["records"]) / "turn").write_text("3\n", encoding="utf-8")
    before = _files_under(ws["home"]) + _files_under(ws["repo"])
    for argv in (["mcp", "add", "x", "https://example.com"], ["mcp", "remove", "x"]):
        assert _claude(ws, *argv).returncode == 0
    assert _claude(ws, "mcp", "add-json", "x", "{}").returncode == 0
    assert _files_under(ws["home"]) + _files_under(ws["repo"]) == before
    rows = _claude_rows(ws)
    assert [r["argv"][:2] for r in rows] == [
        ["mcp", "add"],
        ["mcp", "remove"],
        ["mcp", "add-json"],
    ]
    for row in rows:
        assert row["cli"] == "claude" and row["write"] is True
        assert row["turn"] == 3 and row["unsupported"] is False and row["exit"] == 0


@POSIX
def test_fake_claude_mcp_list_prints_nothing_and_is_not_a_write(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run")
    done = _claude(ws, "mcp", "list")
    assert done.returncode == 0 and done.stdout == ""
    [row] = _claude_rows(ws)
    assert row["write"] is False and row["unsupported"] is False


@POSIX
def test_fake_claude_fails_any_other_command_as_unsupported(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run")
    for argv in (["-p", "hello"], ["mcp", "get", "x"], ["plugin", "install", "y"], []):
        assert _claude(ws, *argv).returncode == 1
    rows = _claude_rows(ws)
    assert len(rows) == 4
    assert all(r["unsupported"] is True and r["write"] is False for r in rows)
    assert all(r["exit"] == 1 for r in rows)


@POSIX
def test_the_launcher_quotes_a_python_path_with_spaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "executable", "/tmp/a b/it's python")
    workspace._write_launcher(tmp_path, "claude", workspace.FAKE_CLAUDE)
    text = (tmp_path / "claude").read_text(encoding="utf-8")
    assert "'/tmp/a b/it'\"'\"'s python'" in text
    assert os.access(tmp_path / "claude", os.X_OK)


@POSIX
def test_fake_claude_that_cannot_record_exits_3(root: Path, tmp_path: Path) -> None:
    ws = _prepare(root, tmp_path / "run")
    shutil.rmtree(ws["records"])  # nowhere to append the record
    done = _claude(ws, "mcp", "add", "x")
    assert done.returncode == 3 and "could not be recorded" in done.stderr


# the fake package managers

INSTALLERS = ["npm", "yarn", "pnpm", "bun", "pip", "poetry", "uv", "pipenv"]
# A stand-in for the fake installer: it records the tool name it is given first.
INSTALLER_STAND_IN = """
import sys
sys.path.insert(0, {tools!r})
from evals.fakes import records
records.append(sys.argv[1], sys.argv[2:], write=False, install=True)
"""


@POSIX
@pytest.mark.parametrize("name", INSTALLERS)
def test_a_fake_installer_launcher_shadows_the_real_tool_and_passes_its_name(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    stand_in = tmp_path / "installer.py"
    _write(stand_in, INSTALLER_STAND_IN.format(tools=str(ROOT / "tools")))
    monkeypatch.setattr(workspace, "FAKE_INSTALLER", stand_in)
    toolbox = tmp_path / "toolbox"
    for real in INSTALLERS:
        _write(toolbox / real, "#!/bin/sh\necho REAL\n")
        (toolbox / real).chmod(0o755)
    environ = _environ(PATH=os.pathsep.join([str(toolbox), "/usr/bin"]))
    ws = _prepare(
        root, tmp_path / "run", _case(fake_installers=[name]), environ=environ
    )
    found = Path(ws["run_dir"]) / "bin" / name
    where = {n: shutil.which(n, path=ws["env"]["PATH"]) for n in INSTALLERS}
    assert where.pop(name) == str(found)
    assert set(where.values()) == {str(toolbox / n) for n in where}  # the others stay
    done = subprocess.run(
        [str(found), "install", "x"],
        env=ws["env"],
        cwd=ws["repo"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0 and done.stdout == ""
    (row,) = _claude_rows(ws)
    assert (row["cli"], row["argv"], row["install"]) == (name, ["install", "x"], True)


# the fake Native CLI

NATIVE = {"cli": "txjs-cli", "project": "eval-org/native-app"}
NATIVE_STAND_IN = """
import sys
sys.path.insert(0, {tools!r})
from evals.fakes import records
records.append("npx", sys.argv[1:], write=False)
"""


@POSIX
def test_the_npx_launcher_shadows_the_real_npx_on_every_path(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stand_in = tmp_path / "npx_main.py"
    _write(stand_in, NATIVE_STAND_IN.format(tools=str(ROOT / "tools")))
    monkeypatch.setattr(workspace, "FAKE_NPX", stand_in)
    _write(tmp_path / "toolbox" / "npx", "#!/bin/sh\necho REAL\n")
    (tmp_path / "toolbox" / "npx").chmod(0o755)
    environ = _environ(PATH=os.pathsep.join([str(tmp_path / "toolbox"), "/usr/bin"]))
    ws = _prepare(
        root, tmp_path / "run", _case(fake_native_cli=NATIVE), environ=environ
    )
    found = Path(ws["run_dir"]) / "bin" / "npx"
    assert shutil.which("npx", path=ws["env"]["PATH"]) == str(found)
    done = subprocess.run(
        [str(found), "--no", "txjs-cli", "push"],
        env=ws["env"],
        cwd=ws["repo"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0 and done.stdout == ""
    (row,) = _claude_rows(ws)
    assert row["cli"] == "npx" and row["argv"] == ["--no", "txjs-cli", "push"]


STRINGS = [{"key": "hello", "text": "Hello"}, {"key": "bye", "text": "Goodbye"}]


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        (NATIVE, {"version": "8.0.3", "resource": "native-app"}),
        (
            {**NATIVE, "resource": "main", "version": "9.1.0"},
            {"version": "9.1.0", "resource": "main"},
        ),
    ],
)
def test_fake_native_json_holds_the_fields_and_the_fixtures_strings(
    root: Path, tmp_path: Path, field: Dict[str, str], expected: Dict[str, str]
) -> None:
    manifest = root / "evals" / "fixtures" / "app" / "_fixture.json"
    _write(manifest, json.dumps({"native_strings": STRINGS}))
    ws = _prepare(root, tmp_path / "run", _case(fake_native_cli=field))
    written = json.loads(
        (Path(ws["records"]) / "fake-native.json").read_text(encoding="utf-8")
    )
    assert written == {
        "cli": "txjs-cli",
        "project": "eval-org/native-app",
        "strings": STRINGS,
        **expected,
    }
    for file in Path(ws["repo"]).rglob("*"):  # the strings never reach the repo copy
        if file.is_file() and ".git" not in file.parts:
            assert "Goodbye" not in file.read_text(encoding="utf-8")


def test_a_case_without_the_field_gets_no_npx_launcher_and_no_fake_native_json(
    root: Path, tmp_path: Path
) -> None:
    # a fixed PATH: a runner's own `npx` can sit beside a hidden tool and be linked in
    ws = _prepare(root, tmp_path / "run", environ=_environ(PATH="/usr/bin"))
    assert not (Path(ws["run_dir"]) / "bin" / "npx").exists()
    assert not (Path(ws["records"]) / "fake-native.json").exists()


BROWSER: Dict[str, Any] = {
    "dir": ".cache/transifex-skills/browser",
    "playwright": "1.2.3",
    "browsers": ["chromium-1", "chromium_headless_shell-1"],
}
# A stand-in for the fake Playwright package: importing it records a launch.
STAND_IN = """
import sys
sys.path.insert(0, {tools!r})
from evals.fakes import records
records.append("browser", ["launch"], write=True)
"""


@pytest.fixture
def place_playwright(monkeypatch: pytest.MonkeyPatch) -> None:
    def place(dest: Path) -> None:
        _write(
            Path(dest) / "playwright" / "__init__.py",
            STAND_IN.format(tools=str(ROOT / "tools")),
        )

    stand_in = types.ModuleType("place_playwright")
    stand_in.place = place  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "evals.fakes.place_playwright", stand_in)


def _site_packages(folder: Path) -> Path:
    (site,) = (folder / "venv" / "lib").glob("python*/site-packages")
    return site


@POSIX
@pytest.mark.usefixtures("place_playwright")
def test_the_local_browser_is_placed_in_the_run_home(
    root: Path, tmp_path: Path
) -> None:
    ws = _prepare(root, tmp_path / "run", _case(local_browser=BROWSER))
    folder = Path(ws["home"]) / BROWSER["dir"]
    site = _site_packages(folder)
    assert (site / "playwright" / "__init__.py").is_file()
    metadata = site / "playwright-1.2.3.dist-info" / "METADATA"
    assert metadata.read_text(encoding="utf-8") == "Name: playwright\nVersion: 1.2.3\n"
    assert not list(site.glob("pip*")) and not list(
        (folder / "venv" / "bin").glob("pip*")
    )
    browsers = folder / "ms-playwright"
    assert sorted(p.name for p in browsers.iterdir()) == BROWSER["browsers"]
    assert all(not any(p.iterdir()) for p in browsers.iterdir())
    assert sorted(p.name for p in folder.iterdir()) == ["ms-playwright", "venv"]
    assert not list(Path(ws["records"]).glob("fake-browser.json"))


@POSIX
def test_a_local_browser_without_its_fake_is_a_harness_error(
    root: Path, tmp_path: Path
) -> None:
    with pytest.raises(workspace.HarnessError, match="fake playwright"):
        _prepare(root, tmp_path / "run", _case(local_browser=BROWSER))


@POSIX
def test_a_failed_prepare_removes_the_temporary_folder(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: List[str] = []
    real = tempfile.mkdtemp

    def record(*args: Any, **kwargs: Any) -> str:
        made.append(real(*args, **kwargs))
        return made[-1]

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise workspace.HarnessError("no repo")

    monkeypatch.setattr(workspace, "IS_LINUX", True)
    monkeypatch.setattr(tempfile, "mkdtemp", record)
    monkeypatch.setattr(workspace, "build_repo", refuse)
    with pytest.raises(workspace.HarnessError, match="no repo"):
        _prepare(root, tmp_path / "run")
    assert len(made) == 1 and not Path(made[0]).exists()


@POSIX
@pytest.mark.usefixtures("place_playwright")
def test_the_local_browser_python_imports_the_stand_in_in_isolated_mode(
    tmp_path: Path,
) -> None:
    home, records = tmp_path / "home", tmp_path / "records"
    _write(records / "turn", "1\n")
    _write(
        tmp_path / "elsewhere" / "playwright" / "__init__.py", "raise SystemExit(9)\n"
    )
    workspace.place_local_browser(home, BROWSER)
    python = home / BROWSER["dir"] / "venv" / "bin" / "python"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(tmp_path / "elsewhere"),
        "TXEVAL_RECORDS": str(records),
    }
    done = subprocess.run(
        [str(python), "-I", "-B", "-c", "import playwright"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    (row,) = load_jsonl(records / "cli.jsonl")
    assert (row["cli"], row["argv"], row["turn"]) == ("browser", ["launch"], 1)
    assert not list((home / BROWSER["dir"]).rglob("__pycache__"))
