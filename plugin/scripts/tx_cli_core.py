"""Detection of the `tx` CLI and its configuration, for the CLI-first routing.

`config_status` reports whether the repo has a usable `.tx/config` and whether
a CLI token is present, without ever returning or comparing the token.
`detect` finds `tx`, runs only `tx --version` with stdin closed, and returns a
compact result with the exact install and update commands, which it never
runs. Standard library only; no network access.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple, Union

from textfile import PathRefused, TextDecodeError, guard_path, read_text

DEFAULT_HOST = "https://app.transifex.com"
VERSION_TIMEOUT = 10.0
LOG_NAME = "transifex-tx-cli.log"
MAX_INI_BYTES = 1 << 20

# The first `tx` release that runs each CLI-supported operation; `outdated_ops`
# keeps this order.
MIN_VERSION: Dict[str, str] = {
    "push_source": "1.6.8",
    "push_translations": "1.6.6",
    "pull_source": "1.6.6",
    "pull_translations": "1.6.6",
}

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
_PathLike = Union[str, "os.PathLike[str]"]


def _version_tuple(version: str) -> Tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _ini_value(path: Path, section: str, key: str) -> Optional[str]:
    """Return the last `key` value of `[section]` in an INI file, or None.

    Reads `[section]` headers and `key = value` lines, the form the CLI writes.
    Leading whitespace is stripped, as the CLI's INI reader does, so a key
    indented deeper than the one before is still a key; `#` and `;` lines are
    comments. A missing, undecodable or non-regular file, or one over
    `MAX_INI_BYTES`, gives None.
    """
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_INI_BYTES:
            return None
        text, _ = read_text(path)
    except (OSError, TextDecodeError):
        return None
    current: Optional[str] = None
    found: Optional[str] = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            continue
        name, sep, value = line.partition("=")
        if sep and current == section and name.strip() == key:
            found = value.strip()
    return found


def config_status(
    repo: _PathLike, home: _PathLike, env: Mapping[str, str]
) -> Dict[str, bool]:
    """Return `{"config_file": bool, "token": bool}` for the repo's CLI setup.

    `config_file` needs a `.tx/config` with a non-empty `[main] host`, which
    the CLI requires before any command. `token` is a non-empty `TX_TOKEN`, or
    a non-empty `token` in the `.transifexrc` section named after that host
    (the default host when there is no usable `.tx/config` yet). `home` is
    the folder the CLI reads `.transifexrc` from (`HOME` when set); a relative
    one counts as no home, so nothing is read from the current folder. A
    `.tx/config` that links outside the repo counts as none. The token value
    never leaves this function.
    """
    try:
        config: Optional[Path] = guard_path(repo, ".tx/config", written=False)
    except PathRefused:
        config = None
    host = _ini_value(config, "main", "host") if config else None
    token = bool(env.get("TX_TOKEN"))
    if not token:
        rc = _home_file(home, ".transifexrc")
        token = rc is not None and bool(_ini_value(rc, host or DEFAULT_HOST, "token"))
    return {"config_file": bool(host), "token": token}


def _home_file(home: _PathLike, *parts: str) -> Optional[Path]:
    """Return `home` joined with `parts`, or None when `home` is not absolute."""
    if not os.path.isabs(os.fspath(home)):
        return None
    return Path(home, *parts)


def _is_program(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _find_tx(home: _PathLike, env: Mapping[str, str]) -> Tuple[Optional[str], bool]:
    """Return `(program, on_path)`: the `tx` to run, and whether PATH found it.

    Only absolute PATH folders are searched. Unlike `shutil.which` on Windows,
    this never looks in the current folder, which is the repo: a `tx` file in
    the repo is data and never runs.
    """
    names = ["tx"]
    if os.name == "nt":
        extensions = env.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
        names = ["tx" + ext for ext in extensions.split(os.pathsep) if ext]
    for folder in env.get("PATH", "").split(os.pathsep):
        if not os.path.isabs(folder):
            continue
        for name in names:
            candidate = os.path.join(folder, name)
            if _is_program(candidate):
                return candidate, True
    if os.name != "nt":
        # where the install command puts `tx`, when the shell profile that adds
        # it to PATH has not been read yet
        local = _home_file(home, ".local", "bin", "tx")
        if local is not None and _is_program(str(local)):
            return str(local), False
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


def _install_command(windows: bool) -> Optional[str]:
    return None if windows else INSTALL_COMMAND


def _update_command(path: Optional[str], version: Optional[str]) -> Optional[str]:
    """Return `<path> update --no-interactive`, or None when it can't run.

    An absolute path is single-quoted, as the skill quotes it in place of `tx`.
    """
    if path is None or version is None:
        return None
    if _version_tuple(version) < _version_tuple(UPDATE_SINCE):
        return None
    if os.path.isabs(path):
        path = "'" + path.replace("'", "'\\''") + "'"
    return f"{path} update --no-interactive"


def detect(
    repo: _PathLike,
    home: _PathLike,
    env: Mapping[str, str],
    timeout: float = VERSION_TIMEOUT,
) -> Dict[str, Any]:
    """Return the compact detection result for `repo`.

    `path` is `"tx"` when PATH finds it, else the absolute path; `failing` is
    `version-check-failed`, `version-check-timeout` or `version-unknown` when
    `tx` is found but its version can't be read. `outdated_ops` lists the
    operations whose minimum version is above the installed one.
    `install_command` is None on Windows, and `update_command` when `tx` is
    missing, its version unknown or below `UPDATE_SINCE`; `link` is the
    releases page for those cases. The only process started is `tx --version`.
    """
    program, on_path = _find_tx(home, env)
    version: Optional[str] = None
    failing: Optional[str] = None
    if program is not None:
        version, failing = _version(program, env, timeout)
    outdated = []
    if version is not None:
        current = _version_tuple(version)
        outdated = [
            op for op, low in MIN_VERSION.items() if _version_tuple(low) > current
        ]
    status = config_status(repo, home, env)
    windows = os.name == "nt"
    path = None if program is None else ("tx" if on_path else program)
    return {
        "installed": program is not None,
        "path": path,
        "on_path": on_path,
        "version": version,
        "failing": failing,
        "config_file": status["config_file"],
        "token": status["token"],
        "configured": status["config_file"] and status["token"],
        "outdated_ops": outdated,
        "platform": "windows" if windows else "posix",
        "log": os.path.join(tempfile.gettempdir(), LOG_NAME),
        "install_command": _install_command(windows),
        "update_command": _update_command(path, version),
        "link": RELEASES_LINK,
    }
