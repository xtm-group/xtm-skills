"""`plugins`, `unstubbed` and `plugin-tree` graders: what was loaded and called.

`plugins` reads the plugins of the session's init event (Claude Code's built-in
ones are already dropped). `unstubbed` fails on a stub call with no handler or
name, and on a call to the stub server's prefix with a name it doesn't
register. `plugin-tree` fails on any layout finding in the run record.
"""

from __future__ import annotations

from typing import Any, List, Mapping

from evals.graders.base import GraderResult, Run, fail, load_jsonl, ok, tool_uses
from evals.stubs.server import default_registry

__all__ = ["check", "check_plugin_tree", "check_unstubbed"]


def check(record: Mapping[str, Any], spec: Mapping[str, Any], run: Run) -> GraderResult:
    kind = "plugins"
    loaded = [str(p) for p in (record.get("init") or {}).get("plugins") or []]
    wanted = [str(p) for p in spec.get("loaded") or []]
    if not wanted and not spec.get("only"):
        return fail(kind, "plugins needs loaded or only")
    for name in wanted:
        if name not in loaded:
            return fail(
                kind, f"plugin {name} not loaded; loaded: {', '.join(loaded) or 'none'}"
            )
    if spec.get("only"):
        extra = [p for p in loaded if p not in wanted] if wanted else loaded[1:]
        if extra:
            return fail(kind, f"plugin {', '.join(extra)} loaded, expected no other")
    return ok(kind)


def _server_prefixes(record: Mapping[str, Any]) -> List[str]:
    servers = (record.get("init") or {}).get("mcp_servers") or []
    return ["mcp__" + str(name).replace(":", "_") + "__" for name in servers]


def check_unstubbed(
    record: Mapping[str, Any], spec: Mapping[str, Any], run: Run
) -> GraderResult:
    kind = "unstubbed"
    registry = default_registry()
    for call in load_jsonl(run.records / "stub-calls.jsonl"):
        if call.get("outcome") == "unstubbed":
            return fail(
                kind,
                f"call to {call.get('name')} in turn {call.get('turn')} has no stub",
            )
    prefixes = _server_prefixes(record)
    for use in tool_uses(record):
        for prefix in prefixes:
            name = use["name"]
            if name.startswith(prefix) and registry.get(name[len(prefix) :]) is None:
                return fail(
                    kind,
                    f"call to {name[len(prefix) :]} in turn {use['turn']} "
                    "is not a registered tool",
                )
    return ok(kind)


def check_plugin_tree(
    record: Mapping[str, Any], spec: Mapping[str, Any], run: Run
) -> GraderResult:
    kind = "plugin-tree"
    findings = record.get("layout") or []
    if findings:
        shown = "; ".join(
            f"{f.get('path', '')}: {f.get('message', '')}" for f in findings[:5]
        )
        return fail(kind, f"the plugin tree has {len(findings)} findings: {shown}")
    return ok(kind)
