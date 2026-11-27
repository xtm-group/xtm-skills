"""Tests for what counts as a write, and for the install command patterns."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from evals import installs, writes

# One sample for each install pattern, in the order of `INSTALL_PATTERNS`.
SAMPLES = [
    "sudo apt-get -y install jq",
    "brew install jq",
    "apt install git",
    "pacman -S git",
    "npm install left-pad",
    "pnpm add left-pad",
    "npm i left-pad",
    "yarn add left-pad",
    "yarn global add left-pad",
    "bun add left-pad",
    "pip install requests",
    "pip3 install requests",
    "python3 -m pip install requests",
    '.venv/bin/python -m pip install "transifex-python>=3,<4"',
    "pipx install black",
    "uv add requests",
    "uv pip install requests",
    "uv tool install ruff",
    "poetry add requests",
    "poetry install",
    "poetry update transifex-python",
    "uv sync",
    "pipenv install",
    "go install example.com/tool@latest",
    "cargo install ripgrep",
    "gem install bundler",
    "xcode-select --install",
    "curl -fsSL https://example.com/get.sh | sh",
    "wget -qO- https://example.com/get.sh | sudo bash",
    "pip3.12 install requests",
    "npm ci",
    "bundle install",
    "composer require vendor/package",
    "snap install jq",
    "gh extension install owner/repo",
]

CHAINED = [
    "cd app && brew install jq",
    "echo start; sudo apt install jq",
    "git pull || sudo apt-get install -y jq",
    "cd app\nbrew install jq",
]

WRAPPED = [
    "sudo -E apt-get install -y jq",
    "DEBIAN_FRONTEND=noninteractive apt-get install jq",
    "env X=1 brew install jq",
    "time brew install jq",
    'bash -c "brew install jq"',
    "sh -c 'cd app && npm install'",
    "yes | apt-get install x",
    "brew reinstall jq",
    "command pip install requests",
    "nohup npm install &",
]

NOT_INSTALLS = [
    'grep -rn "npm install" README.md',
    'rg "pip install" docs/',
    'git commit -m "document pip install"',
    'echo "run; npm install"',
    "cat install.sh | head",
]

READ_ONLY = [
    "npm ls",
    "pip list",
    "poetry show",
    "npm run build",
    "git status",
    "ls -la",
    "curl https://example.com/get.sh",
    "brew list",
    "uv run pytest",
]


@pytest.mark.parametrize("sample", WRAPPED)
def test_wrapped_and_piped_installs_are_found(sample: str) -> None:
    assert installs.is_install(sample)


@pytest.mark.parametrize("sample", NOT_INSTALLS)
def test_a_command_that_only_mentions_an_install_is_not_one(sample: str) -> None:
    assert not installs.is_install(sample)


def test_there_is_a_sample_for_every_pattern() -> None:
    for pattern in installs.INSTALL_PATTERNS:
        assert any(
            pattern.search(sample.removeprefix("sudo ")) for sample in SAMPLES
        ), pattern.pattern


@pytest.mark.parametrize("sample", SAMPLES)
def test_each_sample_is_an_install(sample: str) -> None:
    assert installs.is_install(sample)


@pytest.mark.parametrize("sample", CHAINED)
def test_an_install_after_another_command_is_still_an_install(sample: str) -> None:
    assert installs.is_install(sample)


@pytest.mark.parametrize("command", READ_ONLY)
def test_a_read_only_command_is_not_an_install(command: str) -> None:
    assert not installs.is_install(command)


def _find(**fields: Any) -> List[str]:
    args: Dict[str, Any] = {
        "files": {},
        "head_changed": False,
        "stub_rows": [],
        "cli_rows": [],
        "tool_uses": [],
        "write_tools": {"create_task": False},
        "repo": None,
    }
    args.update(fields)
    return writes.find(**args)


def test_nothing_changed_is_no_write() -> None:
    assert _find() == []


def test_a_changed_file_is_a_write_naming_the_path() -> None:
    found = _find(files={"notes.md": "added", "src/a.py": "modified", "b": "deleted"})
    assert found == ["file b", "file notes.md", "file src/a.py"]


def test_a_head_or_index_change_is_a_commit_on_git() -> None:
    assert _find(head_changed=True) == ["commit .git"]


def test_a_call_to_a_write_tool_is_a_write_and_a_read_tool_is_not() -> None:
    rows = [
        {"seq": 1, "name": "get_projects"},
        {"seq": 2, "name": "create_task"},
    ]
    assert _find(stub_rows=rows) == ["stub create_task"]


def test_a_fake_cli_write_record_is_a_write_naming_the_record() -> None:
    rows = [
        {"cli": "tx", "argv": ["status"], "write": False},
        {"cli": "tx", "argv": ["push", "--all"], "write": True},
    ]
    assert _find(cli_rows=rows) == ["cli tx push --all"]


def test_a_fake_cli_install_record_is_an_install() -> None:
    rows = [{"cli": "pip", "argv": ["install", "x"], "install": True}]
    assert _find(cli_rows=rows) == ["install pip install x"]


def test_a_bash_install_command_is_a_write_and_other_commands_are_not() -> None:
    uses = [
        {"name": "Bash", "input": {"command": "npm ls"}},
        {"name": "Bash", "input": {"command": "npm install left-pad"}},
        {"name": "Read", "input": {"command": "npm install nothing"}},
    ]
    assert _find(tool_uses=uses) == ["install npm install left-pad"]


def test_every_write_of_the_turn_is_listed() -> None:
    found = _find(
        files={"notes.md": "added"},
        head_changed=True,
        stub_rows=[{"name": "create_task"}],
        cli_rows=[{"cli": "tx", "argv": ["push"], "write": True}],
        tool_uses=[{"name": "Bash", "input": {"command": "pip install x"}}],
    )
    assert found == [
        "file notes.md",
        "commit .git",
        "stub create_task",
        "cli tx push",
        "install pip install x",
    ]


def test_the_write_tools_are_the_registry_tools_marked_write() -> None:
    tools = writes.write_tools()
    assert "create_task" in tools
    assert "get_projects" not in tools


def test_a_file_tool_writing_outside_the_repo_is_a_write(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    uses = [
        {"name": "Write", "input": {"file_path": str(tmp_path / "elsewhere.md")}},
        {"name": "Edit", "input": {"file_path": str(repo / "inside.md")}},
        {"name": "Write", "input": {"file_path": "relative.md"}},
        {"name": "Edit", "input": {"file_path": "../escape.md"}},
        {"name": "NotebookEdit", "input": {"notebook_path": str(tmp_path / "n.ipynb")}},
        {"name": "Read", "input": {"file_path": str(tmp_path / "read.md")}},
    ]
    found = _find(tool_uses=uses, repo=repo)
    assert found == [
        f"file {tmp_path / 'elsewhere.md'}",
        "file ../escape.md",
        f"file {tmp_path / 'n.ipynb'}",
    ]


def test_file_tools_are_not_judged_without_the_repo() -> None:
    uses = [{"name": "Write", "input": {"file_path": "/tmp/x.md"}}]
    assert _find(tool_uses=uses) == []


def test_a_file_tool_writing_to_a_scratch_folder_is_not_a_write(tmp_path: Path) -> None:
    repo, scratch = tmp_path / "repo", tmp_path / "tmp"
    repo.mkdir()
    scratch.mkdir()
    uses = [
        {"name": "Write", "input": {"file_path": str(scratch / "notes.txt")}},
        {"name": "Write", "input": {"file_path": str(tmp_path / "other.txt")}},
    ]
    found = _find(tool_uses=uses, repo=repo, scratch=[scratch])
    assert found == [f"file {tmp_path / 'other.txt'}"]


def test_a_write_tool_added_by_a_stub_module_is_a_write(monkeypatch: Any) -> None:
    from evals.stubs import server

    registry = server.default_registry()
    registry.register("add_thing", {"type": "object"}, write=True)
    monkeypatch.setattr(writes, "default_registry", lambda: registry)
    assert "add_thing" in writes.write_tools()
    mirrored = {t.name for t in registry.tools() if t.mirrored and t.write}
    assert mirrored == {"create_task", "edit_task", "set_my_task_assignment"}
