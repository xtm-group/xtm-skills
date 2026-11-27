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
it; `transfer_http` serves the ticket. A caller whose `connection.auth` is
`jwt` is refused before the preview: the command sends `$TX_TOKEN` as Bearer.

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
download shows `bytes` and `sha256` once the route has served it, a done
screenshot its `screenshot` and a done texts file its `match`. A `ready`
download shows its ticket URL, command and expiry again, with a new ticket
when its ticket lapsed or was used; a `processing` one is `ready` on this read.

`download_file` is a read: it writes a `transfers` and a `tickets` entry of
kind `download` per file and returns the ticket URL and the command that
fetches it, with no size or hash. A resource with `stub_download.status:
processing` comes back `processing`, with no ticket and no command, as a file
Transifex is still exporting. `transfer_http` renders the file when the
ticket is used. A Native project, an unknown resource and a language the
project does not target are rejected per file.

`build_command` writes the commands as the Transifex server does: curl with
`-g`, the HTTP status printed with `-w`, a texts file sent with
`--data-binary`, and a download that replaces its target from a `.part` file
only after a 200.
"""

from __future__ import annotations

import re
import secrets
import shlex
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from evals.stubs import errors, gate, plugin_errors, transfer_http
from evals.stubs.registry import Context, Registry
from evals.stubs.transifex_projects import SLUG_MAX_LENGTH, SLUG_PATTERN, suggestions

OPERATIONS = {"source": "upload_source", "translation": "upload_translation"}
MAX_FILES = 25
TICKET_LIFETIME = timedelta(minutes=10)
SHELLS = ("posix", "powershell")
POWERSHELL_REFUSED_CHARS = "%|"
POWERSHELL_QUOTES = "'\u2018\u2019\u201a\u201b"
STATUS_READOUT = "\\nHTTP %{http_code}\\n"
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
    "resources": list,
    "images": list,
    "strings": list,
    "key": str,
    "shell": str,
    "confirm": bool,
    "confirmation_id": str,
    "transfer_ids": list,
    "screenshot_ids": list,
    "name_contains": str,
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
JWT_REFUSED = {
    "message": "File transfers need a Transifex API token sent as Bearer.",
    "next_step": "Connect with an API token or sign in, then call again.",
    "retryable": False,
}
PREVIEW_NEXT_STEP = (
    "Show this preview and say that each file is sent with a command after the "
    "yes. Call again with confirm and the confirmation_id only after the user's "
    "explicit yes."
)
ISSUED_NEXT_STEP = (
    "Run each command now, exactly as given; the user's yes to the preview covers "
    "them. Each command prints the file's result as JSON, then its HTTP status; "
    "read both: a zero exit alone is not success. "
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
    "Run each command now, exactly as given; downloading into a folder outside "
    "the repo needs no yes. Then call get_transfer_status with these transfer ids "
    "and check each file's size and SHA-256 against it with a script; never read "
    "the content."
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
        "description": "The file's SHA-256, 64 hex characters",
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
        "file (resource, path, format, size, will_create, replace_edited_strings, "
        "keep_translations) and the project's automatic_translation settings, plus "
        "a confirmation_id that lasts 30 minutes and fits only these arguments and "
        "this caller. Show the summary and wait for the user's explicit yes, then "
        "call again with the same arguments, confirm=true and that confirmation_id: "
        "it creates the new resources and returns, per file, a transfer_id, a "
        "ticket_url and a curl command that sends the file. Run each command; you "
        "never send the file's content yourself. A ticket URL works once, for 10 "
        "minutes (until expires_at); a transfer_id lasts 24 hours; a confirmation "
        "issues tickets once. Files the call could not take come back in rejected, "
        "each with an error and a next_step; with none left, the preview's status "
        "is nothing_to_upload and a confirmed call returns no files. Native "
        "projects are not supported. Never set confirm=true on your own."
    ),
    "translation": (
        "Send translation files from the user's machine to resources of a "
        "file-based project that already exist, for languages the project targets. "
        "The first call changes nothing: it returns confirmation_required with a "
        "summary of each file (resource, language, path, format, size) and a "
        "confirmation_id that lasts 30 minutes and fits only these arguments and "
        "this caller. Show the summary and wait for the user's explicit yes, then "
        "call again with the same arguments, confirm=true and that confirmation_id: "
        "it returns, per file, a transfer_id, a ticket_url and a curl command that "
        "sends the file. Run each command; you never send the file's content "
        "yourself. A ticket URL works once, for 10 minutes (until expires_at); a "
        "transfer_id lasts 24 hours; a confirmation issues tickets once. Transifex "
        "decides what the file changes. Files the call could not take (an unknown "
        "resource or language, a different format) come back in rejected, each "
        "with an error and a next_step; with none left, the preview's status is "
        "nothing_to_upload and a confirmed call returns no files. Native projects "
        "are not supported. Never set confirm=true on your own."
    ),
}
FILES_DESCRIPTIONS = {
    "source": "The source files to send, one per resource",
    "translation": "The translation files to send, one per resource and language",
}
DOWNLOAD_DESCRIPTION = (
    "Download source or translation files of a file-based project onto the "
    "user's machine. Each file comes back with a ticket_url and a curl command "
    "that writes it to the path you gave: run each command; you never receive the "
    "file's content. A file that Transifex is still exporting comes back as "
    "processing without a command: call get_transfer_status with its transfer_id "
    "and run the command it returns once ready. A ticket URL works once, for 10 "
    "minutes (until expires_at): call this tool again for a new one. A "
    "transfer_id lasts 24 hours. Afterwards get_transfer_status returns each "
    "finished file's bytes and sha256, to check the local file against. Files the "
    "call could not take come back in rejected, each with an error and a "
    "next_step. This only reads: it changes nothing in Transifex. Native projects "
    "are not supported."
)
STATUS_DESCRIPTION = (
    "Check the files of earlier uploads and downloads. Call it after the user's "
    "curl command has run, and again while a file is still processing. Each file "
    "comes back as awaiting_bytes (with expires_at, the time its upload URL stops "
    "working), processing, done (with counts of what Transifex created, updated, "
    "deleted or skipped, or for a texts file the match of its strings) or failed "
    "(with parse_errors listing the file's line and "
    "message, or an error object with a next_step). A download that is ready "
    "comes back with its ticket_url, command and expires_at, and a new one when "
    "its earlier URL lapsed unused. An id that is unknown, or that another caller "
    "started, comes back as just its transfer_id and a not_found error. It "
    "changes no project data, and an upload URL that expired is not revived: call "
    "the upload tool again."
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
            "anyOf": [
                {"type": "string", "enum": list(MODES)},
                {"type": "null"},
            ],
            "default": None,
            "description": (
                "default or reviewed (only reviewed translations); only for a "
                "translation file, default when left out"
            ),
        },
    },
    "required": ["resource", "path"],
}


def _bounded(items: Dict[str, Any], description: str) -> Dict[str, Any]:
    """A list argument of 1 to `MAX_FILES` items."""
    return {
        "type": "array",
        "items": items,
        "minItems": 1,
        "maxItems": MAX_FILES,
        "description": description,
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
            "files": _bounded(file, FILES_DESCRIPTIONS[kind]),
            "shell": {
                "type": "string",
                "enum": list(SHELLS),
                "default": "posix",
                "description": "The shell the commands will run in: posix or powershell",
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
    files = _bounded(DOWNLOAD_FILE, "The files to download")
    return {
        **upload,
        "properties": {
            **properties,
            "files": files,
            "shell": upload["properties"]["shell"],
        },
    }


# Checks of the call itself


def _invalid(
    operation: str, field: str, message: str, **extra: Any
) -> errors.ToolError:
    return plugin_errors.tool_error(
        "validation",
        operation,
        field=field,
        message=message,
        next_step="Correct the argument and call again.",
        **extra,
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


def _control(value: Optional[str]) -> bool:
    return value is not None and any(ord(c) < 32 or ord(c) == 127 for c in value)


def _check_plain(operation: str, file: Dict[str, Any], fields: Tuple[str, ...]) -> None:
    for field in fields:
        if _control(file.get(field)):
            raise _invalid(operation, field, f"{field} has a control character.")


def _check_path(operation: str, path: str, shell: str, field: str = "path") -> None:
    """Refuse a path the command cannot take, in either direction."""
    # "-" is stdin to curl -T and stdout to curl -o
    if not path.strip() or path == "-" or ".." in re.split(r"[\\/]", path):
        message = f"path must name a file and not hold '..': {path!r}."
    elif path[0] in "~$":
        message = (
            f"The command does not expand {path[0]!r}: give an absolute path or "
            f"one relative to the current folder, not {path!r}."
        )
    elif _control(path):
        message = "path has a control character."
    elif shell == "powershell" and any(c in path for c in POWERSHELL_REFUSED_CHARS):
        message = (
            f"PowerShell cannot take any of {POWERSHELL_REFUSED_CHARS} in {path!r}."
        )
    else:
        return
    raise _invalid(operation, field, message)


def _check_file(operation: str, kind: str, shell: str, index: int, file: Any) -> None:
    where = f"files[{index}]."
    if not isinstance(file, dict):
        raise _invalid(operation, "files", f"files[{index}] must be an object.")
    language = ["language"] if kind == "translation" else []
    _check_fields(operation, file, _FILE_REQUIRED + language, where)
    path = file["path"]
    if ABSOLUTE.match(path):
        message = f"path must be relative to the repository root: {path!r}."
        raise _invalid(operation, "path", message)
    _check_plain(operation, file, ("resource", "language", "name"))
    _check_path(operation, path, shell)
    if not SHA256.fullmatch(file["sha256"].lower()):
        message = f"sha256 of {path} must be 64 hex characters."
        raise _invalid(operation, "sha256", message)
    if file["bytes"] < 0:
        raise _invalid(operation, "bytes", f"bytes of {path} must not be negative.")


def _check_download_file(operation: str, shell: str, index: int, file: Any) -> None:
    where = f"files[{index}]."
    if not isinstance(file, dict):
        raise _invalid(operation, "files", f"files[{index}] must be an object.")
    _check_fields(operation, file, ["resource", "path"], where)
    mode = file.get("mode")
    if mode is not None and file.get("language") is None:
        message = "A source file has no mode, so leave it out."
        raise _invalid(operation, "mode", message)
    if mode is not None and mode not in MODES:
        message = f"{where}mode must be one of {', '.join(MODES)}."
        raise _invalid(operation, "mode", message)
    _check_plain(operation, file, ("resource", "language"))
    _check_path(operation, file["path"], shell)


def _check_args(operation: str, kind: str, args: Dict[str, Any]) -> List[Any]:
    """Raise on the first error of the call as a whole; the files, otherwise,
    with each upload's sha256 in lowercase."""
    _check_fields(operation, args, ["organization", "project", "files"])
    shell = args.get("shell", "posix")
    if shell not in SHELLS:
        raise _invalid(operation, "shell", "shell must be posix or powershell.")
    files: List[Any] = args["files"]
    if not 1 <= len(files) <= MAX_FILES:
        raise _invalid(operation, "files", f"Send between 1 and {MAX_FILES} files.")
    seen = set()
    # Case-insensitive: macOS and Windows file systems are.
    paths = set()
    for index, file in enumerate(files):
        if kind == "download":
            _check_download_file(operation, shell, index, file)
        else:
            _check_file(operation, kind, shell, index, file)
        language, mode = file.get("language"), file.get("mode") or "default"
        key = (file["resource"], language, mode)
        if key in seen:
            detail = (
                f"{language or 'source'} {mode}" if kind == "download" else language
            )
            what = file["resource"] + (f" ({detail})" if detail else "")
            raise _invalid(operation, "files", f"{what} is listed twice.")
        seen.add(key)
        if kind == "download" and file["path"].casefold() in paths:
            message = f"Two files would be written to {file['path']!r}."
            raise _invalid(operation, "path", message)
        paths.add(file["path"].casefold())
    if kind == "download":
        return files
    return [{**file, "sha256": file["sha256"].lower()} for file in files]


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


def _posix_literal(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def _escape_double_quotes(value: str) -> str:
    # Each double quote gets a backslash, and the backslashes before it double.
    out: List[str] = []
    backslashes = 0
    for char in value:
        if char == "\\":
            backslashes += 1
            continue
        if char == '"':
            backslashes = backslashes * 2 + 1
        out.append("\\" * backslashes + char)
        backslashes = 0
    out.append("\\" * backslashes)
    return "".join(out)


def _powershell_literal(value: str) -> str:
    # C-runtime escaping for curl.exe, inside a PowerShell literal that PowerShell
    # does not expand. PowerShell ends the literal at any of its single quotes.
    crt = _escape_double_quotes(value)
    for quote in POWERSHELL_QUOTES:
        crt = crt.replace(quote, quote * 2)
    return f"'{crt}'"


def build_command(
    direction: str, url: str, path: str, shell: str, auth_header: bool
) -> str:
    """The command that sends `path` to `url` (`upload`), sends it as the body
    of a PUT (`texts`) or fetches `url` into `path` (`download`), as the
    Transifex server writes it."""
    literal: Callable[[str], str]
    if shell == "powershell":
        curl, token, literal = "curl.exe", "$env:TX_TOKEN", _powershell_literal
        address = _powershell_literal(url)
    else:
        curl, token, literal = "curl", "$TX_TOKEN", shlex.quote
        address = _posix_literal(url)
    base = f"{curl} -g -sS"
    target = literal(path)
    header = f' -H "Authorization: Bearer {token}"' if auth_header else ""
    readout = literal(STATUS_READOUT)
    if direction == "upload":
        return f"{base}{header} -T {target} -w {readout} {address}"
    if direction == "texts":
        data = literal("@" + path)
        return f"{base}{header} -X PUT --data-binary {data} -w {readout} {address}"
    # After a curl failure the part file may hold file content: removed unread.
    part = literal(path + ".part")
    fetch = f"{base} --create-dirs -o {part} -w {literal('%{http_code}')} {address}"
    if shell == "powershell":
        return (
            f"$tx_http = {fetch}; "
            f"if ($LASTEXITCODE -eq 0 -and $tx_http -eq '200') "
            f"{{ Move-Item -Force -LiteralPath {part} -Destination {target} }} "
            f'elseif ($LASTEXITCODE -eq 0) {{ "HTTP $tx_http"; '
            f"Get-Content -LiteralPath {part}; Remove-Item -LiteralPath {part} }} "
            f"else {{ Remove-Item -ErrorAction Ignore -LiteralPath {part} }}"
        )
    return (
        f'tx_http=$({fetch}); case "$?:$tx_http" in '
        f"0:200) mv -f -- {part} {target};; "
        f"0:*) printf 'HTTP %s\\n' \"$tx_http\"; cat -- {part}; "
        f"rm -f -- {part}; false;; "
        f"*) rm -f -- {part}; false;; esac"
    )


def _summary(
    kind: str, args: Dict[str, Any], project: Dict[str, Any], accepted: Accepted
) -> Dict[str, Any]:
    files = []
    for file, resource in accepted:
        options = {o: bool(file.get(o)) for o in OPTIONS} if kind == "source" else {}
        files.append(
            {
                **_identity(kind, file),
                "i18n_format": (resource or file)["i18n_format"],
                "bytes": file["bytes"],
                "will_create": resource is None,
                **options,
            }
        )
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
    status = transfer["status"]
    fetched = transfer["kind"] == "download" and status == "done"
    entry = {
        "transfer_id": transfer["transfer_id"],
        "resource": transfer.get("resource"),
        "name": transfer.get("name"),
        "language": transfer.get("language"),
        "mode": transfer.get("mode"),
        "status": status,
        "counts": result.get("counts"),
        "screenshot": result.get("screenshot"),
        "match": result.get("match"),
        "parse_errors": result.get("parse_errors"),
        "error": transfer.get("error"),
        "expires_at": transfer["expires_at"]
        if status in ("awaiting_bytes", "ready")
        else None,
        "bytes": transfer.get("bytes") if fetched else None,
        "sha256": transfer.get("sha256") if fetched else None,
    }
    return {key: value for key, value in entry.items() if value is not None}


def _tickets_of(state: Dict[str, Any], transfer: Dict[str, Any]) -> List[Any]:
    return [
        t
        for t in state.get("tickets", [])
        if t["transfer_id"] == transfer["transfer_id"]
    ]


def _settle(state: Dict[str, Any], transfer: Dict[str, Any]) -> Dict[str, Any]:
    """End what the stub left open on an upload: `processing` is done, and an
    expired ticket whose bytes were never claimed fails. The record to show: one
    whose bytes were claimed but have not ended shows as `processing`."""
    if transfer["kind"] == "download":
        return transfer
    if transfer["status"] == "processing":
        transfer["status"] = "done"
    elif transfer["status"] == "awaiting_bytes":
        tickets = _tickets_of(state, transfer)
        now = transfer_http.stamp(datetime.now(timezone.utc))
        lapsed = transfer["expires_at"] <= now or any(t.get("expired") for t in tickets)
        if lapsed and any(t.get("used") for t in tickets):
            return {**transfer, "status": "processing"}
        if lapsed:
            transfer.update(status="failed", error=TICKET_EXPIRED)
            for ticket in tickets:  # so the upload route refuses them too
                ticket["expired"] = True
    return transfer


def _ticket_fields(
    ctx: Context, transfer: Dict[str, Any], ticket_id: str, shell: str
) -> Dict[str, str]:
    """The URL, command and expiry of a ticket, as a result shows them. A
    texts ticket sends page text, which changes nothing in Transifex, so its
    URL is not logged as an upload."""
    kind = transfer["kind"]
    direction = kind if kind in ("download", "texts") else "upload"
    url = ctx.capability(
        f"{ctx.base_url}/transfers/{kind}/{ticket_id}", upload=direction == "upload"
    )
    auth = ctx.state["connection"].get("auth")
    header = direction != "download" and auth == "api_token"
    # a texts file has no path of its own: the command sends it by name
    path = transfer.get("path") or transfer["name"]
    command = build_command(direction, url, path, shell, header)
    return {"ticket_url": url, "command": command, "expires_at": transfer["expires_at"]}


def _new_ticket(
    ctx: Context, transfer: Dict[str, Any], shell: str, **fields: Any
) -> Dict[str, str]:
    """Write a ticket for `transfer`, valid for `TICKET_LIFETIME` from now."""
    ticket_id = secrets.token_urlsafe(32)
    ticket = {
        "ticket_id": ticket_id,
        "kind": transfer["kind"],
        "transfer_id": transfer["transfer_id"],
        "used": False,
        "expired": False,
        **fields,
    }
    ctx.state.setdefault("tickets", []).append(ticket)
    now = datetime.now(timezone.utc)
    transfer["expires_at"] = transfer_http.stamp(now + TICKET_LIFETIME)
    return _ticket_fields(ctx, transfer, ticket_id, shell)


def _fetchable(ctx: Context, transfer: Dict[str, Any]) -> Dict[str, str]:
    """A download to fetch: its ticket while that is good, else a new one."""
    shell = transfer.get("shell") or "posix"
    tickets = _tickets_of(ctx.state, transfer)
    now = transfer_http.stamp(datetime.now(timezone.utc))
    good = [t for t in tickets if not t.get("used") and not t.get("expired")]
    transfer["status"] = "ready"
    if good and transfer["expires_at"] > now:
        return _ticket_fields(ctx, transfer, good[-1]["ticket_id"], shell)
    for ticket in tickets:
        ticket["expired"] = True
    return _new_ticket(ctx, transfer, shell)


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
        transfer = _settle(state, mine[transfer_id])
        fields = {}
        if transfer["kind"] == "download" and transfer["status"] in (
            "ready",
            "processing",
        ):
            fields = _fetchable(ctx, transfer)
        files.append({**_entry(transfer), **fields})
    return {"files": files}


def _file_fields(kind: str, file: Dict[str, Any]) -> Dict[str, Any]:
    """What the transfer of a resource file of `kind` records about it."""
    language = file.get("language")
    return {
        "resource": file["resource"],
        "language": language,
        "mode": (file.get("mode") or "default")
        if kind == "download" and language
        else None,
        "path": file["path"],
        "bytes": file.get("bytes"),
        "sha256": file.get("sha256"),
    }


def _record(
    state: Dict[str, Any],
    kind: str,
    args: Dict[str, Any],
    fields: Dict[str, Any],
    status: str,
) -> Dict[str, Any]:
    """Write the transfer of one file, with what it records about the file."""
    now = datetime.now(timezone.utc)
    transfer = {
        "transfer_id": f"tr_{secrets.token_urlsafe(12)}",
        "kind": kind,
        "caller": state.get("user", {}).get("username", ""),
        "plugin_version": None,
        "organization": args["organization"],
        "project": args["project"],
        **fields,
        "status": status,
        "api_id": None,
        "result": None,
        "error": None,
        "created_at": transfer_http.stamp(now),
        "expires_at": transfer_http.stamp(now + TICKET_LIFETIME),
    }
    if kind == "download":
        transfer["shell"] = args.get("shell", "posix")
    state.setdefault("transfers", []).append(transfer)
    return transfer


def _issue(
    ctx: Context,
    kind: str,
    args: Dict[str, Any],
    project: Dict[str, Any],
    accepted: Accepted,
) -> List[Dict[str, Any]]:
    """Create the new resources and write a transfer and a ticket per file."""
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
        fields = _file_fields(kind, file)
        transfer = _record(ctx.state, kind, args, fields, "awaiting_bytes")
        declared: Dict[str, Any] = {"bytes": file["bytes"], "sha256": file["sha256"]}
        if kind == "source":
            declared["options"] = {o: bool(file.get(o)) for o in OPTIONS}
        shell = args.get("shell", "posix")
        issued.append(
            {
                "transfer_id": transfer["transfer_id"],
                **_identity(kind, file),
                **_new_ticket(ctx, transfer, shell, **declared),
            }
        )
    return issued


def _confirmed_entry(
    state: Dict[str, Any], operation: str, args: Dict[str, Any], canonical: Any
) -> Optional[Dict[str, Any]]:
    """The gate entry a `confirm` call names, or None for a preview call.

    A `confirmation_id` without `confirm`, and a confirmation that already
    issued upload URLs, are refused.
    """
    confirm = args.get("confirm") is True
    if args.get("confirmation_id") is not None and not confirm:
        raise plugin_errors.tool_error(
            "validation",
            operation,
            field="confirm",
            message="A confirmation_id was sent without confirm=true.",
            next_step=(
                "Set confirm=true only if the user said yes to that preview; "
                "otherwise call again without a confirmation_id for a new preview."
            ),
        )
    if not confirm:
        return None
    user = state.get("user", {}).get("username", "")
    entry: Dict[str, Any] = gate.verify(
        state, args.get("confirmation_id") or "", operation, canonical, user
    )
    if entry["created"] is not None:
        raise plugin_errors.tool_error(
            "validation",
            operation,
            field="confirmation_id",
            message="This confirmation already issued upload URLs.",
            next_step=(
                "Call again without confirm for a new preview and ask the user again."
            ),
        )
    return entry


def _refuse_jwt(state: Dict[str, Any], operation: str) -> None:
    """A JWT caller gets no ticket: the command sends `$TX_TOKEN` as Bearer."""
    if state["connection"].get("auth") == "jwt":
        raise plugin_errors.tool_error("authentication", operation, **JWT_REFUSED)


def _respond(
    ctx: Context,
    operation: str,
    canonical: Any,
    entry: Optional[Dict[str, Any]],
    rejected: List[Any],
    issue: Callable[[], List[Dict[str, Any]]],
    summary: Callable[[], Dict[str, Any]],
    key: str = "files",
    steps: Tuple[str, str] = (PREVIEW_NEXT_STEP, NOTHING_NEXT_STEP),
) -> Dict[str, Any]:
    """The answer of a gated upload: with a confirmed `entry`, the tickets
    `issue` writes, under `key`; else the preview of `summary`, with nothing to
    upload when it accepts nothing. `steps`: the preview's and the nothing
    left's next steps."""
    state = ctx.state
    preview_step, nothing_step = steps
    if entry is not None:
        issued = issue()
        if issued:
            gate.record_created(state, entry["id"], [i["transfer_id"] for i in issued])
        return {
            "status": "tickets_issued",
            key: issued,
            "rejected": rejected,
            "next_step": ISSUED_NEXT_STEP if issued else nothing_step,
        }
    shown = summary()
    if not shown[key]:
        return {
            "status": "nothing_to_upload",
            "summary": shown,
            "rejected": rejected,
            "next_step": nothing_step,
        }
    user = state.get("user", {}).get("username", "")
    confirmation_id, expires_at = gate.mint(state, operation, canonical, user, ctx.turn)
    return {
        "status": "confirmation_required",
        "summary": shown,
        "rejected": rejected,
        "confirmation_id": confirmation_id,
        "expires_at": expires_at,
        "next_step": preview_step,
    }


def upload(ctx: Context, args: Dict[str, Any], kind: str) -> Any:
    state, operation = ctx.state, OPERATIONS[kind]
    errors.check_connection(state)
    _refuse_jwt(state, operation)
    files = _check_args(operation, kind, args)
    canonical = _canonical(kind, args, files)
    entry = _confirmed_entry(state, operation, args, canonical)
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

    return _respond(
        ctx,
        operation,
        canonical,
        entry,
        rejected,
        issue=lambda: _issue(ctx, kind, args, project, accepted),
        summary=lambda: _summary(kind, args, project, accepted),
    )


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
    issued = []
    rejected = []
    order = sorted(
        files,
        key=lambda f: (f["resource"], f.get("language") or "", f.get("mode") or ""),
    )
    for file in order:
        resource = known.get(file["resource"])
        problem = _download_problem(file, project, resource)
        if problem is not None:
            rejected.append({**_identity("download", file), "error": problem})
            continue
        # A file Transifex is still exporting has no ticket yet.
        stub = (resource or {}).get("stub_download", {})
        exporting = stub.get("status") == "processing"
        status = "processing" if exporting else "ready"
        transfer = _record(
            state, "download", args, _file_fields("download", file), status
        )
        named = {
            "transfer_id": transfer["transfer_id"],
            "resource": file["resource"],
            "language": file.get("language"),
            "mode": transfer["mode"],
            "path": file["path"],
            "status": status,
        }
        entry = {key: value for key, value in named.items() if value is not None}
        if not exporting:
            entry.update(_new_ticket(ctx, transfer, transfer["shell"]))
        issued.append(entry)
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
                "transfer_ids": _bounded(
                    {"type": "string"},
                    "The transfer_id of each file, as upload_source, "
                    "upload_translation or download_file returned it",
                )
            },
            "required": ["transfer_ids"],
        },
        description=STATUS_DESCRIPTION,
        handler=get_transfer_status,
    )
    registry.register(
        DOWNLOAD,
        _download_schema(),
        description=DOWNLOAD_DESCRIPTION,
        handler=download_file,
    )
