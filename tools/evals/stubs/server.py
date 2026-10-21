"""Stub MCP server over stdio.

Speaks newline-delimited JSON-RPC 2.0 (`initialize`, `ping`, `tools/list`,
`tools/call`) and serves the tools of a `Registry` from a stub state file.

    python server.py --state STATE --log LOG --turn TURN [--http-port PORT]

Every call reloads the state file, so a patch written between calls, or by an
earlier server process, is seen by the next call. A handler that changes the
state has it written back before the reply. Each call appends one line to the
log: `seq`, `turn`, `name`, `arguments`, `_meta`, `outcome` and `result`.
`outcome` is `ok`, `error` or `unstubbed`. `result` is the tool's result; for an
error it is the error object the tool raised (`ToolError.body`), else the text.
The turn is the integer held in the `--turn` file, 0 when the file is missing.
While the state says the user is not signed in, `tools/list` lists no tools,
as the hosted server does before sign-in. While it says the server is not
reachable, the server exits at start.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from pathlib import Path
from typing import IO, Any, Dict, List, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.stubs import errors, transifex_projects, transifex_read  # noqa: E402
from evals.stubs.registry import Context, Registry  # noqa: E402

SERVER_NAME = "transifex-stub"
SERVER_VERSION = "0.0.0"
LATEST_PROTOCOL = "2025-06-18"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


def _read_turn(path: Optional[Path]) -> int:
    if path is None:
        return 0
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def _write_json(path: Path, value: Any) -> None:
    """Replace a file in one step, so a reader never sees half a state."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _text_result(text: str, is_error: bool) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


class Server:
    def __init__(
        self,
        registry: Registry,
        state_path: Path,
        log_path: Path,
        turn_path: Optional[Path] = None,
    ) -> None:
        self.registry = registry
        self.state_path = state_path
        self.log_path = log_path
        self.turn_path = turn_path

    # Call log

    def _next_seq(self) -> int:
        try:
            with self.log_path.open("r", encoding="utf-8") as handle:
                return sum(1 for line in handle if line.strip()) + 1
        except FileNotFoundError:
            return 1

    def _log(self, line: Dict[str, Any]) -> None:
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")

    def _signed_in(self) -> bool:
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True
        connection = state.get("connection") if isinstance(state, dict) else None
        return not isinstance(connection, dict) or connection.get("authorized", True)

    # Calls

    def call_tool(
        self, name: str, arguments: Dict[str, Any], meta: Dict[str, Any]
    ) -> Dict[str, Any]:
        turn = _read_turn(self.turn_path)
        tool = self.registry.get(name)
        outcome = "ok"
        result: Any = None
        if tool is None or tool.handler is None:
            outcome = "unstubbed"
            text = errors.unstubbed(name)
            reply = _text_result(text, True)
            result = text
        else:
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                before = copy.deepcopy(state)
                ctx = Context(state=state, turn=turn, tool=name)
                value = tool.handler(ctx, arguments)
                if state != before:
                    _write_json(self.state_path, state)
                text = value if isinstance(value, str) else json.dumps(value)
                reply = _text_result(text, False)
                result = value
            except errors.ToolError as error:  # a message meant to be seen
                outcome = "error"
                text = str(error)
                reply = _text_result(text, True)
                result = text if error.body is None else error.body
            except Exception:  # failures are masked, as the real server does
                outcome = "error"
                text = errors.masked(name)
                reply = _text_result(text, True)
                result = text
        self._log(
            {
                "seq": self._next_seq(),
                "turn": turn,
                "name": name,
                "arguments": arguments,
                "_meta": meta,
                "outcome": outcome,
                "result": result,
            }
        )
        return reply

    # Protocol

    def handle(self, message: Any) -> Optional[Dict[str, Any]]:
        """Answer one JSON-RPC message; notifications get no answer."""
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            return _error(None, INVALID_REQUEST, "invalid request")
        method: str = message["method"]
        if "id" not in message:
            return None
        message_id = message["id"]
        params = message.get("params")
        if not isinstance(params, dict):
            params = {}
        if method == "initialize":
            wanted = params.get("protocolVersion")
            version = wanted if wanted in PROTOCOLS else LATEST_PROTOCOL
            return _ok(
                message_id,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            )
        if method == "ping":
            return _ok(message_id, {})
        if method == "tools/list":
            tools = self.registry.list_entries() if self._signed_in() else []
            return _ok(message_id, {"tools": tools})
        if method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or not name:
                return _error(message_id, INVALID_PARAMS, "tools/call needs a name")
            arguments = params.get("arguments")
            meta = params.get("_meta")
            return _ok(
                message_id,
                self.call_tool(
                    name,
                    arguments if isinstance(arguments, dict) else {},
                    meta if isinstance(meta, dict) else {},
                ),
            )
        return _error(message_id, METHOD_NOT_FOUND, f"method not found: {method}")

    def serve(self, stdin: IO[str], stdout: IO[str]) -> None:
        for line in stdin:
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                reply: Optional[Dict[str, Any]] = _error(
                    None, PARSE_ERROR, "parse error"
                )
            else:
                reply = self.handle(message)
            if reply is not None:
                stdout.write(json.dumps(reply) + "\n")
                stdout.flush()


def _ok(message_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _error(message_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": message_id,
        "error": {"code": code, "message": message},
    }


def _reachable(state_path: Path) -> bool:
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    connection = state.get("connection") if isinstance(state, dict) else None
    return not isinstance(connection, dict) or connection.get("reachable", True)


def default_registry() -> Registry:
    """The mirrored tools, with the read and project handlers installed."""
    registry = Registry()
    transifex_read.install(registry)
    transifex_projects.install(registry)
    return registry


def main(argv: Optional[List[str]] = None, registry: Optional[Registry] = None) -> int:
    parser = argparse.ArgumentParser(description="Stub MCP server over stdio.")
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--turn", type=Path)
    parser.add_argument("--http-port", type=int)
    args = parser.parse_args(argv)
    if not _reachable(args.state):
        return 1  # the host reports that the server failed to connect
    server = Server(registry or default_registry(), args.state, args.log, args.turn)
    server.serve(sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
