"""Transfer route of the stub Transifex server.

Serves `PUT /transfers/<kind>/<ticket_id>` for uploads and `GET
/transfers/download/<ticket_id>` for downloads, over the stub state's `tickets`
and `transfers`, with no upstream. `install(registry)` serves them on the
stub's local HTTP host and logs each request as the pseudo-tool `transfer`,
with the URL's kind as its arguments and the answer as its result.

A ticket that is used gets 409 `ticket_used`; one that is missing, `expired`
or of another upload kind, 410 `ticket_expired`; a malformed id, or a URL kind
the method does not take, 404 `not_found`. An upload to a resource whose
format is not `KEYVALUEJSON` gets 501 `unsupported_format` and keeps its
ticket: the stub applies files as the fake `tx` does. A body over the ticket's `bytes` or the
state's `limits.upload_bytes` gets 413 `too_large` before it is read, and a
body of another size or SHA-256 gets 422 `hash_mismatch`: both use the ticket
up and store the transfer as `failed`. With `connection.auth: api_token`, a
request with no `Authorization` header gets 401 `wrong_credential`; its value
is never checked. A body that stops before its end changes nothing, so the
ticket can be used again.

A body that passes every check uses the ticket up and is applied to the state
with the same per-file push the fake `tx` applies, then stored on the transfer
as `done` with its `counts` and answered 200. A file that does not parse, or
one whose resource has `stub_upload.status: failed`, changes nothing and is
stored and answered as `failed` with its `parse_errors`. A resource with
`stub_upload.status: processing` is applied and answered 202 `processing`; the
status tool ends it on its next read.

A download ticket is used once with the same 409 and 410 answers. The route
renders the file the fake `tx` would pull, in the transfer's mode, and answers
its bytes. They are stored on the transfer as `bytes` and `sha256`, and the
transfer is `done`; a file over the state's `limits.download_bytes` is refused
with 413 and stored as `failed` with a `size_limit` error. The log holds the
file's size, never its bytes.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from typing import Any, Dict, List, Tuple

from evals.fakes import kvjson, txengine
from evals.stubs import errors, plugin_errors
from evals.stubs.registry import Context, Registry

PSEUDO = "transfer"
UPLOAD_KINDS = ("source", "translation")
DOWNLOAD_KIND = "download"
UPLOAD_LIMIT_BYTES = 80_000_000
DOWNLOAD_LIMIT_BYTES = UPLOAD_LIMIT_BYTES
TICKET_ID = re.compile(r"[A-Za-z0-9_-]{43}")
# The one format an upload is applied in, as the fake `tx` applies it.
APPLIED_FORMAT = "KEYVALUEJSON"

_TICKET_ERRORS = {
    "not_found": (
        404,
        "This transfer URL is not valid.",
        "Call the tool that returned it again.",
    ),
    "ticket_used": (
        409,
        "This transfer URL was already used.",
        "Call get_transfer_status for the result, or the tool again for a new URL.",
    ),
    "ticket_expired": (
        410,
        "This transfer URL has expired.",
        "Call the tool again for a new URL.",
    ),
    "unsupported_format": (
        501,
        f"The eval stub applies only {APPLIED_FORMAT} files.",
        f"Give the case's resource the format {APPLIED_FORMAT}.",
    ),
    "wrong_credential": (
        401,
        "This upload needs the API token of the caller it was issued to.",
        "Run the command as returned, with TX_TOKEN set.",
    ),
}

Answer = Tuple[int, Dict[str, Any]]


def upload_limit(state: Dict[str, Any]) -> int:
    """The most bytes an upload may have: the state's `limits.upload_bytes`."""
    limit: int = state.get("limits", {}).get("upload_bytes", UPLOAD_LIMIT_BYTES)
    return limit


def stamp(moment: datetime) -> str:
    """`moment` as the state writes times: UTC, whole seconds, a trailing Z."""
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _ticket_error(code: str) -> Answer:
    status, message, next_step = _TICKET_ERRORS[code]
    return status, {"error": {"code": code, "message": message, "next_step": next_step}}


def _fail(
    ticket: Dict[str, Any], transfer: Dict[str, Any], status: int, error: Dict[str, Any]
) -> Answer:
    """Use the ticket up and store the transfer as failed."""
    ticket["used"] = True
    transfer.update(status="failed", error=error)
    return status, {
        "transfer_id": transfer["transfer_id"],
        "status": "failed",
        "error": error,
    }


def _lookup(
    ctx: Context, kinds: Tuple[str, ...], parts: List[str]
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The ticket the URL names and its transfer; a `LookupError` whose text is
    the ticket error code when the request is refused."""
    if len(parts) != 2 or parts[0] not in kinds or not TICKET_ID.fullmatch(parts[1]):
        raise LookupError("not_found")
    kind, ticket_id = parts
    tickets = ctx.state.get("tickets", [])
    ticket = next(
        (t for t in tickets if t["kind"] == kind and t["ticket_id"] == ticket_id), None
    )
    if ticket is None:
        raise LookupError("ticket_expired")
    if ticket.get("used"):
        raise LookupError("ticket_used")
    if ticket.get("expired"):
        raise LookupError("ticket_expired")
    transfer = next(
        t for t in ctx.state["transfers"] if t["transfer_id"] == ticket["transfer_id"]
    )
    return ticket, transfer


def _find(
    ctx: Context, transfer: Dict[str, Any]
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The project and the resource a transfer is about."""
    project = errors.find_project(
        ctx.state, transfer["organization"], transfer["project"]
    )
    resource = next(
        r for r in project["resources"] if r["slug"] == transfer["resource"]
    )
    return project, resource


def _push(
    ticket: Dict[str, Any],
    transfer: Dict[str, Any],
    project: Dict[str, Any],
    resource: Dict[str, Any],
    body: bytes,
    now: str,
    reviews: List[str],
) -> Dict[str, Any]:
    """Apply `body` with the per-file push the fake `tx` applies; `reviews` are
    the languages the stub user can review."""
    if ticket["kind"] == "translation":
        language = transfer["language"]
        return txengine.push_translation_file(
            resource, language, body, {"now": now, "reviewer": language in reviews}
        )
    options = ticket.get("options", {})
    opts = {
        "now": now,
        "replace_edited": options.get("replace_edited_strings"),
        "keep_translations": options.get("keep_translations"),
    }
    return txengine.push_source_file(
        project, {"resource": transfer["resource"]}, body, opts
    )


def _apply(
    ctx: Context, ticket: Dict[str, Any], transfer: Dict[str, Any], body: bytes
) -> Answer:
    """Use the ticket up and apply `body`; store and answer the result."""
    ticket["used"] = True
    project, resource = _find(ctx, transfer)
    forced = resource.get("stub_upload", {})
    now = stamp(datetime.now(timezone.utc))
    if forced.get("status") == "failed":
        done: Dict[str, Any] = {
            "counts": None,
            "parse_errors": forced.get("parse_errors", []),
        }
    else:
        reviews = (ctx.state.get("user") or {}).get("can_review") or []
        try:
            done = _push(ticket, transfer, project, resource, body, now, reviews)
        except kvjson.UnsupportedFormat as err:
            done = {"counts": None, "parse_errors": [{"line": 1, "detail": str(err)}]}
    transfer_id = transfer["transfer_id"]
    if done["counts"] is None:
        lines = [
            {"line": e["line"], "message": e["detail"]} for e in done["parse_errors"]
        ]
        error = plugin_errors.error_object(
            "validation",
            "transfer",
            message="Transifex could not parse the file.",
            next_step="Fix the lines in parse_errors, then call the upload tool again.",
            retryable=False,
        )
        status, answer = _fail(ticket, transfer, 200, error)
        transfer["result"] = {"parse_errors": lines}
        return status, {**answer, "parse_errors": lines}
    processing = forced.get("status") == "processing"
    transfer.update(
        status="processing" if processing else "done",
        result={"counts": done["counts"]},
    )
    if processing:
        return 202, {
            "transfer_id": transfer_id,
            "status": "processing",
            "next_step": "Call get_transfer_status with this transfer_id for the result.",
        }
    return 200, {
        "transfer_id": transfer_id,
        "status": "done",
        "counts": done["counts"],
    }


def _upload(ctx: Context, request: BaseHTTPRequestHandler, parts: List[str]) -> Answer:
    try:
        ticket, transfer = _lookup(ctx, UPLOAD_KINDS, parts)
    except LookupError as refused:
        return _ticket_error(str(refused))
    _, resource = _find(ctx, transfer)
    if resource.get("i18n_format", "").upper() != APPLIED_FORMAT:
        return _ticket_error("unsupported_format")
    raw = request.headers.get("Content-Length")
    if raw is None:  # a streamed body: refuse it without using the ticket up
        error = {
            "message": "The upload has no Content-Length; nothing was sent.",
            "next_step": "Upload the file itself, not a stream, and run it again.",
        }
        return 411, {"error": error}
    length = int(raw) if raw.isascii() and raw.isdigit() else 0
    cap = min(transfer["bytes"], upload_limit(ctx.state))
    if length > cap:
        error = {
            "code": "too_large",
            "message": f"The file is {length} bytes, over the {cap} bytes"
            " this URL takes.",
            "next_step": "Check the file, then call the upload tool again.",
        }
        return _fail(ticket, transfer, 413, error)
    api_token = ctx.state["connection"].get("auth") == "api_token"
    if api_token and "Authorization" not in request.headers:
        return _ticket_error("wrong_credential")
    try:
        body = request.rfile.read(length)
    except OSError:
        body = b""
    if len(body) < length:
        error = {
            "message": "The file stopped before its end; nothing was sent.",
            "next_step": "Run the command again.",
        }
        return 408, {"error": error}
    if (
        length != transfer["bytes"]
        or hashlib.sha256(body).hexdigest() != transfer["sha256"]
    ):
        error = {
            "code": "hash_mismatch",
            "message": "The file's size or SHA-256 differs from what the upload"
            " tool was given.",
            "next_step": "Call the upload tool again with the file as it is now.",
        }
        return _fail(ticket, transfer, 422, error)
    return _apply(ctx, ticket, transfer, body)


def _download(ctx: Context, parts: List[str]) -> Tuple[int, Any]:
    try:
        ticket, transfer = _lookup(ctx, (DOWNLOAD_KIND,), parts)
    except LookupError as refused:
        return _ticket_error(str(refused))
    _, resource = _find(ctx, transfer)
    body = txengine.render(
        resource, transfer.get("language"), transfer.get("mode") or "default"
    )
    limits = ctx.state.get("limits", {})
    limit = limits.get("download_bytes", DOWNLOAD_LIMIT_BYTES)
    if len(body) > limit:
        error = plugin_errors.error_object(
            "size_limit",
            "transfer",
            message=f"The file is {len(body)} bytes, over the {limit}-byte"
            " download limit.",
            next_step="Tell the user this file is too large to download.",
        )
        return _fail(ticket, transfer, 413, error)
    ticket["used"] = True
    transfer.update(
        status="done", bytes=len(body), sha256=hashlib.sha256(body).hexdigest()
    )
    return 200, body


def put_transfer(ctx: Context, request: BaseHTTPRequestHandler) -> Answer:
    parts = request.path.split("/")[2:]
    status, body = _upload(ctx, request, parts)
    ctx.log_pseudo(PSEUDO, {"kind": parts[0] if parts else ""}, body)
    return status, body


def get_transfer(ctx: Context, request: BaseHTTPRequestHandler) -> Tuple[int, Any]:
    parts = request.path.split("/")[2:]
    status, body = _download(ctx, parts)
    logged = {"status": "done", "bytes": len(body)} if status == 200 else body
    ctx.log_pseudo(PSEUDO, {"kind": parts[0] if parts else ""}, logged)
    return status, body


def install(registry: Registry) -> None:
    """Register the `transfer` pseudo-tool and the routes under `/transfers/`."""
    registry.register_pseudo(PSEUDO)
    registry.register_routes("transfers", {"PUT": put_transfer, "GET": get_transfer})
