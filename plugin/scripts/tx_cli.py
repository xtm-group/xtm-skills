"""The `tx` CLI: detection, configuration and the outcome of a run.

`tx_cli.py detect [--repo PATH] [--log PATH]` and `tx_cli.py outcome --exit N --log PATH`
print one JSON result each.

`config_status` reports whether the repo has a usable `.tx/config` and whether
a CLI token is present, without ever returning or comparing the token.
`detect` finds `tx`, runs only `tx --version` with stdin closed, and returns a
compact result with the exact install and update commands, which it never
runs. `outcome` reads the log of one CLI run, empties it, and returns what the
per-file lines show, classifying nothing. Standard library only; no network
access.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, Union

sys.path[:0] = [str(Path(__file__).resolve().parent)]

from script_result import fail, ok, parse_options, run  # noqa: E402
from textfile import PathRefused, TextDecodeError, guard_path, read_text  # noqa: E402
from tx_config import cli_value, read_ini  # noqa: E402

DEFAULT_HOST = "https://app.transifex.com"
VERSION_TIMEOUT = 10.0
LOG_PREFIX = "transifex-tx-cli-"
MAX_INI_BYTES = 1 << 20

# The operations the CLI runs, in the order `outdated_operations` lists them.
CLI_OPERATIONS = (
    "push_source",
    "push_translations",
    "pull_source",
    "pull_translations",
)
# The first `tx` release that has every option these operations use and prints
# every line `outcome` reads: one floor for all of them.
MIN_VERSION = "1.6.8"

# `tx update --no-interactive` exists from this release on.
UPDATE_SINCE = "0.1.0"

# The CLI's documented installer, run in a subshell inside `~/.local/bin`: it
# extracts `tx` into the current folder and adds that folder to PATH in the
# shell profile. The CLI publishes no installer command for Windows.
INSTALL_COMMAND = (
    '(mkdir -p "$HOME/.local/bin" && cd "$HOME/.local/bin" && curl -o- '
    "https://raw.githubusercontent.com/transifex/cli/master/install.sh | bash)"
)
RELEASES_LINK = "https://github.com/transifex/cli/releases"

_VERSION_LINE = re.compile(r"TX Client, version=(\d+\.\d+\.\d+)")
# `<project>.<resource> - <message>`, or with ` [<lang>]` before the dash: the
# line the CLI prints for each file, progress lines included.
_FILE_LINE = re.compile(r"([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)(?: \[([^\]\s]+)\])? - (.*)")
MAX_SKIPPED = 20
MAX_ERRORS = 10
MAX_LINE = 200
_PathLike = Union[str, "os.PathLike[str]"]


def _version_tuple(version: str) -> Tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _read_ini(path: Optional[Path]) -> Dict[str, Dict[str, str]]:
    """The sections of an INI file, read as the CLI reads them (see `read_ini`).

    A missing, undecodable or non-regular file, one over `MAX_INI_BYTES` and
    one the CLI's reader refuses give no sections.
    """
    if path is None:
        return {}
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_INI_BYTES:
            return {}
        return read_ini(read_text(path)[0])
    except (OSError, TextDecodeError, ValueError):
        return {}


def config_status(
    repo: _PathLike, home: _PathLike, env: Mapping[str, str]
) -> Dict[str, bool]:
    """Return `{"config_file": bool, "token": bool}` for the repo's CLI setup.

    `config_file` needs a `.tx/config` with a non-empty `[main] host`, which
    the CLI requires before any command. `token` needs, as the CLI does, a
    non-empty `rest_hostname` and a non-empty `TX_TOKEN` or `token` in the
    `.transifexrc` section named after that host (the default host when there
    is no usable `.tx/config` yet), or a non-empty `TX_TOKEN` when there is no
    such section. `home` is the folder the CLI reads `.transifexrc` from
    (`HOME` when set); a relative one counts as no home, so nothing is read
    from the current folder. A `.tx/config` that links outside the repo counts
    as none. The token value never leaves this function.
    """
    try:
        config: Optional[Path] = guard_path(repo, ".tx/config", written=False)
    except PathRefused:
        config = None
    host = cli_value(_read_ini(config).get("main", {}).get("host", ""))
    section = _read_ini(_home_file(home, ".transifexrc")).get(host or DEFAULT_HOST)
    token = bool(env.get("TX_TOKEN"))
    if section is not None:
        # the CLI's API host comes from this section, its token after `TX_TOKEN`
        api_host = cli_value(section.get("rest_hostname", ""))
        token = bool(api_host) and (token or bool(cli_value(section.get("token", ""))))
    return {"config_file": bool(host), "token": token}


def _home_file(home: _PathLike, *parts: str) -> Optional[Path]:
    """Return `home` joined with `parts`, or None when `home` is not absolute."""
    if not os.path.isabs(os.fspath(home)):
        return None
    return Path(home, *parts)


def _is_program(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _inside(path: str, folder: str) -> bool:
    """Whether the resolved `path` is `folder` or under it."""
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # another drive on Windows
        return False


def _find_tx(
    repo: _PathLike, home: _PathLike, env: Mapping[str, str]
) -> Tuple[Optional[str], bool]:
    """Return `(program, on_path)`: the resolved `tx` to run, and whether PATH found it.

    Only absolute PATH folders outside the repo are searched, and a hit that
    resolves into the repo is skipped too. Unlike `shutil.which` on Windows,
    this never looks in the current folder. A `tx` file in the repo is data
    and never runs.
    """
    root = os.path.realpath(repo)
    names = ["tx"]
    if os.name == "nt":
        extensions = env.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
        names = ["tx" + ext for ext in extensions.split(os.pathsep) if ext]
    for folder in env.get("PATH", "").split(os.pathsep):
        if not os.path.isabs(folder) or _inside(os.path.realpath(folder), root):
            continue
        for name in names:
            candidate = os.path.join(folder, name)
            if _is_program(candidate):
                resolved = os.path.realpath(candidate)
                if not _inside(resolved, root):
                    return resolved, True
    if os.name != "nt":
        # where the install command puts `tx`, when the shell profile that adds
        # it to PATH has not been read yet
        local = _home_file(home, ".local", "bin", "tx")
        if local is not None and _is_program(str(local)):
            resolved = os.path.realpath(local)
            if not _inside(resolved, root):
                return resolved, False
    return None, False


def _version(
    program: str, env: Mapping[str, str], timeout: float
) -> Tuple[Optional[str], Optional[str]]:
    """Run `tx --version`; return `(version, failing)`, one of them None."""
    try:
        done = subprocess.run(
            [program, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            env=dict(env),
        )
    except subprocess.TimeoutExpired:
        return None, "version-check-timeout"
    except OSError:
        return None, "version-check-failed"
    if done.returncode != 0:
        return None, "version-check-failed"
    match = _VERSION_LINE.search(done.stdout.decode("utf-8", "replace"))
    if match is None:
        return None, "version-unknown"
    return match.group(1), None


def _update_command(path: Optional[str], version: Optional[str]) -> Optional[str]:
    """Return `'<path>' update --no-interactive`, or None when it can't run.

    The absolute path is single-quoted, as the skill quotes it in place of `tx`.
    """
    if path is None or version is None:
        return None
    if _version_tuple(version) < _version_tuple(UPDATE_SINCE):
        return None
    quoted = "'" + path.replace("'", "'\\''") + "'"
    return f"{quoted} update --no-interactive"


def detect(
    repo: _PathLike,
    home: _PathLike,
    env: Mapping[str, str],
    timeout: float = VERSION_TIMEOUT,
    log: Optional[_PathLike] = None,
) -> Dict[str, Any]:
    """Return the compact detection result for `repo`.

    `path` is always the absolute resolved path, never a bare `tx`; `failing`
    is `version-check-failed`, `version-check-timeout` or `version-unknown`
    when `tx` is found but its version can't be read. `outdated_operations` lists
    every CLI operation when the installed version is below `MIN_VERSION`.
    `install_command` is None on Windows, and `update_command` when `tx` is
    missing, its version unknown or below `UPDATE_SINCE`; `link` is the
    releases page for those cases. The only process started is `tx --version`.
    `log` is the given log when it is one `detect` made and is still private,
    else a new one, so a session that passes its last `log` keeps one file.
    """
    program, on_path = _find_tx(repo, home, env)
    version: Optional[str] = None
    failing: Optional[str] = None
    if program is not None:
        version, failing = _version(program, env, timeout)
    outdated: List[str] = []
    if version is not None and _version_tuple(version) < _version_tuple(MIN_VERSION):
        outdated = list(CLI_OPERATIONS)
    status = config_status(repo, home, env)
    windows = os.name == "nt"
    return {
        "installed": program is not None,
        "path": program,
        "on_path": on_path,
        "version": version,
        "failing": failing,
        "config_file": status["config_file"],
        "token": status["token"],
        "configured": status["config_file"] and status["token"],
        "outdated_operations": outdated,
        "log": _private_log(log) or _new_log(),
        "install_command": None if windows else INSTALL_COMMAND,
        "update_command": _update_command(program, version),
        "link": RELEASES_LINK,
    }


def _new_log() -> str:
    """Create an empty log only this user can open, with a name no one can guess."""
    fd, name = tempfile.mkstemp(prefix=LOG_PREFIX, suffix=".log")
    os.close(fd)
    return name


def _private_log(log: Optional[_PathLike]) -> Optional[str]:
    """`log` when it is a regular file `detect` made that only this user can open."""
    if log is None:
        return None
    path = Path(log)
    try:
        info = path.lstat()
    except OSError:
        return None
    if sys.platform == "win32":
        # no owner or mode to check: the user's own temp folder makes it private
        private = _in_temp_folder(path)
    else:
        # not the temp folder: a sandboxed command gets its own `TMPDIR`, so
        # `detect` and `outcome` can see different ones
        private = info.st_uid == os.getuid() and not info.st_mode & 0o077
    if stat.S_ISREG(info.st_mode) and private and _own_log(path):
        return str(log)
    return None


def _own_log(path: Path) -> bool:
    """Whether `path` is named like a `detect` log."""
    return path.name.startswith(LOG_PREFIX) and path.suffix == ".log"


def _in_temp_folder(path: Path) -> bool:
    try:
        return path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    except OSError:
        return False


def outcome(exit_code: int, log: _PathLike) -> Dict[str, Any]:
    """Return what one CLI run's log shows, and empty the log.

    `changed` is `some` when a per-file line says `Done`, or a resource line
    does and no line names a language (a pull ends every resource with one);
    `none` when the run failed with output and no per-file line, as
    configuration, token and argument errors stop the CLI before any file;
    `unknown` otherwise.
    `skipped` holds the per-language lines ending `, skipping`, with the
    message as written, and after an exit 0 each language whose last line is
    not `Done`, since the CLI cuts a long line's `, skipping` off (a `Done`
    cut to `Do..` or `Don..` counts as `Done`); `errors` the last non-empty lines that are neither
    `Done` nor a skip, after a failure only. The text is data: nothing is
    matched against the CLI's error messages. Only a private log `detect` made
    is read: any other path, a symlink included, raises `OSError` unread, so
    no other file's text comes back. The log is emptied and kept: the
    session's next command writes into the same private file.
    """
    path = Path(log)
    if _private_log(log) is None:
        raise PermissionError("not a private log detect made")
    try:
        text, _ = read_text(path)
    except TextDecodeError:
        text = path.read_bytes().decode("utf-8", "replace")
    try:
        os.truncate(path, 0)
    except OSError:
        pass
    skipped = []
    others = []
    last: Dict[Tuple[str, str], str] = {}  # each language's last message
    done = bare_done = per_file = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _FILE_LINE.fullmatch(line)
        if match is not None:
            per_file = True
            resource, language, message = match.groups()
            # a `Done` the CLI cut at 78 characters; `D..` may be `Disable overwrite…`
            if message in ("Do..", "Don.."):
                message = "Done"
            if language is not None:
                last[(resource, language)] = message
            if message == "Done":
                done = done or language is not None
                bare_done = bare_done or language is None
                continue
            if language is not None and message.endswith(", skipping"):
                skipped.append(
                    {"resource": resource, "language": language, "message": message}
                )
                continue
        others.append(line[:MAX_LINE])
    if exit_code == 0:
        # with no terminal the CLI cuts a line at 78 characters and adds `..`,
        # which can cut `, skipping` off: a language not ending `Done` was skipped
        listed = {(item["resource"], item["language"]) for item in skipped}
        skipped += [
            {"resource": resource, "language": language, "message": message}
            for (resource, language), message in last.items()
            if message != "Done" and (resource, language) not in listed
        ]
    if done or (bare_done and not last):
        changed = "some"
    elif exit_code != 0 and text.strip() and not per_file:
        changed = "none"
    else:
        changed = "unknown"
    result: Dict[str, Any] = {
        "exit": exit_code,
        "changed": changed,
        "skipped": skipped[:MAX_SKIPPED],
        "errors": others[-MAX_ERRORS:] if exit_code != 0 else [],
    }
    if len(skipped) > MAX_SKIPPED:
        result["skipped_more"] = len(skipped) - MAX_SKIPPED
    return result


def main() -> None:
    args = sys.argv[1:]
    command = args[0] if args else ""
    home = os.environ.get("HOME") or str(Path.home())
    if command == "detect":
        options = parse_options(args[1:], ("--repo", "--log"))
        repo = options.get("--repo", ".")
        ok(detect(repo, home, os.environ, log=options.get("--log")))
    if command == "outcome":
        options = parse_options(args[1:], ("--exit", "--log"))
        if "--log" not in options or "--exit" not in options:
            fail("usage")
        try:
            code = int(options["--exit"])
        except ValueError:
            fail("bad input", field="--exit")
        try:
            result = outcome(code, options["--log"])
        except OSError:
            fail("cannot read the log")
        ok(result)
    fail("usage")


if __name__ == "__main__":
    run(main)
