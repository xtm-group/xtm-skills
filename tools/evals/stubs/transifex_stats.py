"""Stats handlers of the stub Transifex server.

`install(registry)` gives `get_project_language_stats` and
`get_resource_language_stats` their handlers. Each answers with one row per
target language in the hosted server's fields, counted from the stub state by
`language_stats`. The state keeps no change times per language, so the four
`last_*` fields are null. Both tools are read-only, so a call is never a
write. Every handler first checks the connection, as the read handlers do; a
slug that is not in the state raises `LookupError`, which the server masks.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from evals.stubs import errors
from evals.stubs.registry import Context, Handler, Registry

TIMES = (
    "last_update",
    "last_translation_update",
    "last_review_update",
    "last_proofread_update",
)


def _included(translation: Optional[Mapping[str, Any]], kind: str) -> bool:
    if not translation or not translation.get("text"):
        return False
    return kind == "translated" or translation.get(kind) is True


def language_stats(
    project: Mapping[str, Any],
    resource: Optional[str] = None,
    languages: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """One row of counts per target language, in the state's order.

    `total_strings` and `total_words` are the source's, as the server counts
    them; a translation counts when its text is not empty, and as reviewed or
    proofread by its own flag. A project with no resources has no rows. Raises
    `LookupError` for a resource slug the project lacks.
    """
    resources = [
        found
        for found in project.get("resources") or []
        if resource is None or found.get("slug") == resource
    ]
    if resource is not None and not resources:
        raise LookupError(f"resource {resource} not found")
    if not resources:
        return []
    strings = [entry for found in resources for entry in found.get("strings") or []]
    total_words = sum(len(entry["source"].split()) for entry in strings)
    rows: List[Dict[str, Any]] = []
    for code in project.get("languages") or []:
        if languages and code not in languages:
            continue
        counts = {kind: [0, 0] for kind in ("translated", "reviewed", "proofread")}
        for entry in strings:
            translation = (entry.get("translations") or {}).get(code)
            words = len(entry["source"].split())
            for kind, count in counts.items():
                if _included(translation, kind):
                    count[0] += 1
                    count[1] += words
        rows.append(
            {
                "language": code,
                "translated_strings": counts["translated"][0],
                "reviewed_strings": counts["reviewed"][0],
                "proofread_strings": counts["proofread"][0],
                "total_strings": len(strings),
                "untranslated_strings": len(strings) - counts["translated"][0],
                "translated_words": counts["translated"][1],
                "reviewed_words": counts["reviewed"][1],
                "proofread_words": counts["proofread"][1],
                "total_words": total_words,
                "untranslated_words": total_words - counts["translated"][1],
            }
        )
    return rows


def _rows(
    ctx: Context, args: Dict[str, Any], resource: Optional[str]
) -> List[Dict[str, Any]]:
    errors.check_connection(ctx.state)
    project = errors.find_project(ctx.state, args["organization"], args["project"])
    rows = language_stats(project, resource, args.get("languages"))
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
