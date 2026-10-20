"""Compare a saved `tools/list` response with `tools.json`, and refresh it.

Usage:
    python refresh_tools.py --from <response file or -> [--tools <file>] [--write]

The response is the reply of the hosted Transifex MCP server to `tools/list`,
saved by hand: the whole JSON-RPC reply, a `{"tools": [...]}` object or a bare
array. The step never contacts a server and needs no token.

It prints a unified diff per tool that differs, named after the tool, and exits
1 when anything differs (0 when nothing does, 2 for an unreadable response).
A tool the response lacks is listed as removed; a tool the file lacks is listed
as new, and is not added by `--write`: its schema is added once the tool is
released. `--write` replaces the file with the response's version of the tools
the file mirrors, keys sorted, and exits 0.
"""

from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

TOOLS_FILE = Path(__file__).resolve().parent / "tools.json"
FIELDS = ("name", "title", "description", "inputSchema", "annotations")


class ResponseError(Exception):
    """The saved response cannot be used."""


def _dump(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)


def _lines(tool: Optional[Dict[str, Any]]) -> List[str]:
    return _dump(tool).splitlines() if tool is not None else []


def _mirrored_fields(tool: Dict[str, Any]) -> Dict[str, Any]:
    return {key: tool[key] for key in FIELDS if key in tool}


def parse_response(text: str) -> List[Dict[str, Any]]:
    """The `tools` array of a saved `tools/list` response."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise ResponseError(f"the response is not JSON: {error}") from error
    if isinstance(data, dict) and isinstance(data.get("result"), dict):
        data = data["result"]
    if isinstance(data, dict):
        data = data.get("tools")
    if not isinstance(data, list) or not all(
        isinstance(tool, dict) and isinstance(tool.get("name"), str) for tool in data
    ):
        raise ResponseError("the response has no `tools` array of named tools")
    return [_mirrored_fields(tool) for tool in data]


def diff_tools(current: List[Dict[str, Any]], fresh: List[Dict[str, Any]]) -> str:
    """Unified diffs of every tool that differs, in the file's order first."""
    old = {tool["name"]: tool for tool in current}
    new = {tool["name"]: tool for tool in fresh}
    parts: List[str] = []
    for name in list(old) + [name for name in new if name not in old]:
        before, after = old.get(name), new.get(name)
        if before == after:
            continue
        if after is None:
            note, to_name = "removed", "/dev/null"
        elif before is None:
            note, to_name = "new", f"response:{name}"
        else:
            note, to_name = "changed", f"response:{name}"
        from_name = f"tools.json:{name}" if before is not None else "/dev/null"
        parts.append(f"# {name}: {note}\n")
        parts.extend(
            line + "\n"
            for line in difflib.unified_diff(
                _lines(before), _lines(after), from_name, to_name, lineterm=""
            )
        )
    return "".join(parts)


def refreshed(
    current: List[Dict[str, Any]], fresh: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """The file's tools as the response has them; its order is kept."""
    new = {tool["name"]: tool for tool in fresh}
    return [new[tool["name"]] for tool in current if tool["name"] in new]


def render(tools: List[Dict[str, Any]]) -> str:
    return _dump(tools) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--from", dest="source", required=True, help="saved response, or - for stdin"
    )
    parser.add_argument("--tools", default=str(TOOLS_FILE), help="the tools file")
    parser.add_argument("--write", action="store_true", help="replace the file")
    args = parser.parse_args(argv)
    try:
        if args.source == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.source).read_text(encoding="utf-8")
        fresh = parse_response(text)
        tools_path = Path(args.tools)
        current: List[Dict[str, Any]] = json.loads(
            tools_path.read_text(encoding="utf-8")
        )
    except (OSError, ValueError, ResponseError) as error:
        print(f"refresh_tools: {error}", file=sys.stderr)
        return 2
    diff = diff_tools(current, fresh)
    if diff:
        sys.stdout.write(diff)
    if args.write:
        tools_path.write_text(render(refreshed(current, fresh)), encoding="utf-8")
        return 0
    return 1 if diff else 0


if __name__ == "__main__":
    sys.exit(main())
