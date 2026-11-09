"""Read handlers of the stub Transifex server.

`install(registry)` gives the seven read tools a skill calls their handlers.
Each one answers from the stub state and mirrors the hosted server's result
fields. Every handler first checks the connection, so a state that is not
signed in, or holds an invalid token, fails the same way for all of them. A
slug that is not in the state raises `LookupError`, which the server masks;
`get_project` instead returns the project tools' error object: `not_found` for an
unknown organization or project, `permission` for a project whose `access` is false.

The state holds no timestamps for projects, so a project is created at a fixed
instant and modified when its newest resource was.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from evals.stubs import errors, plugin_errors
from evals.stubs.registry import Context, Handler, Registry

CREATED = "2026-01-01T00:00:00Z"
DEFAULT_MAX_PROJECTS = 15
MAX_PROJECTS = 150

STAT_FIELDS = (
    "translated_strings",
    "reviewed_strings",
    "proofread_strings",
    "translated_words",
    "reviewed_words",
    "proofread_words",
    "total_strings",
    "total_words",
    "completion_percent",
    "review_percent",
    "proofread_percent",
    "untranslated_strings",
    "untranslated_words",
    "source_strings",
    "source_words",
    "last_update",
    "last_translation_update",
    "last_review_update",
    "last_proofread_update",
)
NAME_SORTS = ("name", "datetime_modified")


def _words(text: str) -> int:
    return len(text.split())


def _resource(state: Dict[str, Any], args: Dict[str, Any]) -> Dict[str, Any]:
    project = errors.find_project(state, args["organization"], args["project"])
    return errors.find_resource(project, args["resource"])


def _modified(project: Dict[str, Any]) -> str:
    stamps = [r["updated"] for r in project.get("resources", []) if "updated" in r]
    return max(stamps) if stamps else CREATED


def _summary(project: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "slug": project["slug"],
        "name": project["name"],
        "source_language": project.get("source_language", "en"),
        "type": project.get("type", "file_based"),
        "archived": project.get("archived", False),
        "datetime_created": CREATED,
        "datetime_modified": _modified(project),
        "description": project.get("description"),
    }


def _stats(project: Dict[str, Any]) -> Dict[str, Any]:
    targets: List[str] = project.get("languages", [])
    strings = [s for r in project.get("resources", []) for s in r.get("strings", [])]
    source_words = sum(_words(s["source"]) for s in strings)
    total_strings = len(strings) * len(targets)
    total_words = source_words * len(targets)
    translated = reviewed = proofread = 0
    translated_words = reviewed_words = proofread_words = 0
    last: Optional[str] = None
    for entry in strings:
        for language in targets:
            translation = entry.get("translations", {}).get(language)
            if not translation or not translation.get("text"):
                continue
            words = _words(entry["source"])
            translated += 1
            translated_words += words
            if translation.get("reviewed"):
                reviewed += 1
                reviewed_words += words
            if translation.get("proofread"):
                proofread += 1
                proofread_words += words
            if entry.get("updated") and (last is None or entry["updated"] > last):
                last = entry["updated"]

    def percent(count: int) -> Optional[float]:
        return round(100 * count / total_strings, 2) if total_strings else None

    return {
        "translated_strings": translated,
        "reviewed_strings": reviewed,
        "proofread_strings": proofread,
        "translated_words": translated_words,
        "reviewed_words": reviewed_words,
        "proofread_words": proofread_words,
        "total_strings": total_strings,
        "total_words": total_words,
        "completion_percent": percent(translated),
        "review_percent": percent(reviewed),
        "proofread_percent": percent(proofread),
        "untranslated_strings": total_strings - translated,
        "untranslated_words": total_words - translated_words,
        "source_strings": len(strings),
        "source_words": source_words,
        "last_update": last,
        "last_translation_update": last,
        "last_review_update": None,
        "last_proofread_update": None,
    }


def get_organizations(ctx: Context, args: Dict[str, Any]) -> Any:
    return [org["slug"] for org in ctx.state.get("organizations", [])]


def get_projects(ctx: Context, args: Dict[str, Any]) -> Any:
    org = errors.find_organization(ctx.state, args["organization"])
    projects = list(org.get("projects", []))
    needle = args.get("name_contains")
    if needle:
        projects = [p for p in projects if needle.lower() in p["name"].lower()]
    if args.get("slug"):
        projects = [p for p in projects if p["slug"] == args["slug"]]
    rows = [_summary(p) for p in projects]
    return {"total_projects": len(rows), "projects": rows}


def get_project(ctx: Context, args: Dict[str, Any]) -> Any:
    name = args["project"]
    try:
        project = errors.find_project(ctx.state, args["organization"], name)
    except LookupError:
        raise plugin_errors.tool_error(
            "not_found",
            "get_project",
            field="project",
            value=name,
            message=(
                f"Project {name} was not found in {args['organization']}, "
                "or the caller cannot see it."
            ),
            next_step="Check the identifier with the user.",
        ) from None
    if not project.get("access", True):
        raise plugin_errors.tool_error(
            "permission",
            "get_project",
            field="project",
            value=name,
            message=f"The caller has no access to project {name}.",
            next_step="Tell the user which access is missing; do not retry.",
            required_access=plugin_errors.REQUIRED_ACCESS_PROJECT,
        )
    settings = project.get("settings", {})
    return {
        "slug": project["slug"],
        "name": project["name"],
        "source_language": project.get("source_language", "en"),
        "description": project.get("description"),
        "type": project.get("type", "file_based"),  # `null` is returned as given
        "translation_memory_fillup": settings.get("tm_fillup", False),
        "machine_translation_fillup": settings.get("mt_fillup", False),
        "ai_fillup": settings.get("ai_fillup"),
        "organization": args["organization"],
        "datetime_created": CREATED,
        "datetime_modified": _modified(project),
    }


def get_resources(ctx: Context, args: Dict[str, Any]) -> Any:
    project = errors.find_project(ctx.state, args["organization"], args["project"])
    slugs = [r["slug"] for r in project.get("resources", [])]
    return {"total_resources": len(slugs), "resources": slugs}


def get_resource(ctx: Context, args: Dict[str, Any]) -> Any:
    resource = _resource(ctx.state, args)
    strings = resource.get("strings", [])
    updated = resource.get("updated", CREATED)
    return {
        "slug": resource["slug"],
        "name": resource["name"],
        "datetime_created": CREATED,
        "datetime_modified": updated,
        "string_count": len(strings),
        "word_count": sum(_words(s["source"]) for s in strings),
        "i18n_format": resource.get("i18n_format", ""),
        "project": args["project"],
        "organization": args["organization"],
    }


def get_languages(ctx: Context, args: Dict[str, Any]) -> Any:
    project = errors.find_project(ctx.state, args["organization"], args["project"])
    return list(project.get("languages", []))


def get_organization_overview(ctx: Context, args: Dict[str, Any]) -> Any:
    org = errors.find_organization(ctx.state, args["organization"])
    limit = args.get("max_projects", DEFAULT_MAX_PROJECTS)
    if not 1 <= limit <= MAX_PROJECTS:
        raise errors.ToolError(f"max_projects must be between 1 and {MAX_PROJECTS}")
    include_stats = args.get("include_stats", True)
    sort_by = args.get("sort_by")
    if sort_by not in (None, *NAME_SORTS) and not include_stats:
        raise errors.ToolError(f"sort_by {sort_by} requires include_stats=true")
    projects = list(org.get("projects", []))
    wanted = args.get("project_slugs")
    if wanted is not None:
        projects = [p for p in projects if p["slug"] in wanted]
    needle = args.get("name_contains")
    if needle:
        projects = [p for p in projects if needle.lower() in p["name"].lower()]
    rows: List[Dict[str, Any]] = []
    for project in projects:
        row = _summary(project)
        stats = _stats(project) if include_stats else {}
        row.update({field: stats.get(field) for field in STAT_FIELDS})
        rows.append(row)
    key = sort_by or "datetime_modified"
    descending = args.get("sort_order") == "desc" or (
        args.get("sort_order") is None and sort_by is None
    )
    rows.sort(
        key=lambda row: (row[key] is None, row[key] if row[key] is not None else 0),
        reverse=descending,
    )
    return {
        "organization": args["organization"],
        "total_projects": len(rows),
        "truncated": len(rows) > limit,
        "max_projects": limit,
        "projects": rows[:limit],
        "failed_projects": [],
    }


HANDLERS: Dict[str, Handler] = {
    "get_organizations": get_organizations,
    "get_projects": get_projects,
    "get_project": get_project,
    "get_resources": get_resources,
    "get_resource": get_resource,
    "get_languages": get_languages,
    "get_organization_overview": get_organization_overview,
}


def _guarded(handler: Handler) -> Callable[[Context, Dict[str, Any]], Any]:
    def run(ctx: Context, arguments: Dict[str, Any]) -> Any:
        errors.check_connection(ctx.state)
        return handler(ctx, arguments)

    return run


def install(registry: Registry) -> None:
    """Give the seven read tools their handlers."""
    for name, handler in HANDLERS.items():
        registry.set_handler(name, _guarded(handler))
