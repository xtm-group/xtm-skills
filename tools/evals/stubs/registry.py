"""Tool registry of the stub MCP server.

A `Registry` starts with the mirrored Transifex tools, loaded from
`tools.json` (name, title, description, input schema and annotations as the
hosted server lists them). Stub modules add their own tools with `register`;
tools that are not in `tools.json` (the project tools of `transifex_projects`)
are registered but not mirrored. A tool without a handler is registered but
unstubbed: the server answers a call to it like a call to an unknown name.

A handler is `handler(ctx, arguments)`. `ctx.state` is the stub state, loaded
for this call; the server saves it back after a handler that changed it.
The handler returns a JSON-serialisable value or a string.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

TOOLS_FILE = Path(__file__).resolve().parent / "tools.json"
WRITE_TOOLS = ("create_task", "edit_task", "set_my_task_assignment")


@dataclass
class Context:
    """What a handler can read and change during one call."""

    state: Any
    turn: int = 0
    tool: str = ""


Handler = Callable[[Context, Dict[str, Any]], Any]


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
            write=entry["name"] in WRITE_TOOLS,
            mirrored=True,
            _entry=entry,
        )
        for entry in entries
    ]


class Registry:
    """Registered tools by name, in registration order."""

    def __init__(self) -> None:
        self._tools: Dict[str, Tool] = {}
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
        if name in self._tools:
            raise ValueError(f"tool {name} is already registered")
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

    def set_handler(self, name: str, handler: Handler) -> None:
        """Give a registered tool its handler."""
        self._tools[name].handler = handler

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def tools(self) -> List[Tool]:
        return list(self._tools.values())

    def list_entries(self) -> List[Dict[str, Any]]:
        return [tool.list_entry() for tool in self._tools.values()]
