"""Tool registry of the stub MCP server.

A `Registry` starts with the mirrored Transifex tools, loaded from
`tools.json` (name, title, description, input schema and annotations as the
hosted server lists them). Stub modules add their own tools with `register`;
tools that are not in `tools.json` (the project tools of `transifex_projects`)
are registered but not mirrored. A tool without a handler is registered but
unstubbed: the server answers a call to it like a call to an unknown name.

A handler is `handler(ctx, arguments)`. `ctx.state` is the stub state, loaded
for this call; the server saves it back after a handler that changed it.
The handler returns a JSON-serialisable value or a string. A URL it hands out
goes through `ctx.capability(url, upload=...)`, so the call log lists it.

`register_pseudo(name)` names calls that do not come through MCP, such as
requests to a stub's local HTTP routes; a handler logs one with
`ctx.log_pseudo(name, arguments, result)`. Pseudo-tools are never listed.
`register_routes(module, routes)` serves `routes` (HTTP method to route
handler) under `/<module>/` on the local HTTP host (`local_http`). A route
handler is `route(ctx, request)`, `request` being the `BaseHTTPRequestHandler`
of the request; it returns the status and a JSON-serialisable value or bytes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

TOOLS_FILE = Path(__file__).resolve().parent / "tools.json"


@dataclass
class Context:
    """What a handler can read and change during one call."""

    state: Any
    turn: int = 0
    tool: str = ""
    base_url: str = ""  # the local HTTP host, `http://127.0.0.1:<port>`
    capabilities: List[Dict[str, Any]] = field(default_factory=list)
    pseudo_calls: List[Dict[str, Any]] = field(default_factory=list)

    def capability(self, url: str, *, upload: bool) -> str:
        """Log `url` as handed out; a command that sends to an upload URL is a write."""
        self.capabilities.append({"url": url, "upload": upload})
        return url

    def log_pseudo(self, name: str, arguments: Dict[str, Any], result: Any) -> None:
        self.pseudo_calls.append(
            {"name": name, "arguments": arguments, "result": result}
        )


Handler = Callable[[Context, Dict[str, Any]], Any]
Route = Callable[[Context, BaseHTTPRequestHandler], Tuple[int, Any]]


@dataclass
class Tool:
    name: str
    input_schema: Dict[str, Any]
    description: str = ""
    title: Optional[str] = None
    annotations: Optional[Dict[str, Any]] = None
    write: bool = False
    gated: bool = False
    mirrored: bool = False
    handler: Optional[Handler] = None
    _entry: Optional[Dict[str, Any]] = field(default=None, repr=False)

    def list_entry(self) -> Dict[str, Any]:
        """The tool as `tools/list` shows it."""
        if self._entry is not None:
            return dict(self._entry)
        entry: Dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }
        if self.title is not None:
            entry["title"] = self.title
        if self.annotations is not None:
            entry["annotations"] = self.annotations
        return entry


def load_mirrored(path: Path = TOOLS_FILE) -> List[Tool]:
    """Read the mirrored tools from `tools.json`."""
    entries: List[Dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return [
        Tool(
            name=entry["name"],
            input_schema=entry["inputSchema"],
            description=entry.get("description", ""),
            title=entry.get("title"),
            annotations=entry.get("annotations"),
            write=(entry.get("annotations") or {}).get("readOnlyHint") is False,
            mirrored=True,
            _entry=entry,
        )
        for entry in entries
    ]


class Registry:
    """Registered tools by name, in registration order."""

    def __init__(self) -> None:
        self._tools: Dict[str, Tool] = {}
        self._pseudo: Set[str] = set()
        self._routes: Dict[str, Dict[str, Route]] = {}
        for tool in load_mirrored():
            self._tools[tool.name] = tool

    def register(
        self,
        name: str,
        input_schema: Dict[str, Any],
        *,
        description: str = "",
        write: bool = False,
        gated: bool = False,
        handler: Optional[Handler] = None,
    ) -> Tool:
        """Add a tool; a name already registered is an error."""
        self._check_new(name)
        tool = Tool(
            name=name,
            input_schema=input_schema,
            description=description,
            write=write,
            gated=gated,
            handler=handler,
        )
        self._tools[name] = tool
        return tool

    def _check_new(self, name: str) -> None:
        if name in self._tools or name in self._pseudo:
            raise ValueError(f"tool {name} is already registered")

    def register_pseudo(self, name: str) -> None:
        self._check_new(name)
        self._pseudo.add(name)

    def is_pseudo(self, name: str) -> bool:
        return name in self._pseudo

    def register_routes(self, module: str, routes: Dict[str, Route]) -> None:
        if module in self._routes:
            raise ValueError(f"routes under /{module}/ are already registered")
        self._routes[module] = dict(routes)

    def has_routes(self) -> bool:
        return bool(self._routes)

    def route(self, method: str, path: str) -> Optional[Route]:
        """The route handler for a request, or `None`."""
        module = path.split("/")[1] if path.startswith("/") else ""
        return self._routes.get(module, {}).get(method)

    def set_handler(self, name: str, handler: Handler) -> None:
        """Give a registered tool its handler."""
        self._tools[name].handler = handler

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def tools(self) -> List[Tool]:
        return list(self._tools.values())

    def list_entries(self) -> List[Dict[str, Any]]:
        return [tool.list_entry() for tool in self._tools.values()]
