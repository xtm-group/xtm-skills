"""Project tools of the stub Transifex server.

`install(registry)` registers `create_project` and `get_project_settings` with
the same rules as the hosted server's tools of those names. A tool the registry
already mirrors from `tools.json` only gets its handler and flags.

`create_project` is a gated write. Called without `confirm` it checks its
arguments against the stub state and returns `confirmation_required` with a
summary and a confirmation id, changing nothing but the one confirmation it
records. Called with `confirm` and that id it creates a private, file-based
project and returns where it lives. Every refusal is an error object of
`plugin_errors`, returned on the call that finds it.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Sequence

from evals.stubs import errors, gate, plugin_errors
from evals.stubs.registry import Context, Handler, Registry

CREATE_OPERATION = "create_project"
SETTINGS_OPERATION = "get_project_settings"
APP_URL = "https://app.transifex.com"
NAME_MAX_LENGTH = 255
SLUG_MAX_LENGTH = 255
SLUG_PATTERN = re.compile(r"[a-zA-Z0-9_-]+")
MAX_SUGGESTIONS = 3

DEFAULT_KNOWN_LANGUAGES = (
    "en",
    "fr",
    "de",
    "es",
    "it",
    "pt",
    "pt_BR",
    "pt_PT",
    "nl",
    "pl",
    "ru",
    "ja",
    "ko",
    "zh_CN",
    "zh_TW",
    "ar",
    "tr",
    "sv",
    "da",
    "fi",
    "nb",
    "cs",
    "el",
    "he",
    "hi",
    "hu",
    "id",
    "ro",
    "sk",
    "th",
    "uk",
    "vi",
    "bg",
    "ca",
    "hr",
    "lt",
    "lv",
    "sl",
    "sr",
    "fa",
    "es_MX",
)

_NULLABLE_STRING: Dict[str, Any] = {
    "anyOf": [{"type": "string"}, {"type": "null"}],
    "default": None,
}
CREATE_PROJECT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "organization": {
            "type": "string",
            "description": "Transifex organization slug",
        },
        "name": {
            "type": "string",
            "description": "Project name, as the user wants it shown",
        },
        "source_language": {
            "type": "string",
            "description": "Source language code, for example en or pt_BR",
        },
        "target_languages": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Target language codes; at least one, never 'all'",
        },
        "slug": {
            **_NULLABLE_STRING,
            "description": "Project slug; omit to derive it from the name",
        },
        "confirm": {
            "type": "boolean",
            "default": False,
            "description": (
                "Leave false for the preview. Set true only after the user said "
                "yes to the previewed summary, with the same arguments"
            ),
        },
        "confirmation_id": {
            **_NULLABLE_STRING,
            "description": "The confirmation_id of the preview the user approved",
        },
    },
    "required": ["organization", "name", "source_language", "target_languages"],
}
GET_PROJECT_SETTINGS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "organization": {
            "type": "string",
            "description": "Transifex organization slug",
        },
        "project": {"type": "string", "description": "Transifex project slug"},
    },
    "required": ["organization", "project"],
}
GET_PROJECT_SETTINGS_DESCRIPTION = (
    "Get what a localization setup needs to know about one project: source "
    "language, target languages (sorted), project type (file_based, native, or "
    "the API's own name for other types) and the state of each automatic "
    "translation setting (translation_memory, machine_translation, ai), each "
    "on, off or unknown. unknown means the API did not say, which is not off. "
    "Use this before pushing source strings; use `get_project` for the "
    "description and timestamps."
)
CREATE_PROJECT_DESCRIPTION = (
    "Create a private, file-based Transifex project. Every other setting keeps "
    "the API default. The first call never creates anything: it checks the "
    "arguments and returns confirmation_required with a summary and a "
    "confirmation_id. Show the summary to the user and wait for an explicit "
    "yes, then call again with the same arguments, confirm=true and that "
    "confirmation_id to create the project. The confirmation_id lasts 30 "
    "minutes and fits only those arguments and this caller. Never set "
    "confirm=true on your own. Returns the created project's slug, name, type, "
    "languages and web_url, or an error object naming the field to fix."
)


# Pure helpers


def derive_slug(name: str) -> str:
    """A slug from a name: ASCII, lowercase, runs of other characters as `-`."""
    ascii_name = (
        unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    return slug[:SLUG_MAX_LENGTH].rstrip("-")


def _fold(code: str) -> str:
    return re.sub(r"[-_\s]", "", code).lower()


def suggestions(code: str, known: Sequence[str]) -> List[str]:
    """Up to three known codes that match `code` ignoring case and separator."""
    needle = _fold(code)
    if not needle:
        return []
    exact = sorted(c for c in known if _fold(c) == needle)
    prefixed = sorted(
        c for c in known if _fold(c).startswith(needle) and c not in exact
    )
    return (exact + prefixed)[:MAX_SUGGESTIONS]


# Errors


def _validation(
    field: str,
    value: Any,
    message: str,
    next_step: str = "Correct the argument and call again.",
    **extra: Any,
) -> errors.ToolError:
    return plugin_errors.tool_error(
        "validation",
        CREATE_OPERATION,
        field=field,
        value=value,
        message=message,
        next_step=next_step,
        **extra,
    )


def _check_types(args: Dict[str, Any]) -> None:
    """Raise when an argument has the wrong type."""
    for field in ("organization", "name", "source_language"):
        if not isinstance(args.get(field), str):
            raise _validation(field, args.get(field), "It must be a string.")
    targets = args.get("target_languages")
    if not isinstance(targets, list) or not all(isinstance(c, str) for c in targets):
        raise _validation(
            "target_languages", targets, "It must be a list of language codes."
        )
    for field in ("slug", "confirmation_id"):
        value = args.get(field)
        if value is not None and not isinstance(value, str):
            raise _validation(field, value, "It must be a string.")
    confirm = args.get("confirm")
    if confirm is not None and not isinstance(confirm, bool):
        raise _validation("confirm", confirm, "It must be true or false.")


def _check_inputs(
    name: str, slug: Optional[str], source: str, targets: List[str]
) -> None:
    """Raise the first error in the arguments themselves."""
    if not name.strip():
        raise _validation("name", name, "The project name is empty.")
    if len(name.strip()) > NAME_MAX_LENGTH:
        raise _validation(
            "name", name, f"The name is over {NAME_MAX_LENGTH} characters."
        )
    if slug is not None:
        if len(slug) > SLUG_MAX_LENGTH or not SLUG_PATTERN.fullmatch(slug):
            raise _validation(
                "slug",
                slug,
                "The slug may hold only letters, digits, hyphens and underscores, "
                f"up to {SLUG_MAX_LENGTH} characters.",
            )
    elif not derive_slug(name):
        raise _validation(
            "slug", "", "No slug can be derived from the name; pass a slug."
        )
    if not source:
        raise _validation("source_language", source, "The source language is empty.")
    if not targets:
        raise _validation(
            "target_languages", targets, "Give at least one target language."
        )
    seen = set()
    for code in targets:
        if code in seen:
            raise _validation("target_languages", code, f"{code} is listed twice.")
        seen.add(code)
    if source in targets:
        raise _validation(
            "target_languages",
            source,
            "The source language cannot also be a target language.",
        )


def _organization(state: Dict[str, Any], slug: str) -> Dict[str, Any]:
    for organization in state.get("organizations", []):
        if organization.get("slug") == slug:
            found: Dict[str, Any] = organization
            return found
    raise plugin_errors.tool_error(
        "not_found",
        CREATE_OPERATION,
        field="organization",
        value=slug,
        message=f"Organization {slug} was not found, or the caller cannot see it.",
        next_step="Check the organization slug with the user.",
    )


def _check_languages(state: Dict[str, Any], source: str, targets: List[str]) -> None:
    known: List[str] = state.get("known_languages", list(DEFAULT_KNOWN_LANGUAGES))
    for code in [source, *targets]:
        if code not in known:
            raise _validation(
                "source_language" if code == source else "target_languages",
                code,
                f"{code} is not a Transifex language code.",
                next_step="Use one of the suggestions, or ask the user for the code.",
                suggestions=suggestions(code, known),
            )


def _check_free(
    organization: Dict[str, Any],
    name: str,
    slug: str,
    entry: Optional[Dict[str, Any]],
) -> None:
    """Raise a conflict when the slug or the name is taken."""
    projects: List[Dict[str, Any]] = organization.get("projects", [])
    for field, value in (("slug", slug), ("name", name)):
        for project in projects:
            if project.get(field) != value:
                continue
            extra: Dict[str, Any] = {}
            ours = False
            if entry is not None:
                ours = entry.get("created") == project["slug"]
                extra["created_by_this_confirmation"] = ours
            if ours:
                message = (
                    f"The project {project['slug']} was created by this confirmation."
                )
                next_step = "Nothing more to do: the project exists."
            else:
                message = (
                    f"A project with the {field} {value!r} already exists in "
                    f"{organization['slug']}."
                )
                next_step = (
                    f"Choose another {field}, or use the existing project "
                    f"{project['slug']}."
                )
            raise plugin_errors.tool_error(
                "conflict",
                CREATE_OPERATION,
                field=field,
                value=value,
                message=message,
                next_step=next_step,
                existing_project=project["slug"],
                **extra,
            )


# create_project


def create_project(ctx: Context, args: Dict[str, Any]) -> Any:
    state = ctx.state
    errors.check_connection(state)
    _check_types(args)
    name: str = args["name"]
    source: str = args["source_language"]
    targets: List[str] = args["target_languages"]
    slug_arg = args.get("slug") or None
    _check_inputs(name, slug_arg, source, targets)
    slug = slug_arg or derive_slug(name)
    canonical = gate.canonical_args(
        {
            "organization": args["organization"],
            "name": name.strip(),
            "slug": slug,
            "source_language": source,
            "target_languages": targets,
        }
    )
    user = state.get("user", {}).get("username", "")
    entry: Optional[Dict[str, Any]] = None
    if args.get("confirm") is True:
        entry = gate.verify(
            state, args.get("confirmation_id") or "", CREATE_OPERATION, canonical, user
        )

    organization = _organization(state, args["organization"])
    _check_languages(state, source, targets)
    _check_free(organization, canonical["name"], slug, entry)
    if not organization.get("can_create_projects", True):
        raise plugin_errors.tool_error(
            "permission",
            CREATE_OPERATION,
            field="organization",
            value=organization["slug"],
            message=f"The caller may not create projects in {organization['slug']}.",
            next_step="Tell the user which access is missing; do not retry.",
            required_access=plugin_errors.REQUIRED_ACCESS_ORG_ADMIN,
        )

    summary = {
        "organization": organization["slug"],
        "name": canonical["name"],
        "slug": slug,
        "source_language": source,
        "target_languages": canonical["target_languages"],
        "type": "file_based",
    }
    if entry is None:
        confirmation_id, expires_at = gate.mint(
            state, CREATE_OPERATION, canonical, user, ctx.turn
        )
        return {
            "status": "confirmation_required",
            "summary": {**summary, "visibility": "private"},
            "confirmation_id": confirmation_id,
            "expires_at": expires_at,
            "next_step": (
                "Show this summary to the user; after an explicit yes, call again "
                "with the same arguments, confirm=true and this confirmation_id."
            ),
        }
    organization.setdefault("projects", []).append(
        {
            "slug": slug,
            "name": canonical["name"],
            "source_language": source,
            "languages": canonical["target_languages"],
            "access": True,
            "private": True,
            "type": "file_based",
            "resources": [],
        }
    )
    gate.record_created(state, entry["id"], slug)
    return {
        **summary,
        "web_url": f"{APP_URL}/{organization['slug']}/{slug}/",
    }


# get_project_settings


def _fillup_state(settings: Dict[str, Any], key: str) -> str:
    value = settings.get(key)
    if value is None:
        return "unknown"
    return "on" if value else "off"


def _settings_project(state: Dict[str, Any], args: Dict[str, Any]) -> Dict[str, Any]:
    """The project, or the error for one that is missing or off limits."""
    slug = args["project"]
    for organization in state.get("organizations", []):
        if organization.get("slug") != args["organization"]:
            continue
        for project in organization.get("projects", []):
            if project.get("slug") != slug:
                continue
            if not project.get("access", True):
                raise plugin_errors.tool_error(
                    "permission",
                    SETTINGS_OPERATION,
                    field="project",
                    value=slug,
                    message=f"The caller has no access to project {slug}.",
                    next_step="Tell the user which access is missing; do not retry.",
                    required_access=plugin_errors.REQUIRED_ACCESS_PROJECT,
                )
            found: Dict[str, Any] = project
            return found
    raise plugin_errors.tool_error(
        "not_found",
        SETTINGS_OPERATION,
        field="project",
        value=slug,
        message=(
            f"Project {slug} was not found in {args['organization']}, "
            "or the caller cannot see it."
        ),
        next_step="Check the project slug with the user.",
    )


def get_project_settings(ctx: Context, args: Dict[str, Any]) -> Any:
    errors.check_connection(ctx.state)
    project = _settings_project(ctx.state, args)
    settings: Dict[str, Any] = project.get("settings", {})
    return {
        "source_language": project.get("source_language", "en"),
        "target_languages": sorted(project.get("languages", [])),
        "type": project.get("type", "file_based"),
        "automatic_translation": {
            "translation_memory": _fillup_state(settings, "tm_fillup"),
            "machine_translation": _fillup_state(settings, "mt_fillup"),
            "ai": _fillup_state(settings, "ai_fillup"),
        },
    }


def _install_tool(
    registry: Registry,
    name: str,
    schema: Dict[str, Any],
    description: str,
    handler: Handler,
    write: bool = False,
    gated: bool = False,
) -> None:
    """Register a tool, or finish one the registry already mirrors."""
    mirrored = registry.get(name)
    if mirrored is None:
        registry.register(
            name,
            schema,
            description=description,
            write=write,
            gated=gated,
            handler=handler,
        )
        return
    mirrored.write = write
    mirrored.gated = gated
    registry.set_handler(name, handler)


def install(registry: Registry) -> None:
    """Register the project tools with their handlers."""
    _install_tool(
        registry,
        CREATE_OPERATION,
        CREATE_PROJECT_SCHEMA,
        CREATE_PROJECT_DESCRIPTION,
        create_project,
        write=True,
        gated=True,
    )
    _install_tool(
        registry,
        SETTINGS_OPERATION,
        GET_PROJECT_SETTINGS_SCHEMA,
        GET_PROJECT_SETTINGS_DESCRIPTION,
        get_project_settings,
    )
