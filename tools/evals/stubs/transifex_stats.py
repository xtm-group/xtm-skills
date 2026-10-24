"""Stats handlers of the stub Transifex server.

`install(registry)` gives `get_project_language_stats` and
`get_resource_language_stats` their handlers. Each answers with one row per
target language in the hosted server's fields, counted by the fake CLI's
engine from the stub state, so the counts a skill reads agree with the files
the fake `tx` pulls. The state keeps no change times per language, so the four
`last_*` fields are null. Both tools are read-only, so a call is never a
write. Every handler first checks the connection, as the read handlers do; a
slug that is not in the state raises `LookupError`, which the server masks.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from evals.fakes import txengine
from evals.stubs import errors
from evals.stubs.registry import Context, Handler, Registry

TIMES = (
    "last_update",
    "last_translation_update",
    "last_review_update",
    "last_proofread_update",
)


def _rows(
    ctx: Context, args: Dict[str, Any], resource: Optional[str]
) -> List[Dict[str, Any]]:
    errors.check_connection(ctx.state)
    project = errors.find_project(ctx.state, args["organization"], args["project"])
    rows = txengine.language_stats(project, resource, args.get("languages"))
    return [dict(row, **dict.fromkeys(TIMES)) for row in rows]


def get_project_language_stats(ctx: Context, args: Dict[str, Any]) -> Any:
    return _rows(ctx, args, None)


def get_resource_language_stats(ctx: Context, args: Dict[str, Any]) -> Any:
    return _rows(ctx, args, args["resource"])


HANDLERS: Dict[str, Handler] = {
    "get_project_language_stats": get_project_language_stats,
    "get_resource_language_stats": get_resource_language_stats,
}


def install(registry: Registry) -> None:
    """Give the two stats tools their handlers."""
    for name, handler in HANDLERS.items():
        registry.set_handler(name, handler)
