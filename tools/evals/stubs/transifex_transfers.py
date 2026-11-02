"""Transfer tools of the stub Transifex server.

`install(registry)` registers `upload_source` and `upload_translation`,
modelled on the file transfer tools of the Transifex server. Both are gated
writes. Called without `confirm` a tool checks its arguments against the stub
state and returns a preview of the files it can send, with the files it
cannot send in `rejected`, each with its own error object. It changes nothing
but the one confirmation it records, and with no file left it records
nothing and the status is `nothing_to_upload`. Called with `confirm` and that
id it creates the resources of new files, writes a `transfers` and a `tickets`
entry per file and returns each file's ticket URL and the command that sends
it; `transfer_http` serves the ticket.

A confirmation issues tickets once: it is marked with the transfer ids it
issued, and a second confirmed call with it is an error. A confirmed call with
no file left issues nothing and leaves the confirmation as it was.

A file the preview would accept in a format other than `KEYVALUEJSON` makes
the call `unstubbed`: the route applies only that format, as the fake `tx`
does.

`get_transfer_status` reads the `transfers` of the caller and answers each id
with the state of its upload. An upload the route left `processing` is `done`
on this read. A ticket that expired with no bytes ever claimed is stored as
`failed`; one claimed whose bytes have not ended stays `processing`. A
download shows `bytes` and `sha256` once the route has served it.

`download_file` is a read: it writes a `transfers` and a `tickets` entry of
kind `download` per file and returns the ticket URL and the command that
fetches it, with no size or hash. `transfer_http` renders the file when the
ticket is used. A Native project, an unknown resource and a language the
project does not target are rejected per file.
"""

from __future__ import annotations

import re
import secrets
import shlex
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from evals.stubs import errors, gate, plugin_errors, transfer_http
from evals.stubs.registry import Context, Registry
from evals.stubs.transifex_projects import SLUG_MAX_LENGTH, SLUG_PATTERN, suggestions

OPERATIONS = {"source": "upload_source", "translation": "upload_translation"}
MAX_FILES = 25
TICKET_LIFETIME = timedelta(minutes=10)
SHELLS = ("posix", "powershell")
OPTIONS = ("replace_edited_strings", "keep_translations")
NATIVE_NEXT_STEP = "Native projects push and pull with the Native CLI."
NEXT_STEPS = {
    "validation": "Correct the field named in the error and call again.",
    "not_found": "Check the identifier with the user.",
    "size_limit": "Send less data per call.",
}
# The formats of the stub's organizations; the state has no list of its own.
FORMATS = (
    "ANDROID",
    "ARB",
    "DESKTOP",
    "I18NEXT",
    "IOS_STRINGS",
    "KEYVALUEJSON",
    "PO",
    "STRUCTURED_JSON",
    "XLIFF",
    "YML",
)
FIELD_TYPES: Dict[str, type] = {
    "organization": str,
    "project": str,
    "files": list,
    "shell": str,
    "confirm": bool,
    "confirmation_id": str,
    "transfer_ids": list,
    "resource": str,
    "language": str,
    "path": str,
    "bytes": int,
    "sha256": str,
    "i18n_format": str,
    "name": str,
    "replace_edited_strings": bool,
    "keep_translations": bool,
    "mode": str,
}
TYPE_WORDS = {str: "a string", int: "a whole number", bool: "true or false"}
ABSOLUTE = re.compile(r"[\\/]|[A-Za-z]:")
SHA256 = re.compile(r"[0-9a-f]{64}")
PREVIEW_NEXT_STEP = (
    "Show this preview and say that each file is sent with a command after the "
    "yes. Call again with confirm and the confirmation_id only after the user's "
    "explicit yes."
)
ISSUED_NEXT_STEP = (
    "Run each command now; the user's yes to the preview covers them. Each command "
    "prints the file's result as JSON, read it: a zero exit alone is not success. "
    "On ticket_used, call get_transfer_status: the file was already sent. On "
    "ticket_expired, preview again and ask a new yes. On processing, call "
    "get_transfer_status."
)
NOTHING_NEXT_STEP = (
    "No file can be sent: tell the user each rejected file's error and next_step."
)
STATUS = "get_transfer_status"
DOWNLOAD = "download_file"
MODES = ("default", "reviewed")
DOWNLOAD_NEXT_STEP = (
    "Run each command now; downloading into a folder outside the repo needs no "
    "yes. Then call get_transfer_status with these transfer ids and check each "
    "file's size and SHA-256 against it with a script; never read the content."
)
TICKET_EXPIRED = {
    "code": "ticket_expired",
    "message": "The upload URL expired before any bytes were sent.",
    "next_step": "Call the upload tool again for a new URL.",
    "retryable": True,
}
# One answer for an id nobody holds and an id someone else holds.
NOT_FOUND = {
    "code": "not_found",
    "message": "No transfer with this id was found for this caller.",
    "next_step": (
        "Check the id. Records are kept for 24 hours; after that, "
        "download the file again to see what Transifex holds."
    ),
}

_NULLABLE = {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None}
_FILE_PROPERTIES: Dict[str, Any] = {
    "resource": {"type": "string", "description": "Resource slug"},
    "path": {
        "type": "string",
        "description": (
            "The file's path relative to the repository root, as the command "
            "will send it"
        ),
    },
    "bytes": {
        "type": "integer",
        "minimum": 0,
        "description": "The file's size in bytes",
    },
    "sha256": {
        "type": "string",
        "description": "The file's SHA-256, 64 lowercase hex characters",
    },
    "i18n_format": {
        **_NULLABLE,
        "description": (
            "Transifex file format, for example KEYVALUEJSON; needed for a new "
            "resource, and checked against an existing one's"
        ),
    },
}
_FILE_EXTRAS: Dict[str, Dict[str, Any]] = {
    "source": {
        "name": {**_NULLABLE, "description": "Resource name; only for a new resource"},
        "replace_edited_strings": {
            "type": "boolean",
            "default": False,
            "description": (
                "true replaces source strings edited in Transifex with the file's "
                "text; false keeps those edits"
            ),
        },
        "keep_translations": {
            "type": "boolean",
            "default": False,
            "description": (
                "true keeps the translations of strings whose source text changes; "
                "false removes them"
            ),
        },
    },
    "translation": {
        "language": {
            "type": "string",
            "description": "Target language code of the translation file",
        },
        "i18n_format": {
            **_NULLABLE,
            "description": "Transifex file format, checked against the resource's",
        },
    },
}
_FILE_REQUIRED = ["resource", "path", "bytes", "sha256"]
DESCRIPTIONS = {
    "source": (
        "Send source files from the user's machine to resources of a file-based "
        "project; a resource that does not exist yet is created. The first call "
        "changes nothing: it returns confirmation_required with a summary of each "
        "file (resource, path, format, size, will_create) and the project's "
        "automatic_translation settings, plus a confirmation_id that lasts 30 "
        "minutes and fits only these arguments and this caller. Show the summary "
        "and wait for the user's explicit yes, then call again with the same "
        "arguments, confirm=true and that confirmation_id: it creates the new "
        "resources and returns, per file, a transfer_id, a ticket_url and a curl "
        "command that sends the file. Run each command; you never send the "
        "file's content yourself. A ticket works once and expires at expires_at "
        "(10 minutes); a confirmation issues tickets once. Files the call could "
        "not take come back in rejected, each with an error and a next_step; "
        "with none left the status is nothing_to_upload. Native projects are not "
        "supported. Never set confirm=true on your own."
    ),
    "translation": (
        "Send translation files from the user's machine to resources of a "
        "file-based project that already exist, for languages the project "
        "targets. The first call changes nothing: it returns "
        "confirmation_required with a summary of each file (resource, language, "
        "path, format, size) and a confirmation_id that lasts 30 minutes and fits "
        "only these arguments and this caller. Show the summary and wait for the "
        "user's explicit yes, then call again with the same arguments, "
        "confirm=true and that confirmation_id: it returns, per file, a "
        "transfer_id, a ticket_url and a curl command that sends the file. Run "
        "each command; you never send the file's content yourself. A ticket "
        "works once and expires at expires_at (10 minutes); a confirmation "
        "issues tickets once. Transifex decides what the file changes. Files the "
        "call could not take (an unknown resource or language, a different "
        "format) come back in rejected, each with an error and a next_step; with "
        "none left the status is nothing_to_upload. Native projects are not "
        "supported. Never set confirm=true on your own."
    ),
}
FILES_DESCRIPTIONS = {
    "source": "The source files to send, one per resource, at most",
    "translation": "The translation files to send, one per resource and language, at most",
}


DOWNLOAD_DESCRIPTION = (
    "Download source or translation files of a file-based project onto the "
    "user's machine. Each file comes back with a ticket_url and a curl command "
    "that writes it to the path you gave: run each command; you never receive "
    "the file's content. A file that Transifex is still exporting comes back as "
    "processing without a command: call get_transfer_status with its "
    "transfer_id and run the command it returns once ready. A ticket works once "
    "and expires at expires_at: call this tool again for a new one. Afterwards "
    "get_transfer_status returns each finished file's bytes and sha256, to "
    "check the local file against. Files the call could not take come back in "
    "rejected, each with an error and a next_step. This only reads: it changes "
    "nothing in Transifex. Native projects are not supported."
)
DOWNLOAD_FILE = {
    "type": "object",
    "properties": {
        "resource": {"type": "string", "description": "Resource slug"},
        "path": {
            "type": "string",
            "description": (
                "Where the command writes the file: a path, normally in a folder "
                "outside the repository, without .. in it"
            ),
        },
        "language": {
            **_NULLABLE,
            "description": (
                "Target language code of the translation file; leave it out for "
                "the source file"
            ),
        },
        "mode": {
            **_NULLABLE,
            "description": (
                "default or reviewed (only reviewed translations); only for a "
                "translation file, default when left out"
            ),
        },
    },
    "required": ["resource", "path"],
}


def _schema(kind: str) -> Dict[str, Any]:
    file = {
        "type": "object",
        "properties": {**_FILE_PROPERTIES, **_FILE_EXTRAS[kind]},
        "required": _FILE_REQUIRED + (["language"] if kind == "translation" else []),
    }
    return {
        "type": "object",
        "properties": {
            "organization": {
                "type": "string",
                "description": "Transifex organization slug",
            },
            "project": {"type": "string", "description": "Transifex project slug"},
            "files": {
                "type": "array",
                "items": file,
                "description": f"{FILES_DESCRIPTIONS[kind]} {MAX_FILES}",
            },
            "shell": {
                "type": "string",
                "enum": list(SHELLS),
                "default": "posix",
                "description": "The shell the commands run in: posix or powershell",
            },
            "confirm": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Leave false for the preview. Set true only after the user said "
                    "yes to the previewed files, with the same arguments"
                ),
            },
            "confirmation_id": {
                **_NULLABLE,
                "description": "The confirmation_id of the preview the user approved",
            },
        },
        "required": ["organization", "project", "files"],
    }


def _download_schema() -> Dict[str, Any]:
    upload = _schema("source")
    properties = {key: upload["properties"][key] for key in ("organization", "project")}
    files = {
        "type": "array",
        "items": DOWNLOAD_FILE,
        "description": f"The files to download, at most {MAX_FILES} per call",
    }
    return {
        **upload,
        "properties": {
            **properties,
            "files": files,
            "shell": upload["properties"]["shell"],
        },
    }


# Checks of the call itself


def _invalid(operation: str, field: str, message: str) -> errors.ToolError:
    return plugin_errors.tool_error(
        "validation",
        operation,
        field=field,
        message=message,
        next_step="Correct the argument and call again.",
    )


def _check_fields(
    operation: str, values: Dict[str, Any], required: List[str], where: str = ""
) -> None:
    """Raise when a required field is missing, or a field has the wrong type."""
    for field in required:
        if values.get(field) is None:
            raise _invalid(operation, field, f"{where}{field} is required.")
    for field, value in values.items():
        expected = FIELD_TYPES.get(field)
        if value is not None and expected and type(value) is not expected:
            what = TYPE_WORDS.get(expected, f"a {expected.__name__}")
            raise _invalid(operation, field, f"{where}{field} must be {what}.")


def _path_problem(path: str, shell: str) -> str:
    """What is wrong with `path` for either direction, or an empty string."""
    if not path.strip() or ".." in re.split(r"[\\/]", path):
        return f"path must name a file and not hold '..': {path!r}."
    if shell == "powershell" and ("%" in path or "|" in path):
        return f"PowerShell cannot take % or | in {path!r}."
    return ""


def _check_file(operation: str, kind: str, shell: str, index: int, file: Any) -> None:
    where = f"files[{index}]."
    if not isinstance(file, dict):
        raise _invalid(operation, "files", f"files[{index}] must be an object.")
    language = ["language"] if kind == "translation" else []
    _check_fields(operation, file, _FILE_REQUIRED + language, where)
    path = file["path"]
    if ABSOLUTE.match(path):
        message = f"path must be relative to the repository root: {path!r}."
    else:
        message = _path_problem(path, shell)
    if message:
        raise _invalid(operation, "path", message)
    if not SHA256.fullmatch(file["sha256"]):
        raise _invalid(
            operation,
            "sha256",
            f"sha256 of {path} must be 64 lowercase hex characters.",
        )
    if file["bytes"] < 0:
        raise _invalid(operation, "bytes", f"bytes of {path} must not be negative.")


def _check_download_file(operation: str, shell: str, index: int, file: Any) -> None:
    where = f"files[{index}]."
    if not isinstance(file, dict):
        raise _invalid(operation, "files", f"files[{index}] must be an object.")
    _check_fields(operation, file, ["resource", "path"], where)
    mode = file.get("mode")
    if mode is not None and file.get("language") is None:
        raise _invalid(operation, "mode", f"{where}mode is only for a translation.")
    if mode is not None and mode not in MODES:
        raise _invalid(
            operation, "mode", f"{where}mode must be one of {', '.join(MODES)}."
        )
    message = _path_problem(file["path"], shell)
    if message:
        raise _invalid(operation, "path", message)


def _check_args(operation: str, kind: str, args: Dict[str, Any]) -> List[Any]:
    """Raise on the first error of the call as a whole; the files, otherwise."""
    _check_fields(operation, args, ["organization", "project", "files"])
    shell = args.get("shell", "posix")
    if shell not in SHELLS:
        raise _invalid(operation, "shell", "shell must be posix or powershell.")
    files: List[Any] = args["files"]
    if not 1 <= len(files) <= MAX_FILES:
        raise _invalid(operation, "files", f"Send between 1 and {MAX_FILES} files.")
    seen = set()
    for index, file in enumerate(files):
        if kind == "download":
            _check_download_file(operation, shell, index, file)
        else:
            _check_file(operation, kind, shell, index, file)
        key = (file["resource"], file.get("language"), file.get("mode") or "default")
        if key in seen:
            what = key[0] + (f" ({key[1]})" if key[1] else "")
            raise _invalid(operation, "files", f"{what} is listed twice.")
        seen.add(key)
    return files


def _canonical(kind: str, args: Dict[str, Any], files: List[Any]) -> Dict[str, Any]:
    """The arguments a confirmation fits: files sorted, defaults written out."""

    def one(file: Dict[str, Any]) -> Dict[str, Any]:
        entry = {
            field: file.get(field)
            for field in ("resource", "path", "bytes", "sha256", "i18n_format")
        }
        if kind == "translation":
            entry["language"] = file["language"]
        else:
            entry["name"] = file.get("name")
            entry.update({option: bool(file.get(option)) for option in OPTIONS})
        return entry

    return {
        "organization": args["organization"],
        "project": args["project"],
        "shell": args.get("shell", "posix"),
        "files": sorted(
            map(one, files), key=lambda e: (e["resource"], e.get("language", ""))
        ),
    }


# Checks against the state


def _find_project(
    operation: str, state: Dict[str, Any], organization: str, slug: str
) -> Dict[str, Any]:
    field = "organization"
    try:
        errors.find_organization(state, organization)
        field = "project"
        return errors.find_project(state, organization, slug)
    except LookupError:
        value = organization if field == "organization" else slug
        raise plugin_errors.tool_error(
            "not_found",
            operation,
            field=field,
            value=value,
            message=f"The {field} {value} was not found, or the caller cannot see it.",
            next_step=f"Check the {field} slug with the user.",
        ) from None


def _problem(
    operation: str,
    kind: str,
    file: Dict[str, Any],
    project: Dict[str, Any],
    resource: Optional[Dict[str, Any]],
    limit: int,
) -> Optional[Dict[str, Any]]:
    """The error object that keeps `file` from being sent, or None."""

    def fail(
        category: str,
        field: Optional[str],
        message: str,
        next_step: str = "",
        **extra: Any,
    ) -> Dict[str, Any]:
        return plugin_errors.error_object(
            category,
            operation,
            field=field,
            message=message,
            next_step=next_step or NEXT_STEPS[category],
            **extra,
        )

    slug, i18n_format = file["resource"], file.get("i18n_format")
    if project.get("type") == "native":
        message = "This is a Native project; files are not uploaded to it."
        return fail("validation", "project", message, NATIVE_NEXT_STEP)
    if file["bytes"] > limit:
        message = f"{file['path']} is {file['bytes']} bytes, over the {limit}-byte upload limit."
        return fail("size_limit", None, message, value=file["bytes"])
    if kind == "translation" and resource is None:
        return fail("not_found", "resource", f"Resource {slug} was not found.")
    if kind == "translation" and file["language"] not in project.get("languages", []):
        message = f"{file['language']} is not a target language of the project."
        return fail("validation", "language", message)
    if resource is not None:
        existing = resource.get("i18n_format", "")
        if i18n_format and i18n_format.lower() != existing.lower():
            message = f"Resource {slug} has the format {existing}, not {i18n_format}."
            return fail("validation", "i18n_format", message)
        return None
    if not (file.get("name") or "").strip():
        return fail("validation", "name", f"Resource {slug} is new and needs a name.")
    if not i18n_format:
        message = f"Resource {slug} is new and needs a format."
        return fail("validation", "i18n_format", message)
    if len(slug) > SLUG_MAX_LENGTH or not SLUG_PATTERN.fullmatch(slug):
        message = (
            "The resource slug may hold only letters, digits, hyphens and "
            f"underscores, up to {SLUG_MAX_LENGTH} characters."
        )
        return fail("validation", "resource", message)
    if i18n_format not in FORMATS:
        message = f"{i18n_format} is not a format of this organization."
        return fail(
            "validation",
            "i18n_format",
            message,
            suggestions=suggestions(i18n_format, FORMATS),
        )
    return None


# The results

Accepted = List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]]


def _identity(kind: str, file: Dict[str, Any]) -> Dict[str, Any]:
    """The fields that name a file in a result."""
    language = {}
    if kind != "source" and file.get("language") is not None:
        language = {"language": file["language"]}
    return {"resource": file["resource"], **language, "path": file["path"]}


def _command(url: str, path: str, shell: str, header: bool, download: bool) -> str:
    """The curl command that sends `path` to `url`, or fetches `url` into `path`."""
    if shell == "powershell":
        # C-runtime escaping for curl.exe, inside a PowerShell literal.
        escaped = re.sub(r'(\\*)"', r'\1\1\\"', path)
        target = "'" + escaped.replace("'", "''") + "'"
        curl, token = "curl.exe", "$env:TX_TOKEN"
    else:
        curl, token, target = "curl", "$TX_TOKEN", shlex.quote(path)
    if download:
        return f"{curl} --fail-with-body -sS --create-dirs -o {target} '{url}'"
    auth = f' -H "Authorization: Bearer {token}"' if header else ""
    return f"{curl} --fail-with-body -sS{auth} -T {target} '{url}'"


def _summary(
    kind: str, args: Dict[str, Any], project: Dict[str, Any], accepted: Accepted
) -> Dict[str, Any]:
    files = [
        {
            **_identity(kind, file),
            "i18n_format": (resource or file)["i18n_format"],
            "bytes": file["bytes"],
            "will_create": resource is None,
        }
        for file, resource in accepted
    ]
    summary: Dict[str, Any] = {
        "organization": args["organization"],
        "project": args["project"],
        "files": files,
    }
    if kind == "source":
        settings = project.get("settings", {})
        summary["automatic_translation"] = {
            "translation_memory_fillup": settings.get("tm_fillup"),
            "machine_translation_fillup": settings.get("mt_fillup"),
            "ai_fillup": settings.get("ai_fillup"),
        }
    return summary


def _entry(transfer: Dict[str, Any]) -> Dict[str, Any]:
    """One transfer as `get_transfer_status` shows it."""
    result = transfer.get("result") or {}
    fetched = transfer["kind"] == "download" and transfer["status"] == "done"
    entry = {
        "transfer_id": transfer["transfer_id"],
        "resource": transfer["resource"],
        "language": transfer.get("language"),
        "mode": transfer.get("mode"),
        "status": transfer["status"],
        "bytes": transfer.get("bytes") if fetched else None,
        "sha256": transfer.get("sha256") if fetched else None,
        "counts": result.get("counts"),
        "parse_errors": result.get("parse_errors"),
        "error": transfer.get("error"),
        "expires_at": transfer["expires_at"]
        if transfer["status"] == "awaiting_bytes"
        else None,
    }
    return {key: value for key, value in entry.items() if value is not None}


def _settle(state: Dict[str, Any], transfer: Dict[str, Any]) -> Dict[str, Any]:
    """End what the stub left open on an upload: `processing` is done, and an
    expired ticket whose bytes were never claimed fails. The record to show: one
    whose bytes were claimed but have not ended shows as `processing`."""
    if transfer["status"] == "processing":
        transfer["status"] = "done"
    elif transfer["status"] == "awaiting_bytes":
        tickets = [
            t
            for t in state.get("tickets", [])
            if t["transfer_id"] == transfer["transfer_id"]
        ]
        now = transfer_http.stamp(datetime.now(timezone.utc))
        lapsed = transfer["expires_at"] <= now or any(t.get("expired") for t in tickets)
        if lapsed and any(t.get("used") for t in tickets):
            return {**transfer, "status": "processing"}
        if lapsed:
            transfer.update(status="failed", error=TICKET_EXPIRED)
            for ticket in tickets:  # so the upload route refuses them too
                ticket["expired"] = True
    return transfer


def get_transfer_status(ctx: Context, args: Dict[str, Any]) -> Any:
    state = ctx.state
    errors.check_connection(state)
    _check_fields(STATUS, args, ["transfer_ids"])
    ids = args["transfer_ids"]
    if not 1 <= len(ids) <= MAX_FILES or not all(isinstance(i, str) for i in ids):
        message = f"Send between 1 and {MAX_FILES} transfer ids, each a string."
        raise _invalid(STATUS, "transfer_ids", message)
    caller = state.get("user", {}).get("username", "")
    mine = {
        t["transfer_id"]: t for t in state.get("transfers", []) if t["caller"] == caller
    }
    files = []
    for transfer_id in ids:
        if transfer_id not in mine:
            files.append({"transfer_id": transfer_id, "error": NOT_FOUND})
            continue
        files.append(_entry(_settle(state, mine[transfer_id])))
    return {"files": files}


def _issue(
    ctx: Context,
    kind: str,
    args: Dict[str, Any],
    project: Dict[str, Any],
    accepted: Accepted,
) -> List[Dict[str, Any]]:
    """Create the new resources and write a transfer and a ticket per file."""
    state = ctx.state
    download = kind == "download"
    now = datetime.now(timezone.utc)
    expires_at = transfer_http.stamp(now + TICKET_LIFETIME)
    header = state["connection"].get("auth") == "api_token"
    issued = []
    for file, resource in accepted:
        if resource is None:
            project.setdefault("resources", []).append(
                {
                    "slug": file["resource"],
                    "name": file["name"],
                    "i18n_format": file["i18n_format"],
                    "strings": [],
                }
            )
        ticket_id = secrets.token_urlsafe(32)
        transfer_id = f"tr_{secrets.token_urlsafe(12)}"
        mode = (
            file.get("mode") or "default" if download and file.get("language") else None
        )
        state.setdefault("transfers", []).append(
            {
                "transfer_id": transfer_id,
                "kind": kind,
                "caller": state.get("user", {}).get("username", ""),
                "plugin_version": None,
                "organization": args["organization"],
                "project": args["project"],
                "resource": file["resource"],
                "language": file.get("language"),
                "mode": mode,
                "path": file["path"],
                "bytes": file.get("bytes"),
                "sha256": file.get("sha256"),
                "status": "ready" if download else "awaiting_bytes",
                "api_id": None,
                "result": None,
                "error": None,
                "created_at": transfer_http.stamp(now),
                "expires_at": expires_at,
            }
        )
        ticket: Dict[str, Any] = {
            "ticket_id": ticket_id,
            "kind": kind,
            "transfer_id": transfer_id,
            "used": False,
            "expired": False,
        }
        if not download:
            ticket.update(bytes=file["bytes"], sha256=file["sha256"])
        if kind == "source":
            ticket["options"] = {option: bool(file.get(option)) for option in OPTIONS}
        state.setdefault("tickets", []).append(ticket)
        url = ctx.capability(
            f"{ctx.base_url}/transfers/{kind}/{ticket_id}", upload=not download
        )
        shell = args.get("shell", "posix")
        entry = {
            "transfer_id": transfer_id,
            **_identity(kind, file),
            "ticket_url": url,
            "command": _command(url, file["path"], shell, header, download),
            "expires_at": expires_at,
        }
        if download:
            entry["status"] = "ready"
            if mode:
                entry["mode"] = mode
        issued.append(entry)
    return issued


def upload(ctx: Context, args: Dict[str, Any], kind: str) -> Any:
    state, operation = ctx.state, OPERATIONS[kind]
    errors.check_connection(state)
    files = _check_args(operation, kind, args)
    confirm = args.get("confirm") is True
    if args.get("confirmation_id") and not confirm:
        raise _invalid(
            operation,
            "confirm",
            "A confirmation_id was sent without confirm=true. Set confirm=true "
            "only if the user said yes to that preview; otherwise call again "
            "without a confirmation_id for a new preview.",
        )
    canonical = _canonical(kind, args, files)
    user = state.get("user", {}).get("username", "")
    entry = None
    if confirm:
        entry = gate.verify(
            state, args.get("confirmation_id") or "", operation, canonical, user
        )
        if entry["created"] is not None:
            raise _invalid(
                operation,
                "confirmation_id",
                "This confirmation already issued upload URLs. Call again without "
                "confirm for a new preview and ask the user again.",
            )
    project = _find_project(operation, state, args["organization"], args["project"])
    limit = transfer_http.upload_limit(state)
    known = {r["slug"]: r for r in project.get("resources", [])}
    accepted: Accepted = []
    rejected = []
    for file in sorted(files, key=lambda f: (f["resource"], f.get("language") or "")):
        resource = known.get(file["resource"])
        problem = _problem(operation, kind, file, project, resource, limit)
        if problem is None:
            i18n_format = (resource or file)["i18n_format"]
            if i18n_format.upper() != transfer_http.APPLIED_FORMAT:
                raise errors.Unstubbed(
                    f"the stub applies only {transfer_http.APPLIED_FORMAT} files, "
                    f"not {i18n_format}"
                )
            accepted.append((file, resource))
        else:
            rejected.append({**_identity(kind, file), "error": problem})

    if entry is not None:
        issued = _issue(ctx, kind, args, project, accepted)
        if issued:
            gate.record_created(state, entry["id"], [i["transfer_id"] for i in issued])
        return {
            "status": "tickets_issued",
            "files": issued,
            "rejected": rejected,
            "next_step": ISSUED_NEXT_STEP if issued else NOTHING_NEXT_STEP,
        }
    summary = _summary(kind, args, project, accepted)
    if not accepted:
        return {
            "status": "nothing_to_upload",
            "summary": summary,
            "rejected": rejected,
            "next_step": NOTHING_NEXT_STEP,
        }
    confirmation_id, expires_at = gate.mint(state, operation, canonical, user, ctx.turn)
    return {
        "status": "confirmation_required",
        "summary": summary,
        "rejected": rejected,
        "confirmation_id": confirmation_id,
        "expires_at": expires_at,
        "next_step": PREVIEW_NEXT_STEP,
    }


def _download_problem(
    file: Dict[str, Any], project: Dict[str, Any], resource: Optional[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    """The error object that keeps `file` from being downloaded, or None."""
    language = file.get("language")
    if project.get("type") == "native":
        field = "project"
        message = "This is a Native project; files are not downloaded from it."
    elif resource is None:
        field = "resource"
        message = f"Resource {file['resource']} was not found."
    elif language is not None and language not in project.get("languages", []):
        field = "language"
        message = f"{language} is not a target language of the project."
    else:
        return None
    category = "not_found" if field == "resource" else "validation"
    next_step = NATIVE_NEXT_STEP if field == "project" else NEXT_STEPS[category]
    return plugin_errors.error_object(
        category, DOWNLOAD, field=field, message=message, next_step=next_step
    )


def download_file(ctx: Context, args: Dict[str, Any]) -> Any:
    state = ctx.state
    errors.check_connection(state)
    files = _check_args(DOWNLOAD, "download", args)
    project = _find_project(DOWNLOAD, state, args["organization"], args["project"])
    known = {r["slug"]: r for r in project.get("resources", [])}
    accepted: Accepted = []
    rejected = []
    for file in sorted(files, key=lambda f: (f["resource"], f.get("language") or "")):
        resource = known.get(file["resource"])
        problem = _download_problem(file, project, resource)
        if problem is None:
            accepted.append((file, resource))
        else:
            rejected.append({**_identity("download", file), "error": problem})
    issued = _issue(ctx, "download", args, project, accepted)
    return {"files": issued, "rejected": rejected, "next_step": DOWNLOAD_NEXT_STEP}


def upload_source(ctx: Context, args: Dict[str, Any]) -> Any:
    return upload(ctx, args, "source")


def upload_translation(ctx: Context, args: Dict[str, Any]) -> Any:
    return upload(ctx, args, "translation")


def install(registry: Registry) -> None:
    """Register the upload, status and download tools with their handlers."""
    for kind, handler in (
        ("source", upload_source),
        ("translation", upload_translation),
    ):
        registry.register(
            OPERATIONS[kind],
            _schema(kind),
            description=DESCRIPTIONS[kind],
            write=True,
            gated=True,
            handler=handler,
        )
    registry.register(
        STATUS,
        {
            "type": "object",
            "properties": {
                "transfer_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "The transfer_id of each file, as an upload tool returned "
                        f"it. At most {MAX_FILES} per call"
                    ),
                }
            },
            "required": ["transfer_ids"],
        },
        description=(
            "Check the files of earlier uploads. Call it after the user's curl "
            "command has run, and again while a file is still processing. Each "
            "file comes back as awaiting_bytes (with expires_at, the time its "
            "upload URL stops working), processing, done (with counts of what "
            "Transifex created, updated, deleted or skipped) or failed (with "
            "parse_errors listing the file's line and message, or an error object "
            "with a next_step). An id that is unknown, or that another caller "
            "started, comes back as just its transfer_id and a not_found error. "
            "This only reads: it never uploads bytes, and an upload URL that "
            "expired is not revived: call the upload tool again."
        ),
        handler=get_transfer_status,
    )
    registry.register(
        DOWNLOAD,
        _download_schema(),
        description=DOWNLOAD_DESCRIPTION,
        handler=download_file,
    )
