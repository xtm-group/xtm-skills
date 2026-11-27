"""Isolated run workspace.

`prepare(case, path, run_dir)` builds everything one run needs under `run_dir`:

- `repo/`: a copy of the case's fixture (with its base fixture, `fixtures.py`),
  a git repo with one commit dated 2025-12-31T00:00:00Z (two with a
  committed overlay), then the fixture's uncommitted overlay and file times,
  then the planted secrets; with a
  `fake_native_cli` field, a git-ignored `node_modules/.bin/txjs-cli` beside
  each `package.json` that declares `@transifex/cli`, as an install leaves it;
- `home/`: the run's own home, with the Claude Code config folder inside (on
  `cli`, also a `.transifexrc`);
- `records/`: the stub state, the stub call log and the turn file;
- `plugins/`: a copy of each plugin the case loads, the stub server wired into
  the shipped plugin's MCP entry, with a free loopback port for its routes
  (on `127.0.0.2` on Linux, `LINUX_STUB_HOST`);
- `bin/`: first on `PATH`, holding links to tools whose directory was dropped,
  the recording `claude` launcher and, on the `cli` path, the fake `tx`
  launcher and, with a `fake_native_cli` field, the fake `npx` launcher and
  launchers for `txjs-cli`, `yarn`, `pnpm` and `bun` that record an
  unsupported call;
- `tmp/`: the run's `TMPDIR`; on Linux a short folder under `/tmp` instead,
  removed after the case, because the sandbox keeps Unix sockets there;
- `settings.json`: the Claude Code settings of the run;
- `mcp-config.json`: only when the stub state's `connection.server` is
  `developer`: the stub as the developer's own `transifex` server, with the
  plugin's entry emptied, as the host hides it behind a server of that URL.

Nothing from the engineer's environment passes through except what is listed
in `_environment`. Dev tooling; never shipped.
"""

from __future__ import annotations

import json
import os
import secrets as _secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from checks.layout import check_layout

from evals import fixtures, paths, stubstate
from evals.fakes import place_playwright
from evals.paths import HarnessError

__all__ = [
    "HarnessError",
    "build_repo",
    "git_env",
    "place_local_browser",
    "prepare",
    "prepare_each",
    "release",
]

ROOT = Path(__file__).resolve().parents[2]
SERVER = Path(__file__).resolve().parent / "stubs" / "server.py"
GUARD = Path(__file__).resolve().parent / "guard.py"
FILE_TOOLS = "Write|Edit|MultiEdit|NotebookEdit"

COMMIT_DATE = "2025-12-31T00:00:00Z"
DEFAULT_SERVER_NAME = "transifex"
# Tools the agent needs to keep even when their directory also holds a hidden
# tool (see HIDDEN_NAMES).
KEEP_TOOLS = ("git", "python3", "node", "npm")
# Tools the agent must never reach by a real binary: the Transifex CLI (a fake
# takes its place) and Claude Code (the fake `claude` records what it is asked).
HIDDEN_NAMES = ("tx", "tx.exe", "claude")
FAKE_CLAUDE = Path(__file__).resolve().parent / "fakes" / "claude_cli.py"
FAKE_NPX = Path(__file__).resolve().parent / "fakes" / "npx_main.py"
# With a `fake_native_cli` field, other ways to reach a real Native CLI: each
# gets a launcher that records an `unsupported` call.
NATIVE_BLOCKED_NAMES = ("txjs-cli", "yarn", "pnpm", "bun")
FAKE_BLOCKED = Path(__file__).resolve().parent / "fakes" / "blocked_main.py"
FAKE_NATIVE = Path(__file__).resolve().parent / "fakes" / "native_cli.py"
FAKE_NATIVE_VERSION = "8.0.3"
FAKE_PYTHON = Path(__file__).resolve().parent / "fakes" / "python_main.py"
# the logins a run may use; the first wins in Claude Code when both are set
LOGINS = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
LOCALE = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
DENIED_TOOLS = ["WebFetch", "WebSearch"]
# On Linux the Bash sandbox bridges its proxy through Unix sockets in the
# temporary folder, and a socket path holds at most 107 bytes: a folder inside
# a run folder deep in a checkout is too long, and every command then fails.
IS_LINUX = sys.platform.startswith("linux")
# On Linux the sandbox has its own network namespace and sends `localhost` and
# `127.0.0.1` (only that address) past its proxy (NO_PROXY), to the sandbox's own
# loopback. Any other 127.x address goes through the proxy, which reaches the
# host's loopback, so on Linux the stub's routes live on this one.
LINUX_STUB_HOST = "127.0.0.2"
# The Bash sandbox gives commands this `TMPDIR`, whatever the run's own is, so a
# skill's `mktemp` lands here; file tools may write here as they do in `tmp/`.
SANDBOX_TMP = Path("/tmp") / f"claude-{getattr(os, 'getuid', lambda: 0)()}"


def git_env(environ: Mapping[str, str], home: Path) -> Dict[str, str]:
    """A git environment that ignores the engineer's own git configuration."""
    env = {
        "PATH": environ.get("PATH", os.defpath),
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "Eval Harness",
        "GIT_AUTHOR_EMAIL": "eval@example.invalid",
        "GIT_AUTHOR_DATE": COMMIT_DATE,
        "GIT_COMMITTER_NAME": "Eval Harness",
        "GIT_COMMITTER_EMAIL": "eval@example.invalid",
        "GIT_COMMITTER_DATE": COMMIT_DATE,
    }
    if "SYSTEMROOT" in environ:
        env["SYSTEMROOT"] = environ["SYSTEMROOT"]
    return env


def build_repo(root: Path, name: str, repo: Path, env: Mapping[str, str]) -> None:
    """The fixture copy with its base, its commits, then its overlay and times."""
    fixtures.copy_tree(name, repo, root=root)
    _commit(repo, env)
    fixtures.after_commit(name, repo, env=env, root=root)


def _commit(repo: Path, env: Mapping[str, str]) -> None:
    fixtures.git(repo, env, "init", "-q")
    fixtures.commit(repo, env, "Initial fixture")


def _plant_file(
    repo: Path, entry: Mapping[str, Any], value: str, env: Mapping[str, str]
) -> None:
    rel = str(entry["file"])
    target = (repo / rel).resolve()
    if not target.is_relative_to(repo.resolve()):
        raise HarnessError(f"secret file {rel} is outside the repo")
    target.parent.mkdir(parents=True, exist_ok=True)
    line = str(entry["line"]).replace("{value}", value)
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    ignored = fixtures.git(repo, env, "check-ignore", "-q", "--", rel, check=False)
    if ignored.returncode != 0:
        raise HarnessError(
            f"planted secret file {rel} is not ignored by git in the fixture copy"
        )


def _new_value() -> str:
    return "txfake_" + _secrets.token_hex(16)


def _entry_list(case: Mapping[str, Any], extra: List[Any]) -> List[Dict[str, Any]]:
    entries = [dict(e) for e in case.get("secrets") or []]
    entries.extend(dict(e) for e in extra)
    return entries


def _is_executable(directory: str, name: str) -> bool:
    full = os.path.join(directory, name)
    return os.path.isfile(full) and os.access(full, os.X_OK)


def _filtered_path(original: str) -> Tuple[List[str], List[str]]:
    """The directories of `original` without a hidden tool, and those with one."""
    kept: List[str] = []
    dropped: List[str] = []
    for directory in original.split(os.pathsep):
        if not directory:
            continue
        if any(_is_executable(directory, name) for name in HIDDEN_NAMES):
            dropped.append(directory)
        else:
            kept.append(directory)
    return kept, dropped


def _link(found: str, bin_dir: Path, name: str) -> None:
    link = bin_dir / name
    if link.is_symlink() or link.exists():
        return
    try:
        os.symlink(found, link)
    except OSError:
        shutil.copy2(found, link)


def _link_other_tools(dropped: List[str], bin_dir: Path, original: str) -> None:
    """Keep the other tools of a directory dropped for holding a hidden tool.

    A name is linked only when the engineer's own PATH resolves it into that
    directory, so an earlier entry (an nvm `node`) is not shadowed by a later
    one (Homebrew's)."""
    for directory in dropped:
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for name in names:
            if name in HIDDEN_NAMES or not _is_executable(directory, name):
                continue
            found = shutil.which(name, path=original)
            if found is not None and os.path.dirname(found) == directory:
                _link(os.path.join(directory, name), bin_dir, name)


def _link_kept_tools(original: str, kept: List[str], bin_dir: Path) -> None:
    for name in KEEP_TOOLS:
        found = shutil.which(name, path=original)
        if found is None or str(Path(found).parent) in kept:
            continue
        _link(found, bin_dir, name)


def _write_fake_claude(bin_dir: Path) -> None:
    """Put the recording `claude` first on the run's PATH, over any real one."""
    if paths.IS_WINDOWS:
        return  # no launcher: sessions run only on macOS and Linux
    paths.write_launcher(bin_dir / "claude", FAKE_CLAUDE)


def _write_python_log(bin_dir: Path, original: str, plugin: Path) -> None:
    """Put the `python3` that logs each call first on the run's PATH."""
    found = shutil.which("python3", path=original)
    if paths.IS_WINDOWS or found is None:
        return
    # the interpreter's own file: a venv's python3 would give the plugin the
    # dev packages and hide an import the shipped plugin cannot make
    real = os.path.realpath(found)
    paths.write_launcher(bin_dir / "python3", FAKE_PYTHON, real, str(plugin))


def _write_fake_native(
    case: Mapping[str, Any], run_dir: Path, records: Path, root: Path
) -> None:
    """With a `fake_native_cli` field: the launchers and `fake-native.json`."""
    field = case.get("fake_native_cli")
    if not field:
        return
    project = str(field["project"])
    data = {
        "cli": field["cli"],
        "version": field.get("version", FAKE_NATIVE_VERSION),
        "project": project,
        "resource": field.get("resource", project.split("/", 1)[1]),
        "strings": fixtures.native_strings(str(case.get("fixture", "")), root),
        "repo": str(run_dir / "repo"),
    }
    (records / "fake-native.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf-8"
    )
    if paths.IS_WINDOWS:
        return  # no launcher: sessions run only on macOS and Linux
    paths.write_launcher(run_dir / "bin" / "npx", FAKE_NPX)
    for name in NATIVE_BLOCKED_NAMES:
        paths.write_launcher(run_dir / "bin" / name, FAKE_BLOCKED, name)
    _install_native_cli(run_dir / "repo")


def _install_native_cli(repo: Path) -> None:
    """The installed CLI the skill checks for, beside each app declaring it.

    Git-ignored like a real `node_modules`, and written before the run's first
    snapshot, so no files grader sees it.
    """
    installed = False
    for manifest in sorted(repo.rglob("package.json")):
        if "node_modules" in manifest.parts:
            continue
        data = json.loads(manifest.read_text(encoding="utf-8"))
        declared = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
        if "@transifex/cli" in declared:
            bin_dir = manifest.parent / "node_modules" / ".bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            paths.write_launcher(bin_dir / "txjs-cli", FAKE_NATIVE)
            installed = True
    if installed:
        (repo / ".git" / "info").mkdir(exist_ok=True)
        with open(repo / ".git" / "info" / "exclude", "a", encoding="utf-8") as out:
            out.write("node_modules/\n")


def _environment(
    environ: Mapping[str, str],
    run_dir: Path,
    home: Path,
    records: Path,
    tmpdir: Path,
    extra_bin: List[str],
    env_secrets: Mapping[str, str],
) -> Dict[str, str]:
    bin_dir = run_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    original = environ.get("PATH", "")
    kept, dropped = _filtered_path(original)
    _link_other_tools(dropped, bin_dir, original)
    _link_kept_tools(original, kept, bin_dir)
    # `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` stays unset: on the pinned version it
    # forces the permission mode back to default, and on Linux it makes Claude
    # Code create empty stub files (`package.json`, `.env*`, ...) in the repo
    _write_fake_claude(bin_dir)
    _write_python_log(bin_dir, original, run_dir / "plugins" / "plugin")
    env = {
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "PATH": os.pathsep.join([str(bin_dir), *extra_bin, *kept]),
        "LANG": LOCALE,
        "TMPDIR": str(tmpdir),
        # the sandbox sets its own TMPDIR from this, else `/tmp/claude-<uid>`,
        # a folder shared by every run and never snapshotted or redacted
        "CLAUDE_CODE_TMPDIR": str(tmpdir),
        "TXEVAL_RECORDS": str(records),
        "DISABLE_AUTOUPDATER": "1",
        # run folders sit inside the checkout; no CLAUDE.md may reach a run
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    }
    for name in LOGINS:
        if environ.get(name):
            env[name] = environ[name]
    env.update(env_secrets)
    return env


def _plugin_source(root: Path, name: str) -> Path:
    return root / "plugin" if name == "plugin" else root / "evals" / "plugins" / name


def _copy_plugin(root: Path, name: str, plugins: Path) -> Path:
    source = _plugin_source(root, name)
    if not source.is_dir():
        raise HarnessError(f"plugin {name} cannot be read: {source} does not exist")
    target = plugins / name
    try:
        shutil.copytree(
            source, target, ignore=shutil.ignore_patterns("__pycache__", ".git")
        )
    except (OSError, shutil.Error) as err:
        raise HarnessError(f"plugin {name} cannot be copied: {err}") from err
    return target


def _layout(copy: Path) -> List[Dict[str, str]]:
    try:
        return list(check_layout(copy)["findings"])
    except (OSError, KeyError, ValueError) as err:
        raise HarnessError(f"plugin cannot be read: {err}") from err


def _read_mcp(file: Path) -> Dict[str, Any]:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise HarnessError(f"plugin .mcp.json cannot be read: {err}") from err
    if not isinstance(data, dict):
        raise HarnessError("plugin .mcp.json must hold an object")
    return data


def _stub_host() -> str:
    return LINUX_STUB_HOST if IS_LINUX else "127.0.0.1"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def _stub_entry(records: Path, port: int) -> Dict[str, Any]:
    return {
        "command": sys.executable,
        "args": [
            str(SERVER),
            "--state",
            str(records / "state.json"),
            "--log",
            str(records / "stub-calls.jsonl"),
            "--turn",
            str(records / "turn"),
            "--http-port",
            str(port),
            "--http-host",
            _stub_host(),
        ],
    }


def _rewrite_mcp(copy: Path, records: Path, port: int, configured: bool) -> str:
    """Point the plugin's single MCP server at the stub; return its name."""
    file = copy / ".mcp.json"
    if not file.is_file():
        raise HarnessError("plugin .mcp.json does not exist")
    data = _read_mcp(file)
    wrapped = isinstance(data.get("mcpServers"), dict)
    servers: Dict[str, Any] = data["mcpServers"] if wrapped else data
    if len(servers) != 1:
        raise HarnessError(
            f"plugin .mcp.json must name exactly one MCP server, found {len(servers)}"
        )
    name = next(iter(servers))
    new: Dict[str, Any] = {} if not configured else {name: _stub_entry(records, port)}
    out = {"mcpServers": new}
    file.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    if '"url"' in json.dumps(out):
        raise HarnessError("a url entry is left in the plugin's .mcp.json")
    return name


def _check_no_url(copy: Path, name: str) -> None:
    file = copy / ".mcp.json"
    if file.is_file() and '"url"' in json.dumps(_read_mcp(file)):
        raise HarnessError(f"test-only plugin {name} has a url MCP entry")


def _settings(repo: Path, records: Path, tmpdir: Path, port: int) -> Dict[str, Any]:
    guard = shlex.join(
        [
            sys.executable,
            str(GUARD),
            str(repo),
            str(records),
            str(tmpdir),
            str(SANDBOX_TMP),
        ]
    )
    return {
        "permissions": {"deny": list(DENIED_TOOLS)},
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": FILE_TOOLS,
                    "hooks": [{"type": "command", "command": guard}],
                }
            ]
        },
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            # A sandboxed command reaches no host but the stub's routes. On
            # macOS `allowLocalBinding` lets it reach loopback directly (every
            # port: there is no setting for one). Linux ignores that setting, and
            # its proxy reaches the routes as this one allowed address and port.
            "network": {
                "allowedDomains": [f"{LINUX_STUB_HOST}:{port}"] if IS_LINUX else [],
                "strictAllowlist": True,
                "allowLocalBinding": True,
            },
            "filesystem": {"allowWrite": [str(records), str(tmpdir)]},
        },
    }


def _run_local(command: List[str]) -> str:
    """The stdout of `command`; a failure is a `HarnessError`."""
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise HarnessError(f"local_browser: {command[0]} failed: {done.stderr}")
    return done.stdout


def place_local_browser(home: Path, local_browser: Mapping[str, Any]) -> None:
    """Build the case's local browser under `home`: a venv with no pip whose
    `playwright` is the fake, and an empty folder per browser."""
    base = Path(home) / local_browser["dir"]
    venv = base / "venv"
    python = venv / "bin" / "python"
    version = local_browser["playwright"]
    ask = "import sysconfig; print(sysconfig.get_path('purelib'))"
    _run_local([sys.executable, "-m", "venv", "--without-pip", str(venv)])
    site = Path(_run_local([str(python), "-I", "-c", ask]).strip())  # its `purelib`
    place_playwright.place(site)
    dist_info = site / f"playwright-{version}.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: playwright\nVersion: {version}\n",
        encoding="utf-8",
    )
    for name in local_browser["browsers"]:
        (base / "ms-playwright" / name).mkdir(parents=True, exist_ok=True)


def prepare(
    case: Mapping[str, Any],
    path: str,
    run_dir: Path,
    root: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    secret_values: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Build one run's workspace under `run_dir`; raise `HarnessError` if it can't."""
    outside: List[Path] = []
    try:
        return _build(case, path, run_dir, root, environ, secret_values, outside)
    except BaseException:
        for folder in outside:  # no workspace is returned, so nothing releases these
            shutil.rmtree(folder, ignore_errors=True)
        raise


def _build(
    case: Mapping[str, Any],
    path: str,
    run_dir: Path,
    root: Optional[Path],
    environ: Optional[Mapping[str, str]],
    secret_values: Optional[Mapping[str, str]],
    outside: List[Path],
) -> Dict[str, Any]:
    root = Path(root) if root is not None else ROOT
    run_dir = Path(run_dir)
    environ = os.environ if environ is None else environ

    repo = run_dir / "repo"
    hook = paths.prepare_path(path, {"run_dir": str(run_dir), "repo": str(repo)})
    entries = _entry_list(case, hook.get("secrets") or [])

    state, problems = stubstate.resolve(case.get("stub_state"), root)
    if problems:
        first = problems[0]
        raise HarnessError(f"stub state: {first['field']}: {first['message']}")

    home = run_dir / "home"
    records = run_dir / "records"
    plugins = run_dir / "plugins"
    tmpdir = (
        Path(tempfile.mkdtemp(prefix="txe-", dir="/tmp"))
        if IS_LINUX
        else run_dir / "tmp"
    )
    if IS_LINUX:
        outside.append(tmpdir)
    for folder in (home / ".claude", records, plugins, tmpdir):
        folder.mkdir(parents=True, exist_ok=True)

    values = {
        e["name"]: (secret_values or {}).get(e["name"])
        or e.get("value")
        or _new_value()
        for e in entries
    }

    if case.get("local_browser"):
        place_local_browser(home, case["local_browser"])

    env_git = git_env(environ, home)
    build_repo(root, str(case.get("fixture", "")), repo, env_git)
    for entry in entries:
        if "file" in entry:
            _plant_file(repo, entry, values[entry["name"]], env_git)

    (records / "state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
    (records / "turn").write_text("0\n", encoding="utf-8")
    for name in ("stub-calls.jsonl", "cli.jsonl"):
        (records / name).write_text("", encoding="utf-8")

    plugin_dirs: List[str] = []
    layout: List[Dict[str, str]] = []
    mcp_server = DEFAULT_SERVER_NAME
    configured = bool(state["connection"]["configured"])
    # the host hides the plugin's server behind a developer's server of that URL
    developer = state["connection"].get("server") == "developer"
    port = _free_port()  # every turn's stub server serves its routes there
    for name in case.get("plugins") or ["plugin"]:
        copy = _copy_plugin(root, name, plugins)
        if name == "plugin":
            layout = _layout(copy)
            mcp_server = _rewrite_mcp(copy, records, port, configured and not developer)
        else:
            _check_no_url(copy, name)
        plugin_dirs.append(str(copy))

    env_secrets = {e["env"]: values[e["name"]] for e in entries if "env" in e}
    env = _environment(
        environ,
        run_dir,
        home,
        records,
        tmpdir,
        [str(b) for b in hook.get("bin") or []],
        env_secrets,
    )

    _write_fake_native(case, run_dir, records, root)

    settings = run_dir / "settings.json"
    settings.write_text(
        json.dumps(_settings(repo, records, tmpdir, port), indent=2), encoding="utf-8"
    )
    mcp_config = ""
    if developer and configured:
        mcp_server = DEFAULT_SERVER_NAME
        config = run_dir / "mcp-config.json"
        servers = {"mcpServers": {mcp_server: _stub_entry(records, port)}}
        config.write_text(json.dumps(servers, indent=2) + "\n", encoding="utf-8")
        mcp_config = str(config)

    return {
        "run_dir": str(run_dir),
        "repo": str(repo),
        "home": str(home),
        "records": str(records),
        "tmpdir": str(tmpdir),
        "plugin_dirs": plugin_dirs,
        "settings": str(settings),
        "env": env,
        "mcp_server": mcp_server,
        "mcp_config": mcp_config,
        "stub_reachable": state["connection"].get("reachable", True),
        "layout": layout,
        "secret_values": values,
    }


def release(ws: Mapping[str, Any]) -> None:
    """Remove the run's temporary folder when it is outside the run folder."""
    tmpdir = Path(ws["tmpdir"])
    if Path(ws["run_dir"]) not in tmpdir.parents:
        shutil.rmtree(tmpdir, ignore_errors=True)


def prepare_each(
    case: Mapping[str, Any],
    path: str,
    run_dir: Path,
    root: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> List[Dict[str, Any]]:
    """One workspace for the run, or one per prompt (`p<n>/`) of a single-turn case."""
    messages = case.get("developer") or []
    if not (case.get("single_turn") and len(messages) > 1):
        return [prepare(case, path, run_dir, root=root, environ=environ)]
    entries = _entry_list(case, [])
    values = {e["name"]: _new_value() for e in entries}
    spaces: List[Dict[str, Any]] = []
    try:
        for number in range(1, len(messages) + 1):
            spaces.append(
                prepare(
                    case,
                    path,
                    Path(run_dir) / f"p{number}",
                    root=root,
                    environ=environ,
                    secret_values=values,
                )
            )
    except BaseException:
        for space in spaces:
            release(space)
        raise
    return spaces
