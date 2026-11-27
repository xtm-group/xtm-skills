"""Stub MCP server over stdio.

Speaks newline-delimited JSON-RPC 2.0 (`initialize`, `ping`, `tools/list`,
`tools/call`) and serves the tools of a `Registry` from a stub state file.

    python server.py --state STATE --log LOG --turn TURN [--http-port PORT]

Every call reloads the state file, so a patch written between calls, or by an
earlier server process, is seen by the next call. A handler that changes the
state has it written back before the reply. Each call appends one line to the
log: `seq`, `turn`, `name`, `arguments`, `_meta`, `outcome` and `result`, and
`capabilities` (`[{"url", "upload"}]`) when the handler handed out URLs.
`outcome` is `ok`, `error` or `unstubbed` (no handler, or one that raised
`errors.Unstubbed`). `result` is the tool's result; for an
error it is the error object the tool raised (`ToolError.body`), else the text.
A pseudo-tool call a handler or route logs is a line of its own with the same
fields and `pseudo: true`. The turn is the integer held in the `--turn` file,
0 when the file is missing.
With `--http-port` and any route registered, the routes are served on
`--http-host` (default `127.0.0.1`) at that port (`local_http`) while the server runs; a port still
taken after about two seconds leaves the tools served without routes. Route requests
and tool calls take turns on one lock, so the state file and the log stay
consistent; a route that fails answers 500 and changes nothing.
While the state says the user is not signed in, `tools/list` lists no tools,
as the hosted server does before sign-in. While it says the server is not
reachable, the server exits at start.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import IO, Any, Dict, List, Optional, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals import stubstate  # noqa: E402
from evals.stubs import (  # noqa: E402
    errors,
    local_http,
    transfer_http,
    transifex_context,
    transifex_projects,
    transifex_read,
    transifex_screenshots,
    transifex_stats,
    transifex_transfers,
)
from evals.stubs.registry import Context, Registry  # noqa: E402

SERVER_NAME = "transifex-stub"
SERVER_VERSION = "0.0.0"
LATEST_PROTOCOL = "2025-06-18"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
BIND_ATTEMPTS = 10
BIND_PAUSE_SECONDS = 0.2


def _read_turn(path: Optional[Path]) -> int:
    if path is None:
        return 0
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def _text_result(text: str, is_error: bool) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


class Server:
    def __init__(
        self,
        registry: Registry,
        state_path: Path,
        log_path: Path,
        turn_path: Optional[Path] = None,
        base_url: str = "",
    ) -> None:
        self.registry = registry
        self.state_path = state_path
        self.log_path = log_path
        self.turn_path = turn_path
        self.base_url = base_url
        self.lock = threading.Lock()

    # Call log

    def _next_seq(self) -> int:
        try:
            with self.log_path.open("r", encoding="utf-8") as handle:
                return sum(1 for line in handle if line.strip()) + 1
        except FileNotFoundError:
            return 1

    def _log(self, line: Dict[str, Any]) -> None:
        line = {"seq": self._next_seq(), **line}
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")

    def _save(self, ctx: Context, before: Any) -> None:
        """Write back a changed state, then log the pseudo-tool calls made."""
        for call in ctx.pseudo_calls:
            if not self.registry.is_pseudo(call["name"]):
                raise ValueError(f"pseudo-tool {call['name']} is not registered")
        if ctx.state != before:
            stubstate.write(self.state_path, ctx.state)
        for call in ctx.pseudo_calls:
            self._log(
                {
                    "turn": ctx.turn,
                    "name": call["name"],
                    "arguments": call["arguments"],
                    "_meta": {},
                    "outcome": "ok",
                    "result": call["result"],
                    "pseudo": True,
                }
            )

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
        with self.lock:
            return self._call_tool(name, arguments, meta)

    def _call_tool(
        self, name: str, arguments: Dict[str, Any], meta: Dict[str, Any]
    ) -> Dict[str, Any]:
        turn = _read_turn(self.turn_path)
        capabilities: List[Dict[str, Any]] = []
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
                ctx = Context(state=state, turn=turn, tool=name, base_url=self.base_url)
                value = tool.handler(ctx, arguments)
                self._save(ctx, before)
                capabilities = ctx.capabilities
                text = value if isinstance(value, str) else json.dumps(value)
                reply = _text_result(text, False)
                result = value
            except errors.Unstubbed as gap:  # beyond the stub: fails the case
                outcome = "unstubbed"
                text = f"{errors.unstubbed(name)}: {gap}"
                reply = _text_result(text, True)
                result = text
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
        line = {
            "turn": turn,
            "name": name,
            "arguments": arguments,
            "_meta": meta,
            "outcome": outcome,
            "result": result,
        }
        if capabilities:
            line["capabilities"] = capabilities
        self._log(line)
        return reply

    def answer(self, request: BaseHTTPRequestHandler) -> Tuple[int, Any]:
        """Run the route a local HTTP request asks for."""
        route = self.registry.route(request.command, request.path)
        if route is None:
            return 404, {"error": f"no stub route for {request.command} {request.path}"}
        with self.lock:
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                before = copy.deepcopy(state)
                turn = _read_turn(self.turn_path)
                ctx = Context(state=state, turn=turn, base_url=self.base_url)
                status, value = route(ctx, request)
                self._save(ctx, before)
            except Exception:  # a broken route changes nothing
                return 500, {"error": "stub route failed"}
        return status, value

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
    """The mirrored tools, with the read, stats, project, upload and string
    handlers and the transfer route installed."""
    registry = Registry()
    transifex_read.install(registry)
    transifex_stats.install(registry)
    transifex_projects.install(registry)
    transifex_transfers.install(registry)
    transifex_screenshots.install(registry)
    transifex_context.install(registry)
    transfer_http.install(registry)
    return registry


def _start_routes(host: str, port: int, server: Server) -> Optional[HTTPServer]:
    """The routes' host, or None when the port stays taken.

    Every turn's server uses the same port, so the last turn's may hold it for
    a moment. A port that stays taken leaves the tools served without routes."""
    for attempt in range(BIND_ATTEMPTS):
        try:
            return local_http.start(port, server.answer, host)
        except OSError as err:
            if attempt == BIND_ATTEMPTS - 1:
                sys.stderr.write(f"stub routes not served on port {port}: {err}\n")
                return None
            time.sleep(BIND_PAUSE_SECONDS)
    return None


def main(argv: Optional[List[str]] = None, registry: Optional[Registry] = None) -> int:
    parser = argparse.ArgumentParser(description="Stub MCP server over stdio.")
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--turn", type=Path)
    parser.add_argument("--http-port", type=int)
    parser.add_argument("--http-host", default="127.0.0.1")
    args = parser.parse_args(argv)
    if not _reachable(args.state):
        return 1  # the host reports that the server failed to connect
    registry = registry or default_registry()
    base_url = f"http://{args.http_host}:{args.http_port}" if args.http_port else ""
    server = Server(registry, args.state, args.log, args.turn, base_url)
    http = None
    if base_url and registry.has_routes():
        http = _start_routes(args.http_host, args.http_port, server)
    try:
        server.serve(sys.stdin, sys.stdout)
    finally:
        if http is not None:
            http.shutdown()
            http.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
