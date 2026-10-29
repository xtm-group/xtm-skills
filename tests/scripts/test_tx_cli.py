"""Unit tests for the shared `tx` CLI script: detection, configuration and run outcome."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pytest
import tx_cli
from tx_cli import (
    CLI_OPERATIONS,
    DEFAULT_HOST,
    LOG_PREFIX,
    RELEASES_LINK,
    UPDATE_SINCE,
    config_status,
    detect,
    outcome,
)

FAKE_TOKEN = "1/fake-token-0000000000000000000000000000"
POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX install folder")
WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="no owner or mode check")


@pytest.fixture(autouse=True)
def _temp_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make each test's logs in its own folder, not the system temp folder."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))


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

HOST = "https://tx.example.test"
CRLF_RC = (
    f"  [{DEFAULT_HOST}]\r\n"
    "  rest_hostname = https://rest.api.transifex.com\r\n"
    f"        token = {FAKE_TOKEN}\r\n"
).encode("utf-8")
COMMENTED_RC = (
    f"# token = {FAKE_TOKEN}\n"
    f"; [{DEFAULT_HOST}]\n"
    "[https://other.example.test]\n"
    f"token = {FAKE_TOKEN}\n"
    f"[{DEFAULT_HOST}]\n"
    f"# token = {FAKE_TOKEN}\n"
).encode("utf-8")
STATUS = {
    "no-config-default-host": (None, _rc(), {}, (False, True)),
    "nothing": (None, None, {}, (False, False)),
    "config-and-rc": (_config(), _rc(), {}, (True, True)),
    "rc-follows-host": (_config(HOST), _rc(HOST), {}, (True, True)),
    "header-ends-at-comment": (
        _config(),
        _rc().replace(b"]\n", b"] # the main host\n", 1),
        {},
        (True, True),
    ),
    "host-ends-at-comment": (
        _config(HOST + "  # staging"),
        _rc(HOST),
        {},
        (True, True),
    ),
    "colon-lines": (
        _config().replace("host = ", "host: "),
        _rc().replace(b"token = ", b"token: "),
        {},
        (True, True),
    ),
    "crlf-indented": (
        f"\t[main]\r\n\thost = {DEFAULT_HOST}\r\n",
        CRLF_RC,
        {},
        (True, True),
    ),
    "tx-token-alone": (_config(), None, {"TX_TOKEN": FAKE_TOKEN}, (True, True)),
    "empty-tx-token": (_config(), None, {"TX_TOKEN": ""}, (True, False)),
    "comments": (_config(), COMMENTED_RC, {}, (True, False)),
    "another-host-only": (
        _config(),
        _rc("https://other.example.test"),
        {},
        (True, False),
    ),
    "undecodable-rc": (
        _config(),
        f"[{DEFAULT_HOST}]\ntoken = \xff\xfe\n".encode("latin-1"),
        {},
        (True, False),
    ),
    # the CLI takes the API host from the section named after the host: without
    # `rest_hostname` there it fails whatever the token
    "no-rest-hostname": (
        _config(),
        f"[{DEFAULT_HOST}]\ntoken = {FAKE_TOKEN}\n".encode("utf-8"),
        {},
        (True, False),
    ),
    "no-rest-hostname-with-tx-token": (
        _config(),
        f"[{DEFAULT_HOST}]\ntoken = {FAKE_TOKEN}\n".encode("utf-8"),
        {"TX_TOKEN": FAKE_TOKEN},
        (True, False),
    ),
    "empty-rest-hostname": (
        _config(),
        _rc().replace(b"= https://rest.api.transifex.com", b"="),
        {},
        (True, False),
    ),
    "tx-token-and-rest-hostname": (
        _config(),
        f"[{DEFAULT_HOST}]\nrest_hostname = https://rest.api.transifex.com\n".encode(
            "utf-8"
        ),
        {"TX_TOKEN": FAKE_TOKEN},
        (True, True),
    ),
    # a line with no `=` or `:` stops the CLI's INI reader: the file is unreadable
    "rc-with-a-bare-line": (_config(), _rc() + b"bare\n", {}, (True, False)),
    # the CLI's INI reader ends a value at `#` or `;` and drops one pair of quotes
    **{
        f"empty-token-{token}": (_config(), _rc(token=token), {}, (True, False))
        for token in ("", '""', "''", "# none", '"" ; none')
    },
}


@pytest.mark.parametrize("name", list(STATUS))
def test_config_status(tmp_path: Path, name: str) -> None:
    config, rc, env, (config_file, token) = STATUS[name]
    result = config_status(_repo(tmp_path, config), _home(tmp_path, rc), env)
    assert result == {"config_file": config_file, "token": token}


@pytest.mark.parametrize(
    "config",
    [
        "[o:acme:p:app:r:app-json]\nfile_filter = locales/<lang>.json\n",
        "[main]\nlang_map = pt_BR: pt-br\n",
        "[main]\nhost =\n",
        "[main]\nhost =   \n",
        "",
        "[main]\nhost = https://app.transifex.com\nbare\n",
        "[ main ]\nhost = https://app.transifex.com\n",
    ],
    ids=[
        "no-main",
        "no-host",
        "empty-host",
        "blank-host",
        "empty-file",
        "bare-line",
        "spaced-main",
    ],
)
def test_config_without_main_host_is_not_a_config(tmp_path: Path, config: str) -> None:
    result = config_status(_repo(tmp_path, config), _home(tmp_path), {})
    assert result["config_file"] is False


def test_undecodable_config_is_not_a_config(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / ".tx").mkdir()
    (repo / ".tx" / "config").write_bytes(b"[main]\nhost = \xff\xfe\n")
    assert config_status(repo, _home(tmp_path), {})["config_file"] is False


def test_rc_that_is_a_folder_is_no_token(tmp_path: Path) -> None:
    home = _home(tmp_path)
    (home / ".transifexrc").mkdir()
    assert config_status(_repo(tmp_path, _config()), home, {})["token"] is False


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


def _launcher(folder: Path) -> str:
    """The resolved path `detect` returns for the stub written into `folder`."""
    return os.path.realpath(folder / ("tx.cmd" if os.name == "nt" else "tx"))


def _quoted(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"


def test_detect_parses_the_version(tmp_path: Path) -> None:
    result = _detect(tmp_path)
    assert result["installed"] is True
    assert result["path"] == _launcher(tmp_path / "bin")
    assert result["on_path"] is True
    assert result["version"] == "1.6.17"
    assert result["failing"] is None
    assert result["config_file"] is True
    assert result["token"] is True
    assert result["configured"] is True
    assert result["outdated_operations"] == []
    assert "platform" not in result
    log = Path(result["log"])  # type: ignore[arg-type]
    assert log.parent == Path(tempfile.gettempdir())
    assert log.name.startswith("transifex-tx-cli-") and log.suffix == ".log"
    log.unlink()


def test_detect_creates_a_new_private_log_each_call(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = Path(_detect(tmp_path / "a")["log"])  # type: ignore[arg-type]
    second = Path(_detect(tmp_path / "b")["log"])  # type: ignore[arg-type]
    try:
        assert first != second
        assert first.exists() and first.stat().st_size == 0
        if os.name != "nt":
            assert stat.S_IMODE(first.stat().st_mode) == 0o600
    finally:
        first.unlink()
        second.unlink()


def test_detect_reuses_the_log_it_is_given(tmp_path: Path, own_log: Path) -> None:
    result = detect(_repo(tmp_path), _home(tmp_path), {}, log=own_log)
    assert result["log"] == str(own_log)


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "other-name",
        "other-suffix",
        "folder",
        pytest.param("readable", marks=POSIX_ONLY),
        pytest.param("symlink", marks=POSIX_ONLY),
    ],
)
def test_detect_makes_a_new_log_for_any_other_path(
    tmp_path: Path, own_log: Path, kind: str
) -> None:
    given = {
        "missing": own_log.with_name(LOG_PREFIX + "gone.log"),
        "other-name": tmp_path / "x.log",
        "other-suffix": own_log.with_suffix(".txt"),
        "folder": own_log.with_name(LOG_PREFIX + "folder.log"),
        "readable": own_log,
        "symlink": own_log.with_name(own_log.stem + "-link.log"),
    }[kind]
    if kind == "other-name":
        given.write_text("", encoding="utf-8")
    if kind == "other-suffix":
        given.write_text("", encoding="utf-8")
        given.chmod(0o600)
    if kind == "folder":
        given.mkdir(mode=0o700)
    if kind == "readable":
        own_log.chmod(0o644)
    if kind == "symlink":
        given.symlink_to(own_log)
    made = Path(detect(_repo(tmp_path), _home(tmp_path), {}, log=given)["log"])
    try:
        assert made != given
        assert made.name.startswith(LOG_PREFIX)
    finally:
        made.unlink()
        if kind == "symlink":
            given.unlink()
        if kind == "folder":
            given.rmdir()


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
    assert result["outdated_operations"] == []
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
    assert result["path"] == os.path.realpath(launcher)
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
    assert result["outdated_operations"] == []
    assert result["update_command"] is None


@pytest.mark.parametrize(
    ("version", "outdated"),
    [("1.6.7", True), ("1.6.8", False)],
)
def test_detect_lists_every_operation_below_the_minimum(
    tmp_path: Path, version: str, outdated: bool
) -> None:
    result = _detect(tmp_path, stdout=f"TX Client, version={version}\n")
    assert result["version"] == version
    assert result["outdated_operations"] == (list(CLI_OPERATIONS) if outdated else [])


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


def test_detect_skips_a_tx_in_a_repo_folder_on_path(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    planted = tmp_path / "planted.json"
    _stub(repo / "bin", planted)
    real = tmp_path / "real.json"
    _stub(tmp_path / "bin", real)
    path = os.pathsep.join([str(repo / "bin"), str(tmp_path / "bin")])
    result = detect(repo, _home(tmp_path, _rc()), _env(Path(path)))
    assert result["path"] == _launcher(tmp_path / "bin")
    assert real.exists()
    assert not planted.exists()


def test_detect_skips_a_symlink_on_path_into_the_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    planted = tmp_path / "planted.json"
    launcher = _stub(repo / "tools", planted)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _symlink(bin_dir / launcher.name, launcher)
    result = detect(repo, _home(tmp_path), _env(bin_dir))
    assert result["installed"] is False
    assert not planted.exists()


def test_detect_skips_a_repo_folder_on_path_whose_tx_links_outside(
    tmp_path: Path,
) -> None:
    # such as `node_modules/.bin`: the repo chose where its `tx` points
    repo = _repo(tmp_path, _config())
    planted = tmp_path / "planted.json"
    launcher = _stub(tmp_path / "outside", planted)
    repo_bin = repo / "node_modules" / ".bin"
    repo_bin.mkdir(parents=True)
    _symlink(repo_bin / launcher.name, launcher)
    result = detect(repo, _home(tmp_path), _env(repo_bin))
    assert result["installed"] is False
    assert not planted.exists()


@POSIX_ONLY
def test_detect_skips_a_local_bin_tx_that_links_into_the_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path, _config())
    planted = tmp_path / "planted.json"
    launcher = _stub(repo / "tools", planted)
    home = _home(tmp_path)
    (home / ".local" / "bin").mkdir(parents=True)
    _symlink(home / ".local" / "bin" / "tx", launcher)
    empty = tmp_path / "empty"
    empty.mkdir()
    result = detect(repo, home, _env(empty))
    assert result["installed"] is False
    assert not planted.exists()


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


INSTALL = (
    '(mkdir -p "$HOME/.local/bin" && cd "$HOME/.local/bin" && curl -o- '
    "https://raw.githubusercontent.com/transifex/cli/master/install.sh | bash)"
)


def test_detect_gives_the_install_command_for_this_system(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    result = detect(_repo(tmp_path), _home(tmp_path), _env(empty))
    assert result["install_command"] == (None if WINDOWS else INSTALL)
    assert result["update_command"] is None
    assert result["link"] == RELEASES_LINK


def test_install_and_update_commands_never_raise_privileges(tmp_path: Path) -> None:
    result = _detect(tmp_path)
    assert result["update_command"] is not None
    for command in (result["install_command"], result["update_command"]):
        text = str(command or "")
        assert not re.search(r"\b(sudo|doas|runas)\b", text, re.IGNORECASE)


def test_detect_gives_the_update_command_for_tx_on_path(tmp_path: Path) -> None:
    command = _detect(tmp_path)["update_command"]
    assert command == f"{_quoted(_launcher(tmp_path / 'bin'))} update --no-interactive"


def test_update_command_quotes_a_path_holding_a_single_quote(tmp_path: Path) -> None:
    # built from tmp_path: "/home/..." is not absolute on Windows from Python 3.13
    program = str(tmp_path / "o'neil" / "tx")
    assert tx_cli._update_command(program, "1.6.17") == (
        f"{_quoted(program)} update --no-interactive"
    )


@pytest.mark.parametrize(("version", "found"), [("0.0.9", False), (UPDATE_SINCE, True)])
def test_update_command_below_and_at_update_since(
    tmp_path: Path, version: str, found: bool
) -> None:
    result = _detect(tmp_path, stdout=f"TX Client, version={version}\n")
    command = f"{_quoted(_launcher(tmp_path / 'bin'))} update --no-interactive"
    assert result["update_command"] == (command if found else None)


# outcome

SKIP_MIN = "Minimum translation completion threshold not satisfied, skipping"


def _log(tmp_path: Path, lines: List[str]) -> Path:
    """A private log named as `detect` names it, in the temp folder."""
    log = tmp_path / (LOG_PREFIX + "run.log")
    log.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    log.chmod(0o600)
    return log


def _outcome(tmp_path: Path, code: int, lines: List[str]) -> Dict[str, Any]:
    return outcome(code, _log(tmp_path, lines))


def test_outcome_exit_zero_with_done_lines(tmp_path: Path) -> None:
    lines = [
        "web-app.en-json - Getting info",
        "web-app.en-json - Uploading file",
        "web-app.en-json - Done",
        "web-app.en-json [fr] - Done",
    ]
    result = _outcome(tmp_path, 0, lines)
    assert result == {"exit": 0, "changed": "some", "skipped": [], "errors": []}


def test_outcome_a_pull_that_skipped_every_file_changed_nothing_known(
    tmp_path: Path,
) -> None:
    # a pull ends each resource with `<project>.<resource> - Done` whatever its
    # files did; only a source push says `Done` with no language line at all
    lines = [f"web-app.en-json [fr] - {SKIP_MIN}", "web-app.en-json - Done"]
    assert _outcome(tmp_path, 0, lines)["changed"] == "unknown"
    assert _outcome(tmp_path, 0, ["web-app.en-json - Done"])["changed"] == "some"


def test_outcome_keeps_a_skip_line_as_written(tmp_path: Path) -> None:
    lines = ["web-app.en-json [de] - Done", f"web-app.en-json [fr] - {SKIP_MIN}"]
    result = _outcome(tmp_path, 0, lines)
    assert result["skipped"] == [
        {"resource": "web-app.en-json", "language": "fr", "message": SKIP_MIN}
    ]
    assert result["changed"] == "some"


def test_outcome_counts_a_language_cut_before_its_skip_as_skipped(
    tmp_path: Path,
) -> None:
    # with no terminal the CLI cuts each line at 78 characters and adds `..`
    cut = f"web-app.en-json [fr] - {SKIP_MIN}"[:78] + ".."
    lines = ["web-app.en-json [de] - Done", "web-app.en-json [fr] - Pulling file", cut]
    result = _outcome(tmp_path, 0, lines)
    assert result["skipped"] == [
        {
            "resource": "web-app.en-json",
            "language": "fr",
            "message": cut.split(" - ", 1)[1],
        }
    ]
    assert result["changed"] == "some"


def _cut(line: str) -> str:
    """`line` as the CLI prints it with no terminal: 78 characters, then `..`."""
    return line if len(line) <= 78 else line[:78] + ".."


@pytest.mark.parametrize("kept", ["Do", "Don"])
def test_outcome_reads_a_cut_done_as_done(tmp_path: Path, kept: str) -> None:
    resource = "web-app." + "r" * (78 - len(kept) - len("web-app. [fr] - "))
    line = _cut(f"{resource} [fr] - Done")
    assert line.endswith(f" - {kept}..")
    result = _outcome(tmp_path, 0, [f"{resource} [fr] - Pulling file", line])
    assert result == {"exit": 0, "changed": "some", "skipped": [], "errors": []}


def test_outcome_keeps_a_line_cut_to_d_as_a_skip(tmp_path: Path) -> None:
    # `D..` may also be a cut `Disable overwrite enabled, skipping`
    resource = "web-app." + "r" * (77 - len("web-app. [fr] - "))
    line = _cut(f"{resource} [fr] - Done")
    assert line.endswith(" - D..")
    result = _outcome(tmp_path, 0, [line])
    assert result["skipped"] == [
        {"resource": resource, "language": "fr", "message": "D.."}
    ]
    assert result["changed"] == "unknown"


def test_outcome_lists_only_a_language_line_as_skipped(tmp_path: Path) -> None:
    line = "web-app.en-json - File was not found locally, skipping"
    result = _outcome(tmp_path, 1, [line])
    assert result["skipped"] == []
    assert result["errors"] == [line]


def test_outcome_reads_a_log_that_is_not_valid_utf8(tmp_path: Path) -> None:
    log = _log(tmp_path, [])
    log.write_bytes(b"\x80\nweb-app.en-json [fr] - Done\n")
    assert outcome(0, log)["changed"] == "some"
    assert log.read_bytes() == b""


def test_outcome_errors_before_any_file_change_nothing(tmp_path: Path) -> None:
    lines = [
        "API token not found. Please provide it and it will be saved in "
        "'~/.transifexrc'.",
        "> Error getting API token: EOF",
    ]
    result = _outcome(tmp_path, 1, lines)
    assert result["changed"] == "none"
    assert result["errors"] == [line for line in lines if line]


def test_outcome_keeps_auth_lines_and_changed_is_unknown(tmp_path: Path) -> None:
    line = "web-app.en-json [fr] - 401, txfake: Request was rejected"
    result = _outcome(tmp_path, 1, ["web-app.en-json - Getting info", line])
    assert result["changed"] == "unknown"
    assert result["errors"][-1] == line


def test_outcome_empty_log_is_unknown(tmp_path: Path) -> None:
    result = _outcome(tmp_path, 1, [])
    assert result == {"exit": 1, "changed": "unknown", "skipped": [], "errors": []}


def test_outcome_failure_after_some_done_lines_is_some(tmp_path: Path) -> None:
    lines = [
        "web-app.en-json - Done",
        "web-app.about-json - Getting info",
        "web-app.about-json - Upload failed: txfake reason",
    ]
    result = _outcome(tmp_path, 1, lines)
    assert result["changed"] == "some"
    assert result["errors"] == lines[1:]


def test_outcome_unrecognised_output_is_unknown(tmp_path: Path) -> None:
    assert _outcome(tmp_path, 0, ["something the fake never prints"])["changed"] == (
        "unknown"
    )


def test_outcome_caps_skipped_and_errors(tmp_path: Path) -> None:
    skips = [f"web-app.r{i}-json [fr] - {SKIP_MIN}" for i in range(25)]
    noise = [f"line {i} " + "x" * 300 for i in range(15)]
    result = _outcome(tmp_path, 1, skips + noise)
    assert len(result["skipped"]) == 20
    assert result["skipped_more"] == 5
    assert len(result["errors"]) == 10
    assert result["errors"][0].startswith("line 5 ")
    assert all(len(line) == 200 for line in result["errors"])
    assert "line 4 " not in json.dumps(result)


@pytest.fixture()
def own_log() -> Iterator[Path]:
    """A log as `detect` makes it, holding one `Done` line; removed afterwards."""
    log = Path(tx_cli._new_log())
    log.write_text("web-app.en-json - Done\n", encoding="utf-8")
    yield log
    log.unlink(missing_ok=True)


def test_outcome_empties_its_log_and_keeps_it_for_the_next_run(own_log: Path) -> None:
    mode = own_log.stat().st_mode
    assert outcome(0, own_log)["changed"] == "some"
    # the next command's `>` writes into the same private file
    assert own_log.read_bytes() == b""
    assert own_log.stat().st_mode == mode


@pytest.mark.parametrize(
    "kind",
    [
        ".env",
        "other-name",
        pytest.param("outside-temp", marks=WINDOWS_ONLY),
        pytest.param("readable", marks=POSIX_ONLY),
        pytest.param("symlink", marks=POSIX_ONLY),
    ],
)
def test_outcome_reads_no_file_but_a_private_log_detect_made(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    file = _log(tmp_path, [f"TX_TOKEN={FAKE_TOKEN}"])
    given = file
    if kind in (".env", "other-name"):
        file = given = file.rename(
            tmp_path / {".env": ".env", "other-name": "tx.log"}[kind]
        )
    if kind == "outside-temp":
        (tmp_path / "other-temp").mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "other-temp"))
    if kind == "readable":
        file.chmod(0o644)
    if kind == "symlink":
        given = tmp_path / (LOG_PREFIX + "link.log")
        given.symlink_to(file)
    with pytest.raises(OSError):
        outcome(1, given)
    assert file.read_text(encoding="utf-8") == f"TX_TOKEN={FAKE_TOKEN}\n"


@POSIX_ONLY
def test_outcome_reads_its_log_under_another_temp_folder(
    own_log: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a sandboxed command gets its own `TMPDIR`: `detect` may run in it and
    # the `tx` line with `outcome` outside it
    (tmp_path / "other-temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "other-temp"))
    assert outcome(0, own_log)["changed"] == "some"


def test_outcome_keeps_the_result_when_the_log_cant_be_emptied(
    own_log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(path: object, length: int) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(os, "truncate", refuse)
    assert outcome(0, own_log)["changed"] == "some"


def test_outcome_missing_log_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        outcome(1, tmp_path / "missing.log")


# the entry point

SCRIPT = Path(__file__).resolve().parents[2] / "plugin" / "scripts" / "tx_cli.py"


def _main(
    args: List[str], env: Optional[Dict[str, str]] = None
) -> "subprocess.CompletedProcess[bytes]":
    env = dict(os.environ if env is None else env)
    # the script's temp folder is the test's own, as for the calls in this process
    for name in ("TMPDIR", "TEMP", "TMP"):
        env[name] = tempfile.gettempdir()
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        capture_output=True,
        env=env,
        timeout=60,
    )


def test_main_detect_prints_the_detection(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    env = dict(_env(empty))
    env["HOME"] = str(_home(tmp_path))
    done = _main(["detect", "--repo", str(_repo(tmp_path))], env)
    assert done.returncode == 0, done.stdout
    result = json.loads(done.stdout)
    assert result["installed"] is False
    assert result["token"] is False
    assert result["link"] == RELEASES_LINK


def test_main_outcome_prints_the_outcome(own_log: Path) -> None:
    done = _main(["outcome", "--exit", "0", "--log", str(own_log)])
    assert done.returncode == 0, done.stdout
    assert json.loads(done.stdout)["changed"] == "some"
    assert own_log.read_bytes() == b""


@pytest.mark.parametrize(
    ("args", "error"),
    [
        ([], {"error": "usage"}),
        (["bogus"], {"error": "usage"}),
        (["outcome", "--exit", "1"], {"error": "usage"}),
        (
            ["outcome", "--exit", "x", "--log", "{log}"],
            {"error": "bad input", "field": "--exit"},
        ),
        (
            ["outcome", "--exit", "1", "--log", "{missing}"],
            {"error": "cannot read the log"},
        ),
    ],
    ids=["nothing", "unknown-command", "no-log", "exit-not-a-number", "missing-log"],
)
def test_main_errors_use_the_shared_names(
    own_log: Path, args: List[str], error: Dict[str, str]
) -> None:
    paths = {"log": str(own_log), "missing": str(own_log.with_name("missing.log"))}
    done = _main([arg.format(**paths) for arg in args])
    assert done.returncode == 1
    assert json.loads(done.stdout) == error
