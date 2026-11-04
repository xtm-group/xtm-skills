"""Transfer route of the stub Transifex server.

Serves `PUT /transfers/<kind>/<ticket_id>` for uploads and `GET
/transfers/download/<ticket_id>` for downloads, over the stub state's `tickets`
and `transfers`, with no upstream, answering as the Transifex server's routes
do. `install(registry)` serves them on the stub's local HTTP host and logs each
PUT and GET as the pseudo-tool `transfer`, with the URL's kind as its
arguments and the answer as its result. A HEAD gets 405 and claims nothing.

A ticket that is used gets 409 `ticket_used`; one that is missing, `expired`
or of another upload kind, 410 `ticket_expired`; a malformed id, or a URL kind
the method does not take, 404 `not_found`. An upload to a resource whose
format is not `KEYVALUEJSON` gets 501 `unsupported_format` and keeps its
ticket: the stub applies files as the fake `tx` does. A `Content-Length` that
is not a number gets 400 `bad_length`, and with `connection.auth: api_token` a
request without a Bearer `Authorization` header gets 401 `wrong_credential`;
both keep the ticket, and the token is never checked. A body over the ticket's
`bytes` gets 413 `too_large`, before it is read when its `Content-Length` says
so, and a body of another size or SHA-256 gets 422 `hash_mismatch`: both use
the ticket up, store the transfer as `failed` and answer it with its resource
and language. A body that stops before its end gets 408 and changes nothing,
so the ticket can be used again. A chunked body is read like any other.

A body that passes every check uses the ticket up and is applied to the state
with the same per-file push the fake `tx` applies, then stored on the transfer
as `done` with its `counts` and answered 200. A file that does not parse, or
one whose resource has `stub_upload.status: failed`, changes nothing and is
stored and answered as `failed` with its `parse_errors`. A resource with
`stub_upload.status: processing` is applied and answered 202 `processing`; the
status tool ends it on its next read.

A `screenshot` or `texts` ticket names no resource: the screenshot tools set its
`apply` in `KIND_APPLY`, which gets the body in place of the push above. A
result that holds an `error` uses the ticket up and is stored and answered as
`failed`, with a 422 for a `validation` error and a 502 for any other, as the
server answers what the media service or the match refused. Their answers name
no resource or language.

A download ticket is used once with the same 409 and 410 answers. The route
renders the file the fake `tx` would pull, in the transfer's mode, and answers
its bytes. They are stored on the transfer as `bytes` and `sha256`, and the
transfer is `done`. A file over the state's `limits.download_bytes` is
answered 200 and cut off at the limit, as the server stops relaying it, and
stored as `failed` with a `size_limit` error. The log holds the file's size,
never its bytes.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from typing import Any, Callable, Dict, List, Optional, Tuple

from evals.fakes import kvjson, txengine
from evals.stubs import errors, local_http, plugin_errors
from evals.stubs.registry import Context, Registry

PSEUDO = "transfer"
UPLOAD_KINDS = ("source", "translation", "screenshot")
# The kinds the route takes: `texts` sends page text, which changes nothing in
# Transifex, so it is not an upload the writes grader counts.
ROUTE_KINDS = UPLOAD_KINDS + ("texts",)
# The kinds whose transfer is about one resource file.
FILE_KINDS = ("source", "translation")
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
        "This upload URL needs the API token of the caller it was issued to.",
        "Run the command as given, with TX_TOKEN set to that caller's API token.",
    ),
    "bad_length": (
        400,
        "The Content-Length header is not a number.",
        "Run the command as given.",
    ),
}
_UPLOAD_ERRORS = {
    "too_large": (
        413,
        "The file is larger than the size the upload tool was given.",
        "Check the file, then call the upload tool again with its size and SHA-256.",
    ),
    "hash_mismatch": (
        422,
        "The file sent is not the one the upload tool was given: its size or "
        "SHA-256 differs.",
        "Call the upload tool again with the file's current size and SHA-256.",
    ),
}
STOPPED = plugin_errors.error_object(
    "server",
    "transfer",
    message="The file did not arrive in full.",
    next_step="Run the command again; the URL works until it expires.",
    retryable=True,
)

Answer = Tuple[int, Dict[str, Any]]
# `apply(state, ticket, transfer, body)` of a kind that is not applied as a
# resource file: the result to store, or `{"error": ...}`.
Apply = Callable[
    [Dict[str, Any], Dict[str, Any], Dict[str, Any], bytes], Dict[str, Any]
]
KIND_APPLY: Dict[str, Apply] = {}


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


def _outcome(transfer: Dict[str, Any], status: str, **result: Any) -> Dict[str, Any]:
    """An upload's answer: the transfer, its file and its result."""
    answer: Dict[str, Any] = {"transfer_id": transfer["transfer_id"]}
    if transfer["kind"] in FILE_KINDS:
        answer.update(resource=transfer["resource"], language=transfer.get("language"))
    return {**answer, "status": status, **result}


def _fail(
    ticket: Dict[str, Any], transfer: Dict[str, Any], status: int, error: Dict[str, Any]
) -> Answer:
    """Use the ticket up and store the transfer as failed."""
    ticket["used"] = True
    transfer.update(status="failed", error=error)
    return status, _outcome(transfer, "failed", error=error)


def _refuse(ticket: Dict[str, Any], transfer: Dict[str, Any], code: str) -> Answer:
    status, message, next_step = _UPLOAD_ERRORS[code]
    error = {"code": code, "message": message, "next_step": next_step}
    return _fail(ticket, transfer, status, {**error, "retryable": False})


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
        transfer.update(status="failed", error=error, result={"parse_errors": lines})
        return 200, _outcome(transfer, "failed", parse_errors=lines, error=error)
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
    return 200, _outcome(transfer, "done", counts=done["counts"])


def _chunked(rfile: Any) -> Optional[bytes]:
    """A chunked body; None when it stops before its last chunk."""
    body = b""
    while True:
        size = int(rfile.readline().split(b";")[0], 16)
        if size == 0:
            break
        chunk = rfile.read(size)
        if len(chunk) < size:
            return None
        body += chunk
        rfile.readline()
    while rfile.readline().strip():  # trailer fields
        pass
    return body


def _body(request: BaseHTTPRequestHandler) -> Optional[bytes]:
    """The request's body; None when it stops before its end."""
    declared = request.headers.get("Content-Length")
    chunked = request.headers.get("Transfer-Encoding", "").lower() == "chunked"
    try:
        if declared is not None:
            body = request.rfile.read(int(declared))
            return body if len(body) == int(declared) else None
        return _chunked(request.rfile) if chunked else b""
    except (OSError, ValueError):
        return None


def _bearer(request: BaseHTTPRequestHandler) -> bool:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return scheme.lower() == "bearer" and bool(token.strip())


def _forward(
    ctx: Context,
    apply: Apply,
    ticket: Dict[str, Any],
    transfer: Dict[str, Any],
    body: bytes,
) -> Answer:
    """Use the ticket up and apply `body` with its kind's `apply`."""
    ticket["used"] = True
    result = apply(ctx.state, ticket, transfer, body)
    if "error" in result:
        error = result["error"]
        return _fail(
            ticket, transfer, 422 if error["category"] == "validation" else 502, error
        )
    transfer.update(status="done", result=result)
    return 200, _outcome(transfer, "done", **result)


def _upload(ctx: Context, request: BaseHTTPRequestHandler, parts: List[str]) -> Answer:
    try:
        ticket, transfer = _lookup(ctx, ROUTE_KINDS, parts)
    except LookupError as refused:
        return _ticket_error(str(refused))
    apply = KIND_APPLY.get(ticket["kind"])
    if apply is None:
        _, resource = _find(ctx, transfer)
        if resource.get("i18n_format", "").upper() != APPLIED_FORMAT:
            return _ticket_error("unsupported_format")
    declared = request.headers.get("Content-Length")
    if declared is not None and not (declared.isascii() and declared.isdigit()):
        return _ticket_error("bad_length")
    api_token = ctx.state["connection"].get("auth") == "api_token"
    if api_token and not _bearer(request):
        return _ticket_error("wrong_credential")
    if declared is not None and int(declared) > transfer["bytes"]:
        return _refuse(ticket, transfer, "too_large")
    body = _body(request)
    if body is None:  # nothing was sent: the ticket stays good
        return 408, {"error": STOPPED}
    if len(body) > transfer["bytes"]:
        return _refuse(ticket, transfer, "too_large")
    if (
        len(body) != transfer["bytes"]
        or hashlib.sha256(body).hexdigest() != transfer["sha256"]
    ):
        return _refuse(ticket, transfer, "hash_mismatch")
    if apply is not None:
        return _forward(ctx, apply, ticket, transfer, body)
    return _apply(ctx, ticket, transfer, body)


def _download(ctx: Context, parts: List[str]) -> Tuple[int, Any, Any]:
    """The status, the answer and what the log holds for the answer."""
    try:
        ticket, transfer = _lookup(ctx, (DOWNLOAD_KIND,), parts)
    except LookupError as refused:
        status, error = _ticket_error(str(refused))
        return status, error, error
    _, resource = _find(ctx, transfer)
    body = txengine.render(
        resource, transfer.get("language"), transfer.get("mode") or "default"
    )
    ticket["used"] = True
    limits = ctx.state.get("limits", {})
    limit = limits.get("download_bytes", DOWNLOAD_LIMIT_BYTES)
    if len(body) > limit:
        error = plugin_errors.error_object(
            "size_limit",
            "transfer",
            message=f"The file is over the {limit}-byte limit.",
            next_step="Send less data per call.",
            retryable=False,
        )
        transfer.update(status="failed", error=error)
        cut = local_http.Cut(body[:limit], len(body))
        return 200, cut, {"status": "failed", "error": error}
    digest = hashlib.sha256(body).hexdigest()
    transfer.update(status="done", bytes=len(body), sha256=digest)
    return 200, body, {"status": "done", "bytes": len(body)}


def put_transfer(ctx: Context, request: BaseHTTPRequestHandler) -> Answer:
    parts = request.path.split("/")[2:]
    status, body = _upload(ctx, request, parts)
    ctx.log_pseudo(PSEUDO, {"kind": parts[0] if parts else ""}, body)
    return status, body


def get_transfer(ctx: Context, request: BaseHTTPRequestHandler) -> Tuple[int, Any]:
    parts = request.path.split("/")[2:]
    status, body, logged = _download(ctx, parts)
    ctx.log_pseudo(PSEUDO, {"kind": parts[0] if parts else ""}, logged)
    return status, body


def head_transfer(ctx: Context, request: BaseHTTPRequestHandler) -> Answer:
    return 405, {}


def install(registry: Registry) -> None:
    """Register the `transfer` pseudo-tool and the routes under `/transfers/`."""
    registry.register_pseudo(PSEUDO)
    registry.register_routes(
        "transfers", {"PUT": put_transfer, "GET": get_transfer, "HEAD": head_transfer}
    )
