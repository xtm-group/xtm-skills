"""The `claude -p` process: its command line, environment and one call.

Dev tooling; never shipped.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from evals import money, paths

__all__ = ["call", "command", "git_env", "kill_group"]

FIXED_FLAGS = (
    "-p",
    "--output-format",
    "stream-json",
    "--verbose",
)


def git_env(env: Mapping[str, str]) -> Dict[str, str]:
    """The environment of the harness's own git calls: no user or system config."""
    out = {
        "PATH": env.get("PATH", os.defpath),
        "HOME": env.get("HOME", ""),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    if "SYSTEMROOT" in env:
        out["SYSTEMROOT"] = env["SYSTEMROOT"]
    return out


def kill_group(proc: "subprocess.Popen[str]") -> None:
    """Kill the process and, outside Windows, everything it started."""
    try:
        if sys.platform == "win32":
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass


def call(
    argv: List[str],
    stdin: str,
    env: Mapping[str, str],
    cwd: str,
    seconds: float,
) -> Tuple[str, str, Optional[int], bool]:
    """Run one call; return its stdout, stderr, exit code and whether time ran out."""
    kwargs: Dict[str, Any] = {}
    if not paths.IS_WINDOWS:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(env),
        cwd=cwd,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    try:
        out, err = proc.communicate(stdin, timeout=max(seconds, 0.01))
        return out or "", err or "", proc.returncode, False
    except subprocess.TimeoutExpired:
        kill_group(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return out or "", err or "", None, True
    except BaseException:
        # Ctrl-C or a harness error: the child runs in its own session, so the
        # terminal's SIGINT does not reach it and it would keep spending
        kill_group(proc)
        raise


def command(
    claude: Sequence[str],
    settings: Mapping[str, Any],
    ws: Mapping[str, Any],
    budget_usd: float,
    resume: Optional[str],
) -> List[str]:
    """The `claude -p` command line of one call, with `budget_usd` as its cap."""
    argv = [*claude, *FIXED_FLAGS]
    if settings.get("model"):
        argv += ["--model", str(settings["model"])]
    argv += [
        "--settings",
        str(ws["settings"]),
        # the scripted developer answers, so nothing may stop to ask, and the
        # agent has no terminal to ask on
        "--permission-mode",
        "bypassPermissions",
        "--disallowedTools",
        "AskUserQuestion",
        "--max-budget-usd",
        money.budget_flag(budget_usd),
    ]
    for directory in ws["plugin_dirs"]:
        argv += ["--plugin-dir", str(directory)]
    if ws.get("mcp_config"):
        argv += ["--mcp-config", str(ws["mcp_config"])]
    if resume:
        argv += ["--resume", resume]
    return argv
