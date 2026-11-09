"""Stream-JSON events of one `claude -p` call: `read_events` and `parse_events`.

Dev tooling; never shipped.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set

__all__ = ["BUDGET_SUBTYPE", "TOKEN_FIELDS", "parse_events", "read_events"]

BUDGET_SUBTYPE = "error_max_budget_usd"
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


def _block_key(message_id: Any, block: Mapping[str, Any]) -> str:
    return f"{message_id}|{json.dumps(block, sort_keys=True)}"


def _names(items: Any, key: str = "name") -> List[str]:
    names: List[str] = []
    for item in items or []:
        if isinstance(item, Mapping):
            names.append(str(item.get(key, "")))
        else:
            names.append(str(item))
    return names


def _status(items: Any) -> Dict[str, str]:
    """Each MCP server's connection status (`connected`, `failed`, ...) by name."""
    return {
        str(item.get("name", "")): str(item.get("status", ""))
        for item in items or []
        if isinstance(item, Mapping)
    }


def _plugin_names(items: Any) -> List[str]:
    """Names of the plugins the session loaded, without Claude Code's built-in ones."""
    names: List[str] = []
    for item in items or []:
        if not isinstance(item, Mapping):
            continue
        if str(item.get("source", "")).endswith("@builtin"):
            continue
        names.append(str(item.get("name", "")))
    return names


def _refused(events: Sequence[Mapping[str, Any]]) -> Set[str]:
    """Ids of the tool calls Claude Code refused before running them.

    Such a call's result is a `<tool_use_error>` (a parameter the session does
    not allow, for example); a command that ran and failed is not one.
    """
    ids: Set[str] = set()
    for event in events:
        if event.get("type") != "user":
            continue
        for block in (event.get("message") or {}).get("content") or []:
            if (
                isinstance(block, Mapping)
                and block.get("type") == "tool_result"
                and block.get("is_error") is True
                and str(block.get("content", "")).startswith("<tool_use_error>")
            ):
                ids.add(str(block.get("tool_use_id", "")))
    return ids


def parse_events(events: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Read the events of one call.

    Returns `init` (the init event or None), `session_id`, `model`,
    `claude_code`, `plugins`, `skills`, `mcp_servers` (names), `mcp_status`
    (name to status), `tools` (the host's tool names), `shown` (the
    text the agent showed), `tool_uses` (`{"name", "input"}` in order, with
    `"refused": True` on a call Claude Code refused before running it),
    `last_message` (the result's text), `result` (the `result` event or None)
    and `usage`. An assistant message that spans several events repeats its
    id, so each content block counts once.
    """
    init: Optional[Mapping[str, Any]] = None
    result: Optional[Mapping[str, Any]] = None
    shown: List[str] = []
    tool_uses: List[Dict[str, Any]] = []
    seen = set()
    session_id = ""
    refused = _refused(events)
    for event in events:
        kind = event.get("type")
        if event.get("session_id") and not session_id:
            session_id = str(event["session_id"])
        if kind == "system" and event.get("subtype") == "init":
            init = event
        elif kind == "result":
            result = event
        elif kind == "assistant":
            message = event.get("message") or {}
            for block in message.get("content") or []:
                if not isinstance(block, Mapping):
                    continue
                key = _block_key(message.get("id"), block)
                if key in seen:
                    continue
                seen.add(key)
                if block.get("type") == "text":
                    shown.append(str(block.get("text", "")))
                elif block.get("type") == "tool_use":
                    use = {
                        "name": block.get("name", ""),
                        "input": block.get("input", {}),
                    }
                    if block.get("id") in refused:
                        use["refused"] = True
                    tool_uses.append(use)
    last = ""
    if result is not None and isinstance(result.get("result"), str):
        last = str(result["result"])
    elif shown:
        last = shown[-1]
    info: Mapping[str, Any] = init or {}
    return {
        "init": init,
        "session_id": str(info.get("session_id") or session_id),
        "model": str(info.get("model", "")),
        "claude_code": str(info.get("claude_code_version", "")),
        "plugins": _plugin_names(info.get("plugins")),
        "skills": _names(info.get("skills")),
        "mcp_servers": _names(info.get("mcp_servers")),
        "mcp_status": _status(info.get("mcp_servers")),
        "tools": _names(info.get("tools")),
        "shown": shown,
        "tool_uses": tool_uses,
        "last_message": last,
        "result": result,
        "usage": dict((result or {}).get("usage") or {}),
    }


def read_events(stdout: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events
