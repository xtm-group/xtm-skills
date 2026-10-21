"""Unit tests for the shared `tx` CLI detection and configuration check."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
import tx_cli_core
from tx_cli_core import (
    DEFAULT_HOST,
    INSTALL_COMMAND,
    MIN_VERSION,
    RELEASES_LINK,
    UPDATE_SINCE,
    config_status,
    detect,
)

FAKE_TOKEN = "1/fake-token-0000000000000000000000000000"
POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX install folder")


def _repo(tmp_path: Path, config: Optional[str] = None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    if config is not None:
        (repo / ".tx").mkdir()
        (repo / ".tx" / "config").write_bytes(config.encode("utf-8"))
    return repo


def _home(tmp_path: Path, rc: Optional[bytes] = None) -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True)
    if rc is not None:
        (home / ".transifexrc").write_bytes(rc)
    return home


def _config(host: str = DEFAULT_HOST) -> str:
    return f"[main]\nhost = {host}\n\n[o:acme:p:app:r:app-json]\nfile_filter = locales/<lang>.json\n"


def _rc(host: str = DEFAULT_HOST, token: str = FAKE_TOKEN) -> bytes:
    text = (
        f"[{host}]\nrest_hostname = https://rest.api.transifex.com\ntoken = {token}\n"
    )
    return text.encode("utf-8")


# config_status


def test_no_config_reads_the_token_under_the_default_host(tmp_path: Path) -> None:
    result = config_status(_repo(tmp_path), _home(tmp_path, _rc()), {})
    assert result == {"config_file": False, "token": True}


def test_no_config_and_no_rc_has_nothing(tmp_path: Path) -> None:
    result = config_status(_repo(tmp_path), _home(tmp_path), {})
    assert result == {"config_file": False, "token": False}


def test_config_and_rc_section_for_its_host(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    result = config_status(repo, _home(tmp_path, _rc()), {})
    assert result == {"config_file": True, "token": True}


def test_rc_section_follows_the_configs_host(tmp_path: Path) -> None:
    host = "https://tx.example.test"
    repo = _repo(tmp_path, _config(host))
    assert config_status(repo, _home(tmp_path, _rc(host)), {})["token"] is True


@pytest.mark.parametrize(
    "config",
    [
        "[o:acme:p:app:r:app-json]\nfile_filter = locales/<lang>.json\n",
        "[main]\nlang_map = pt_BR: pt-br\n",
        "[main]\nhost =\n",
        "[main]\nhost =   \n",
        "",
    ],
    ids=["no-main", "no-host", "empty-host", "blank-host", "empty-file"],
)
def test_config_without_main_host_is_not_a_config(tmp_path: Path, config: str) -> None:
    result = config_status(_repo(tmp_path, config), _home(tmp_path), {})
    assert result["config_file"] is False


def test_undecodable_config_is_not_a_config(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / ".tx").mkdir()
    (repo / ".tx" / "config").write_bytes(b"[main]\nhost = \xff\xfe\n")
    assert config_status(repo, _home(tmp_path), {})["config_file"] is False


def test_tx_token_alone_is_a_token(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    result = config_status(repo, _home(tmp_path), {"TX_TOKEN": FAKE_TOKEN})
    assert result == {"config_file": True, "token": True}


def test_empty_tx_token_is_no_token(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    assert config_status(repo, _home(tmp_path), {"TX_TOKEN": ""})["token"] is False


def test_crlf_and_indented_keys(tmp_path: Path) -> None:
    rc = (
        f"  [{DEFAULT_HOST}]\r\n"
        "  rest_hostname = https://rest.api.transifex.com\r\n"
        f"        token = {FAKE_TOKEN}\r\n"
    ).encode("utf-8")
    config = f"\t[main]\r\n\thost = {DEFAULT_HOST}\r\n"
    result = config_status(_repo(tmp_path, config), _home(tmp_path, rc), {})
    assert result == {"config_file": True, "token": True}


def test_token_indented_deeper_than_the_key_before(tmp_path: Path) -> None:
    rc = (
        f"[{DEFAULT_HOST}]\n"
        "rest_hostname = https://rest.api.transifex.com\n"
        f"    token = {FAKE_TOKEN}\n"
    ).encode("utf-8")
    repo = _repo(tmp_path, _config())
    assert config_status(repo, _home(tmp_path, rc), {})["token"] is True


def test_comments_are_skipped(tmp_path: Path) -> None:
    rc = (
        f"# token = {FAKE_TOKEN}\n"
        f"; [{DEFAULT_HOST}]\n"
        "[https://other.example.test]\n"
        f"token = {FAKE_TOKEN}\n"
        f"[{DEFAULT_HOST}]\n"
        f"# token = {FAKE_TOKEN}\n"
    ).encode("utf-8")
    repo = _repo(tmp_path, _config())
    assert config_status(repo, _home(tmp_path, rc), {})["token"] is False


def test_empty_token_is_no_token(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    assert config_status(repo, _home(tmp_path, _rc(token="")), {})["token"] is False


def test_only_another_hosts_section_is_no_token(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    home = _home(tmp_path, _rc("https://other.example.test"))
    assert config_status(repo, home, {})["token"] is False


def test_undecodable_rc_is_no_token(tmp_path: Path) -> None:
    rc = f"[{DEFAULT_HOST}]\ntoken = \xff\xfe\n".encode("latin-1")
    repo = _repo(tmp_path, _config())
    assert config_status(repo, _home(tmp_path, rc), {})["token"] is False


def test_rc_that_is_a_folder_is_no_token(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / ".transifexrc").mkdir()
    assert config_status(_repo(tmp_path, _config()), home, {})["token"] is False


def test_planted_token_never_in_the_result(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    home = _home(tmp_path, _rc())
    for env in ({}, {"TX_TOKEN": FAKE_TOKEN}):
        assert FAKE_TOKEN not in json.dumps(config_status(repo, home, env))


# detect

_STUB = """\
import json, sys, time
with open({record!r}, "w", encoding="utf-8") as handle:
    json.dump({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}}, handle)
sys.stdout.write({stdout!r})
time.sleep({sleep!r})
sys.exit({code!r})
"""


def _stub(
    folder: Path,
    record: Path,
    stdout: str = "TX Client, version=1.6.17\n",
    code: int = 0,
    sleep: float = 0,
) -> Path:
    """Write a fake `tx` into `folder` that records how it was called."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "tx_stub.py"
    script.write_text(
        _STUB.format(record=str(record), stdout=stdout, sleep=sleep, code=code),
        encoding="utf-8",
    )
    if os.name == "nt":
        launcher = folder / "tx.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        launcher = folder / "tx"
        launcher.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8"
        )
        launcher.chmod(0o755)
    return launcher


def _env(path: Path, **extra: str) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "TX_TOKEN"}
    env["PATH"] = str(path)
    env.update(extra)
    return env


def _detect(tmp_path: Path, timeout: float = 10, **stub: object) -> Dict[str, object]:
    record = tmp_path / "record.json"
    bin_dir = tmp_path / "bin"
    _stub(bin_dir, record, **stub)  # type: ignore[arg-type]
    repo = _repo(tmp_path, _config())
    return detect(repo, _home(tmp_path, _rc()), _env(bin_dir), timeout=timeout)


def test_detect_parses_the_version(tmp_path: Path) -> None:
    result = _detect(tmp_path)
    assert result["installed"] is True
    assert result["path"] == "tx"
    assert result["on_path"] is True
    assert result["version"] == "1.6.17"
    assert result["failing"] is None
    assert result["config_file"] is True
    assert result["token"] is True
    assert result["configured"] is True
    assert result["outdated_ops"] == []
    assert result["platform"] == ("windows" if os.name == "nt" else "posix")
    assert result["log"] == os.path.join(tempfile.gettempdir(), "transifex-tx-cli.log")


def test_detect_sends_only_version_with_stdin_closed(tmp_path: Path) -> None:
    _detect(tmp_path)
    record = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    assert record == {"argv": ["--version"], "stdin": ""}


def test_detect_not_found(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    result = detect(_repo(tmp_path), _home(tmp_path), _env(empty))
    assert result["installed"] is False
    assert result["path"] is None
    assert result["on_path"] is False
    assert result["version"] is None
    assert result["failing"] is None
    assert result["outdated_ops"] == []
    assert result["config_file"] is False
    assert result["token"] is False
    assert result["configured"] is False


@POSIX_ONLY
def test_detect_finds_tx_only_in_local_bin(tmp_path: Path) -> None:
    home = _home(tmp_path)
    launcher = _stub(home / ".local" / "bin", tmp_path / "record.json")
    empty = tmp_path / "empty"
    empty.mkdir()
    result = detect(_repo(tmp_path), home, _env(empty))
    assert result["installed"] is True
    assert result["on_path"] is False
    assert result["path"] == str(launcher)
    assert result["version"] == "1.6.17"


@POSIX_ONLY
def test_detect_ignores_a_local_bin_tx_that_cannot_run(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / ".local" / "bin").mkdir(parents=True)
    (home / ".local" / "bin" / "tx").write_text("not a program\n", encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert detect(_repo(tmp_path), home, _env(empty))["installed"] is False


@pytest.mark.parametrize(
    ("stub", "timeout", "failing"),
    [
        ({"code": 2}, 10, "version-check-failed"),
        (
            {"stdout": "TX Client, version=1.6.17\n", "code": 1},
            10,
            "version-check-failed",
        ),
        ({"sleep": 3}, 0.5, "version-check-timeout"),
        ({"stdout": "something else\n"}, 10, "version-unknown"),
        ({"stdout": ""}, 10, "version-unknown"),
    ],
    ids=["non-zero", "version-and-non-zero", "timeout", "no-version", "no-output"],
)
def test_detect_failing_version_check(
    tmp_path: Path, stub: Dict[str, object], timeout: float, failing: str
) -> None:
    result = _detect(tmp_path, timeout=timeout, **stub)
    assert result["installed"] is True
    assert result["failing"] == failing
    assert result["version"] is None
    assert result["outdated_ops"] == []


def _ops_above(version: str) -> List[str]:
    parse = tx_cli_core._version_tuple
    return [op for op, low in MIN_VERSION.items() if parse(low) > parse(version)]


@pytest.mark.parametrize("version", ["1.6.5", "1.6.6", "1.6.7", "1.6.8", "0.0.1"])
def test_detect_lists_outdated_operations(tmp_path: Path, version: str) -> None:
    result = _detect(tmp_path, stdout=f"TX Client, version={version}\n")
    assert result["version"] == version
    assert result["outdated_ops"] == _ops_above(version)


def test_outdated_operations_below_and_at_the_minimum(tmp_path: Path) -> None:
    below = _detect(tmp_path / "a", stdout="TX Client, version=1.6.7\n")
    at = _detect(tmp_path / "b", stdout="TX Client, version=1.6.8\n")
    assert "push_source" in below["outdated_ops"]  # type: ignore[operator]
    assert "push_translations" not in below["outdated_ops"]  # type: ignore[operator]
    assert at["outdated_ops"] == []


def test_detect_result_is_small_and_holds_no_token(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    bin_dir = tmp_path / ("b" * 200)
    _stub(bin_dir, tmp_path / "record.json")
    env = _env(bin_dir, TX_TOKEN=FAKE_TOKEN)
    text = json.dumps(detect(repo, _home(tmp_path, _rc()), env))
    assert len(text.encode("utf-8")) < 4096
    assert FAKE_TOKEN not in text


def _symlink(link: Path, target: Path) -> None:
    try:
        os.symlink(str(target), str(link))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symlinks here: {type(exc).__name__}")


@POSIX_ONLY
def test_config_symlinked_to_a_device_is_not_read(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / ".tx").mkdir()
    _symlink(repo / ".tx" / "config", Path("/dev/zero"))
    assert config_status(repo, _home(tmp_path), {})["config_file"] is False


def test_config_symlinked_outside_the_repo_is_not_read(tmp_path: Path) -> None:
    outside = tmp_path / "outside.ini"
    outside.write_text(_config(), encoding="utf-8")
    repo = _repo(tmp_path)
    (repo / ".tx").mkdir()
    _symlink(repo / ".tx" / "config", outside)
    assert config_status(repo, _home(tmp_path), {})["config_file"] is False


def test_oversized_files_are_not_read(tmp_path: Path) -> None:
    padding = "# " + "x" * (1 << 20) + "\n"
    repo = _repo(tmp_path, _config() + padding)
    home = _home(tmp_path, _rc() + padding.encode("utf-8"))
    assert config_status(repo, home, {}) == {"config_file": False, "token": False}


def test_relative_home_reads_nothing_from_the_current_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = tmp_path / "here"
    here.mkdir()
    (here / ".transifexrc").write_bytes(_rc())
    if os.name != "nt":
        _stub(here / ".local" / "bin", tmp_path / "record.json")
    monkeypatch.chdir(here)
    empty = tmp_path / "empty"
    empty.mkdir()
    result = detect(_repo(tmp_path), "", _env(empty))
    assert result["token"] is False
    assert result["installed"] is False


@pytest.mark.parametrize("entry", ["", "."], ids=["no-path-entry", "dot-entry"])
def test_detect_never_runs_a_tx_in_the_current_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    here = tmp_path / "here"
    _stub(here, tmp_path / "record.json")
    monkeypatch.chdir(here)
    empty = tmp_path / "empty"
    empty.mkdir()
    path = os.pathsep.join([entry, str(empty)]) if entry else str(empty)
    result = detect(_repo(tmp_path), _home(tmp_path), _env(Path(path)))
    assert result["installed"] is False
    assert not (tmp_path / "record.json").exists()


def test_detect_tx_that_cannot_start_is_failing(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if os.name == "nt":
        (bin_dir / "tx.exe").write_bytes(b"not a program")
    else:
        program = bin_dir / "tx"
        program.write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
        program.chmod(0o755)
    result = detect(_repo(tmp_path), _home(tmp_path), _env(bin_dir))
    assert result["installed"] is True
    assert result["failing"] == "version-check-failed"


def test_detect_closes_stdin_of_the_version_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: List[object] = []
    real_run = subprocess.run

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs.get("stdin"))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    _detect(tmp_path)
    assert seen == [subprocess.DEVNULL]


@POSIX_ONLY
def test_detect_stub_reads_nothing_when_the_caller_has_input(tmp_path: Path) -> None:
    # pytest points fd 0 at an empty file, so give it input the stub would read
    read_end, write_end = os.pipe()
    os.write(write_end, b"LEAKED")
    os.close(write_end)
    saved = os.dup(0)
    try:
        os.dup2(read_end, 0)
        _detect(tmp_path)
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        os.close(read_end)
    record = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    assert record == {"argv": ["--version"], "stdin": ""}


# install and update commands

WINDOWS = os.name == "nt"


def test_install_command_is_the_documented_one_liner() -> None:
    assert INSTALL_COMMAND == (
        '(mkdir -p "$HOME/.local/bin" && cd "$HOME/.local/bin" && curl -o- '
        "https://raw.githubusercontent.com/transifex/cli/master/install.sh | bash)"
    )
    assert tx_cli_core._install_command(windows=False) == INSTALL_COMMAND
    assert tx_cli_core._install_command(windows=True) is None


def test_detect_gives_the_install_command_for_this_system(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    result = detect(_repo(tmp_path), _home(tmp_path), _env(empty))
    assert result["install_command"] == (None if WINDOWS else INSTALL_COMMAND)
    assert result["update_command"] is None
    assert (
        result["link"] == RELEASES_LINK == "https://github.com/transifex/cli/releases"
    )


def test_detect_gives_the_update_command_for_tx_on_path(tmp_path: Path) -> None:
    assert _detect(tmp_path)["update_command"] == "tx update --no-interactive"


@POSIX_ONLY
def test_update_command_quotes_a_tx_found_only_in_local_bin(tmp_path: Path) -> None:
    home = _home(tmp_path)
    launcher = _stub(home / ".local" / "bin", tmp_path / "record.json")
    empty = tmp_path / "empty"
    empty.mkdir()
    result = detect(_repo(tmp_path), home, _env(empty))
    assert result["update_command"] == f"'{launcher}' update --no-interactive"


def test_update_command_quotes_a_path_holding_a_single_quote() -> None:
    assert (
        tx_cli_core._update_command("/home/o'neil/.local/bin/tx", "1.6.17")
        == "'/home/o'\\''neil/.local/bin/tx' update --no-interactive"
    )


def test_no_update_command_when_the_version_is_unknown(tmp_path: Path) -> None:
    result = _detect(tmp_path, stdout="something else\n")
    assert result["failing"] == "version-unknown"
    assert result["update_command"] is None


@pytest.mark.parametrize(
    ("version", "command"),
    [("0.0.9", None), (UPDATE_SINCE, "tx update --no-interactive")],
    ids=["below", "at"],
)
def test_update_command_below_and_at_update_since(
    tmp_path: Path, version: str, command: Optional[str]
) -> None:
    result = _detect(tmp_path, stdout=f"TX Client, version={version}\n")
    assert result["update_command"] == command


@pytest.mark.parametrize("word", ["sudo", "doas", "RunAs"])
def test_no_command_elevates(word: str) -> None:
    update = tx_cli_core._update_command("/usr/local/bin/tx", "1.6.17")
    for command in (INSTALL_COMMAND, update):
        assert command is not None
        assert word.lower() not in command.lower()


def test_detect_finds_tx_after_an_install(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env = _env(bin_dir)
    repo = _repo(tmp_path, _config())
    home = _home(tmp_path, _rc())
    before = detect(repo, home, env)
    _stub(bin_dir, tmp_path / "record.json")
    after = detect(repo, home, env)
    assert before["installed"] is False
    assert after["installed"] is True
    assert after["configured"] is True
    assert after["outdated_ops"] == []
