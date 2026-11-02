"""Local HTTP host for the stub server's routes.

`start(port, answer, host)` serves `<host>:<port>` only (a loopback address,
`127.0.0.1` by default), in a background thread,
until the stub server stops it. `answer(request)` returns the status and a
value: bytes are sent as they are, anything else as JSON. Requests are not
written to stderr: the stub server logs the ones its routes take.
"""

from __future__ import annotations

import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Callable, Tuple

Answer = Callable[[BaseHTTPRequestHandler], Tuple[int, Any]]


class _LoopbackServer(HTTPServer):
    def server_bind(self) -> None:
        # HTTPServer looks up the host's name with `socket.getfqdn`, a reverse
        # DNS query that took ~20 seconds per start on macOS runners. Nothing
        # here reads `server_name`.
        socketserver.TCPServer.server_bind(self)
        self.server_name = str(self.server_address[0])
        self.server_port = self.server_address[1]


def start(port: int, answer: Answer, host: str = "127.0.0.1") -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        # A client that stops sending would hold the one thread, and the lock
        # with it, until it hangs up.
        timeout = 5

        def _reply(self) -> None:
            status, value = answer(self)
            raw = isinstance(value, bytes)
            body = value if raw else json.dumps(value).encode("utf-8")
            self.send_response(status)
            kind = "application/octet-stream" if raw else "application/json"
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_PUT = do_POST = _reply

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = _LoopbackServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
