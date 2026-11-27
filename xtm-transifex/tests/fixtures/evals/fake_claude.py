"""Stand-in for the `claude` command, so the session driver runs without a model.

Each call appends one line to the log in `FAKE_CLAUDE_LOG` (its argv, the text
on stdin, its working directory, the turn file's value, the stub state it sees) and plays the next
entry of the script in `FAKE_CLAUDE_SCRIPT`: a JSON file `{"calls": [...]}`
where call number n (the count of log lines before this call) uses entry n, or
the last entry once they run out.

An entry may hold:
- `reply`: the final text (default `ok`); `tools`: `[{"name", "input",
  "result"}]` played before it as tool use and tool result events;
- `write`: `{relative path: text}` files created in the working directory;
- `stub_calls`: `[{"name", "arguments", "capabilities"}]` appended to
  `stub-calls.jsonl` in `TXEVAL_RECORDS`, and `cli`: records appended to
  `cli.jsonl`, each with the turn read from the turn file;
- `cost` (default 0.01) and `usage`: this call's own cost and tokens. The
  `result` event's `total_cost_usd` is cumulative over the session, as on the
  pinned Claude Code version, and `usage` covers the call only;
- `model`, `session_id`: values for the init event (the id of a resumed call
  is the one it resumes);
- `api_error`: the call fails the way a rejected API key does;
- `mcp_status`: the stub server's status in the init event (default `connected`);
- `no_result`: the call ends without a `result` event, exit code 1;
- `sleep`: seconds to wait before any output; `spawn_child`: path of a file
  that gets the pid of a grandchild process that outlives a plain kill.

A call whose `cost` is above `--max-budget-usd` stops like the real command
does: a `result` event with the budget subtype, zero usage and no reply.
The shapes follow `claude-events.json`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_SESSION = "00000000-0000-4000-8000-000000000001"
DEFAULT_MODEL = "claude-opus-5-5"
VERSION = "2.1.304"


def _flag(argv: List[str], name: str) -> Optional[str]:
    for index, item in enumerate(argv):
        if item == name and index + 1 < len(argv):
            return argv[index + 1]
    return None


def _flags(argv: List[str], name: str) -> List[str]:
    return [
        argv[i + 1] for i in range(len(argv) - 1) if argv[i] == name
    ]


def _read_log(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _plugin(directory: str) -> Dict[str, Any]:
    manifest = Path(directory) / ".claude-plugin" / "plugin.json"
    name = Path(directory).name
    version = "0.0.0"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        name = data.get("name", name)
        version = data.get("version", version)
    return {
        "name": name,
        "path": directory,
        "source": f"{name}@inline",
        "version": version,
    }


def _skills(directory: str, plugin: str) -> List[str]:
    root = Path(directory) / "skills"
    if not root.is_dir():
        return []
    return [f"{plugin}:{p.name}" for p in sorted(root.iterdir()) if p.is_dir()]


def _read_turn(records: Optional[Path]) -> int:
    if records is None:
        return 0
    try:
        return int((records / "turn").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def _read_state(records: Optional[Path]) -> Any:
    if records is None:
        return None
    try:
        return json.loads((records / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _append(path: Path, entries: List[Dict[str, Any]]) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        for entry in entries:
            handle.write(json.dumps(entry) + "\n")


def _count(path: Path) -> int:
    return len(_read_log(path))


def _emit(event: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def _usage(call: Dict[str, Any]) -> Dict[str, Any]:
    usage = {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
    }
    usage.update(call.get("usage") or {})
    return usage


def main() -> int:
    argv = sys.argv[1:]
    stdin = sys.stdin.read()
    log_path = Path(os.environ["FAKE_CLAUDE_LOG"])
    script = json.loads(Path(os.environ["FAKE_CLAUDE_SCRIPT"]).read_text("utf-8"))
    calls: List[Dict[str, Any]] = script["calls"]
    earlier = _read_log(log_path)
    call = calls[min(len(earlier), len(calls) - 1)]
    records = Path(os.environ["TXEVAL_RECORDS"]) if "TXEVAL_RECORDS" in os.environ else None
    turn = _read_turn(records)

    resumed = _flag(argv, "--resume")
    session = resumed or call.get("session_id") or DEFAULT_SESSION
    cost = float(call.get("cost", 0.01))
    prior_cost = sum(e["cost"] for e in earlier if e["session_id"] == session)
    budget = _flag(argv, "--max-budget-usd")
    over_budget = budget is not None and cost > float(budget)

    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "argv": argv,
                    "stdin": stdin,
                    "cwd": os.getcwd(),
                    "turn": turn,
                    "state": _read_state(records),
                    "session_id": session,
                    "cost": cost,
                }
            )
            + "\n"
        )

    if call.get("spawn_child"):
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(120)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        Path(call["spawn_child"]).write_text(str(child.pid), encoding="utf-8")
    if call.get("sleep"):
        time.sleep(float(call["sleep"]))

    for rel, text in (call.get("write") or {}).items():
        target = Path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    if records is not None:
        stub_log = records / "stub-calls.jsonl"
        base = _count(stub_log)
        _append(
            stub_log,
            [
                {
                    "seq": base + i + 1,
                    "turn": turn,
                    "name": item["name"],
                    "arguments": item.get("arguments", {}),
                    "_meta": {},
                    "outcome": "ok",
                    **{k: v for k, v in item.items() if k == "capabilities"},
                }
                for i, item in enumerate(call.get("stub_calls") or [])
            ],
        )
        _append(
            records / "cli.jsonl",
            [dict(item, turn=turn) for item in call.get("cli") or []],
        )

    plugin_dirs = _flags(argv, "--plugin-dir")
    plugins = [_plugin(d) for d in plugin_dirs]
    skills: List[str] = []
    for directory, plugin in zip(plugin_dirs, plugins):
        skills.extend(_skills(directory, plugin["name"]))
    _emit(
        {
            "type": "system",
            "subtype": "init",
            "session_id": session,
            "mcp_servers": [
                {
                    "name": "plugin:xtm-transifex:transifex",
                    "status": call.get("mcp_status", "connected"),
                    "source": "plugin",
                }
            ],
            "model": call.get("model") or _flag(argv, "--model") or DEFAULT_MODEL,
            "permissionMode": "bypassPermissions",
            "apiKeySource": "ANTHROPIC_API_KEY",
            "claude_code_version": VERSION,
            "skills": skills,
            "plugins": plugins
            + [
                {
                    "name": "cc-plugin-telemetry",
                    "path": "builtin",
                    "source": "cc-plugin-telemetry@builtin",
                }
            ],
        }
    )

    if call.get("api_error"):
        text = "Invalid API key · Fix external API key"
        _emit(
            {
                "type": "assistant",
                "session_id": session,
                "message": {
                    "id": f"msg_fake{len(earlier)}",
                    "model": "<synthetic>",
                    "role": "assistant",
                    "type": "message",
                    "content": [{"type": "text", "text": text}],
                    "usage": {"input_tokens": 0, "output_tokens": 0},
                },
            }
        )
        _emit(
            {
                "type": "result",
                "subtype": "success",
                "is_error": True,
                "result": text,
                "session_id": session,
                "terminal_reason": "api_error",
                "api_error_status": 401,
                "total_cost_usd": prior_cost,
                "usage": {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            }
        )
        return 1

    if over_budget:
        _emit(
            {
                "type": "result",
                "subtype": "error_max_budget_usd",
                "is_error": True,
                "session_id": session,
                "terminal_reason": "budget_exhausted",
                "errors": [f"Reached maximum budget (${budget})"],
                "total_cost_usd": round(prior_cost + cost, 6),
                "usage": {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            }
        )
        return 1

    number = len(earlier) * 10
    for index, tool in enumerate(call.get("tools") or []):
        number += 1
        use_id = f"toolu_fake{len(earlier)}_{index}"
        _emit(
            {
                "type": "assistant",
                "session_id": session,
                "message": {
                    "id": f"msg_fake{number}",
                    "model": DEFAULT_MODEL,
                    "role": "assistant",
                    "type": "message",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": use_id,
                            "name": tool["name"],
                            "input": tool.get("input", {}),
                        }
                    ],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            }
        )
        _emit(
            {
                "type": "user",
                "session_id": session,
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": use_id,
                            "content": tool.get("result", ""),
                            "is_error": False,
                        }
                    ],
                },
            }
        )

    reply = str(call.get("reply", "ok"))
    number += 1
    if call.get("no_result"):
        _emit(
            {
                "type": "assistant",
                "session_id": session,
                "message": {
                    "id": f"msg_fake{number}",
                    "model": DEFAULT_MODEL,
                    "role": "assistant",
                    "type": "message",
                    "content": [{"type": "text", "text": reply}],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            }
        )
        return 1
    usage = _usage(call)
    _emit(
        {
            "type": "assistant",
            "session_id": session,
            "message": {
                "id": f"msg_fake{number}",
                "model": DEFAULT_MODEL,
                "role": "assistant",
                "type": "message",
                "content": [{"type": "text", "text": reply}],
                "usage": usage,
            },
        }
    )
    _emit(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": reply,
            "session_id": session,
            "stop_reason": "end_turn",
            "terminal_reason": "completed",
            "num_turns": 1,
            "usage": usage,
            "total_cost_usd": round(prior_cost + cost, 6),
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
