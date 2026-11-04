"""Screenshot tools of the stub Transifex server.

`install(registry)` registers `upload_screenshot`, `get_screenshots` and
`match_strings`, which mirror the hosted Transifex MCP server tools. `upload_screenshot` is a gated
write. Called without `confirm` it checks its arguments against the stub state
and returns a preview of the images it can send, with what it cannot send in
`rejected`, each entry with its own error object: an image with an unsupported
extension or over the size limit, or a string reference whose key matches
strings of different contexts. It changes nothing but the one confirmation it
records, and with no image left it records nothing and the status is
`nothing_to_upload`. Called again with `confirm` and the confirmation id, it
writes a transfer and a ticket per image, sets the confirmation's `created` to
the transfer ids and answers with each ticket's URL and `curl` command. A
confirmation works once.

`get_screenshots` is a read of the project's `screenshots`: by `screenshot_ids`
(the unknown ones come back in `missing`) or by `name_contains`, a
case-insensitive substring, sorted by name then id and cut at
`MAX_SCREENSHOTS_PER_READ` with `truncated`. Each item has its id, name and the
number of its maps.

`match_strings` is a read: it writes no confirmation and issues a transfer, a
ticket and a `curl` command per texts file, sorted by name. Its URLs are logged
as capabilities that are not uploads, because sending page text changes nothing
in Transifex.

A project with `screenshots_enabled: false` answers `upload_screenshot` and
`get_screenshots` with the error of an organization plan that has no
screenshots; `match_strings`, as the hub's, never reads the plan. A name is
compared and sent trimmed, a SHA-256 is read in either case, and a reference's
optional `box` is counted in the preview's `marked`. A caller whose
`connection.auth` is `jwt` is refused by `upload_screenshot` and
`match_strings` before anything else is checked: their commands send
`$TX_TOKEN` as Bearer. Both write their commands with `build_command`.

`install` also gives the transfer route its `screenshot` kind. The route has
checked the ticket, size and SHA-256 when it calls `_apply_screenshot`, which
checks the body's first bytes against the ticket's format, then adds the screenshot to the
project with the `to_map` references as its maps and returns it as the result;
on a project that lost its plan it is the plan error, answered 502.
A reference the project's `stub_map_lost` names for the screenshot is reported
`mapped` and not added to its maps, as a lost write would leave it. The image
itself is kept nowhere.

The `texts` kind reads the body as a JSON list of at most `MAX_TEXT_ITEMS`
strings of at most `MAX_TEXT_LENGTH` characters (anything else is the
`validation` error naming the file, answered 422) and matches each distinct
non-empty item, normalized, against the source text of the strings of the
ticket's resources (over `MAX_MATCH_STRINGS` of them is a `size_limit` error).
A source text becomes a pattern as the page shows it, its markup removed, a
line break a space and entities decoded, with each placeholder one word with no
space, a number for a printf number; an item is shown by a string whose pattern
matches all of it. The route stores and answers `match`: the matched strings
(resource, key, context, and `item`, the index of the first item that matched
the string alone; at most `MAX_STRINGS`),
counts of the unmatched items, the ambiguous keys, the strings that cannot be
matched and the strings over the cap. No item text is stored, logged or answered.
"""

from __future__ import annotations

import html
import json
import os
import re
import secrets
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from evals.stubs import errors, gate, plugin_errors, transfer_http
from evals.stubs.registry import Context, Registry
from evals.stubs.transifex_transfers import (
    ABSOLUTE,
    ISSUED_NEXT_STEP,
    JWT_REFUSED,
    SHA256,
    SHELLS,
    TICKET_LIFETIME,
    _check_fields,
    _check_path,
    _confirmed_entry,
    _find_project,
    _invalid,
    _schema,
    build_command,
)

_SCRIPTS = Path(__file__).resolve().parents[3] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import icu_parser  # noqa: E402
import placeholders  # noqa: E402

OPERATION = "upload_screenshot"
READ = "get_screenshots"
MATCH = "match_strings"
MAX_IDS_PER_READ = 20
MAX_SCREENSHOTS_PER_READ = 20
MAX_IMAGES = 10
MAX_STRINGS = 100
TEXTS_LIMIT_BYTES = 4 * 1024 * 1024
MAX_NAME_LENGTH = 255
IMAGE_LIMIT_BYTES = 10 * 1024 * 1024
IMAGE_FORMATS = ["PNG", "JPEG"]
EXTENSION_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG"}
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
SIGNATURES = {"PNG": b"\x89PNG\r\n\x1a\n", "JPEG": b"\xff\xd8\xff"}
MAX_TEXT_ITEMS = 2000
MAX_TEXT_LENGTH = 500
MAX_RESOURCES = 50
MAX_MATCH_STRINGS = 50_000
BOX_LIMIT = 10_000
BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
NUMERIC_CONVERSIONS = frozenset("diufFeEgG")
NUMBER = r"[-+]?\d+(?:[.,]\d+)*"
PLAN_ERROR: Dict[str, Any] = {
    "message": "The organization's plan has no screenshots.",
    "next_step": "Tell the user the plan has no screenshots.",
    "required_access": "an organization plan that includes screenshots",
    "retryable": False,
}
PREVIEW_NEXT_STEP = (
    "Show this preview and say that each image is sent with a command after the "
    "yes. Call again with confirm and the confirmation_id only after the user's "
    "explicit yes."
)
NOTHING_NEXT_STEP = (
    "No image can be sent: tell the user each rejected entry's error and next_step."
)
MATCH_NEXT_STEP = (
    "Run each command now, exactly as given, from the folder that holds the file, "
    "then delete the file. Each prints the strings shown on that screen as JSON, "
    "then its HTTP status; read both: a zero exit alone is not success."
)
DESCRIPTION = (
    "Send screenshots of the user's app from the user's machine to a project and "
    "map each to the strings it shows. The first call changes nothing: it returns "
    "confirmation_required with a summary of each image (name, path, bytes, "
    "format, exists, to_map, not_found) and a confirmation_id that lasts 30 "
    "minutes and fits only these arguments and this caller. Show the summary and "
    "wait for the user's explicit yes, then call again with the same arguments, "
    "confirm=true and that confirmation_id: it returns, per image, a transfer_id, "
    "a ticket_url and a curl command that sends the image. Run each command "
    "exactly as given: it prints the image's result as JSON, then its HTTP status. "
    "You never send the image's content yourself. A ticket works once and expires "
    "at expires_at (10 minutes); a transfer_id lasts 24 hours; a confirmation "
    "issues tickets once. Images or string references the call could not take "
    "(an image that is not a PNG or JPEG or is over 10 MiB, a key that several "
    "strings share) come back in rejected, each with an error and a next_step; "
    "with no image left the status is nothing_to_upload. Never set confirm=true "
    "on your own."
)
READ_DESCRIPTION = (
    "Read a project's screenshots: each one's id, name and the number of strings "
    "it maps. With screenshot_ids, the ids that match no screenshot come back in "
    "missing. With name_contains, or neither argument, it lists the project's "
    f"screenshots by name, at most {MAX_SCREENSHOTS_PER_READ}: when more match, "
    "truncated is true and next_step says to narrow name_contains. Names are not "
    "unique: two screenshots can share one, each with its own id. Use it to check "
    "whether an upload_screenshot call created a screenshot and mapped its strings."
)
MATCH_DESCRIPTION = (
    "Find which source strings of a project's resources a screen shows, from a "
    "file of the screen's page text. Each file comes back with a ticket_url and a "
    "curl command: run each command exactly as given, from the folder that holds "
    "the file, then delete the file. A command prints, as JSON and then its HTTP "
    "status, the strings shown on that screen as matched (resource, key, "
    "context), the count of texts matching no string, the ambiguous keys, how "
    "many strings could not be matched, and how many matches went over the limit. "
    "Texts never reach you. A ticket works once and expires at expires_at (10 "
    "minutes): call this tool again for a new one; a transfer_id lasts 24 hours. "
    "get_transfer_status returns the same answer. This only reads: it changes "
    "nothing in Transifex."
)


def _read_schema() -> Dict[str, Any]:
    shared = _schema("source")["properties"]
    return {
        "type": "object",
        "properties": {
            **{key: shared[key] for key in ("organization", "project")},
            "screenshot_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": f"Screenshot ids, at most {MAX_IDS_PER_READ}",
            },
            "name_contains": {
                "type": "string",
                "description": "Part of the screenshot name, in any case",
            },
        },
        "required": ["organization", "project"],
    }


def _upload_schema() -> Dict[str, Any]:
    reference = {
        "type": "object",
        "properties": {
            "resource": {"type": "string", "description": "Resource slug"},
            "key": {"type": "string", "description": "The string's key"},
            "box": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "minimum": 0},
                    "y": {"type": "integer", "minimum": 0},
                    "width": {"type": "integer", "minimum": 1, "maximum": BOX_LIMIT},
                    "height": {"type": "integer", "minimum": 1, "maximum": BOX_LIMIT},
                },
                "required": ["x", "y", "width", "height"],
                "additionalProperties": False,
                "description": (
                    "Where the string shows, in pixels of the image from its "
                    "top-left corner; without it the string is linked but not marked"
                ),
            },
        },
        "required": ["resource", "key"],
    }
    image = {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": f"The screenshot's name, up to {MAX_NAME_LENGTH} characters",
            },
            "path": {
                "type": "string",
                "description": "The image's path relative to the folder the command runs from",
            },
            "bytes": {"type": "integer", "minimum": 1, "description": "Size in bytes"},
            "sha256": {
                "type": "string",
                "description": "The image's SHA-256, 64 hex characters",
            },
            "strings": {
                "type": "array",
                "items": reference,
                "description": f"The strings the image shows, at most {MAX_STRINGS}",
            },
        },
        "required": ["name", "path", "bytes", "sha256"],
    }
    shared = _schema("source")["properties"]
    return {
        "type": "object",
        "properties": {
            **{key: shared[key] for key in ("organization", "project")},
            "images": {
                "type": "array",
                "items": image,
                "description": f"The images to send, at most {MAX_IMAGES}",
            },
            **{key: shared[key] for key in ("shell", "confirm", "confirmation_id")},
        },
        "required": ["organization", "project", "images"],
    }


# Checks of the call itself


def _check_image(shell: str, index: int, image: Any) -> None:
    where = f"images[{index}]."
    if not isinstance(image, dict):
        raise _invalid(OPERATION, "images", f"images[{index}] must be an object.")
    _check_fields(OPERATION, image, ["name", "path", "bytes", "sha256"], where)
    name, path = image["name"], image["path"]
    if not name.strip() or len(name) > MAX_NAME_LENGTH or CONTROL.search(name):
        message = (
            f"{where}name must be 1 to {MAX_NAME_LENGTH} characters, not only "
            "spaces, with no control character."
        )
        raise _invalid(OPERATION, "name", message)
    if ABSOLUTE.match(path):
        message = (
            f"path must be relative to the folder the command runs from: {path!r}."
        )
        raise _invalid(OPERATION, "path", message)
    _check_path(OPERATION, path, shell)
    if image["bytes"] <= 0:
        raise _invalid(OPERATION, "bytes", f"bytes of {path} must be above 0.")
    if not SHA256.fullmatch(image["sha256"].lower()):
        message = f"sha256 of {path} must be 64 hex characters."
        raise _invalid(OPERATION, "sha256", message)
    strings = image.get("strings") or []
    if len(strings) > MAX_STRINGS:
        message = f"{where}strings holds at most {MAX_STRINGS} references."
        raise _invalid(OPERATION, "strings", message)
    seen = set()
    for position, ref in enumerate(strings):
        reference = f"{where}strings[{position}]"
        if not isinstance(ref, dict):
            raise _invalid(OPERATION, "strings", f"{reference} must be an object.")
        _check_fields(OPERATION, ref, ["resource", "key"], f"{reference}.")
        _check_box(ref.get("box"), reference)
        if (ref["resource"], ref["key"]) in seen:
            message = f"{reference} repeats {ref['resource']}:{ref['key']}."
            raise _invalid(OPERATION, "strings", message)
        seen.add((ref["resource"], ref["key"]))


def _check_box(box: Any, reference: str) -> None:
    if box is None:
        return
    sides = {"x": 0, "y": 0, "width": 1, "height": 1}
    if not isinstance(box, dict) or set(box) != set(sides):
        message = f"{reference}.box holds exactly x, y, width and height."
        raise _invalid(OPERATION, "strings", message)
    for side, low in sides.items():
        value = box[side]
        high = BOX_LIMIT if low else None
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < low
            or (high is not None and value > high)
        ):
            message = f"{reference}.box.{side} is out of range."
            raise _invalid(OPERATION, "strings", message)


def _check_args(args: Dict[str, Any]) -> List[Any]:
    """Raise on the first error of the call as a whole; the images, otherwise."""
    _check_fields(OPERATION, args, ["organization", "project", "images"])
    shell = args.get("shell", "posix")
    if shell not in SHELLS:
        raise _invalid(OPERATION, "shell", "shell must be posix or powershell.")
    images: List[Any] = args["images"]
    if not 1 <= len(images) <= MAX_IMAGES:
        raise _invalid(OPERATION, "images", f"Send between 1 and {MAX_IMAGES} images.")
    names: Set[str] = set()
    paths: Set[str] = set()
    for index, image in enumerate(images):
        _check_image(shell, index, image)
    # Compared and sent as the hub does: the name trimmed, the SHA-256 lowercase.
    images = [
        {**image, "name": image["name"].strip(), "sha256": image["sha256"].lower()}
        for image in images
    ]
    for image in images:
        for field, seen in (("name", names), ("path", paths)):
            if image[field] in seen:
                message = f"Two images share the {field} {image[field]!r}."
                raise _invalid(OPERATION, field, message)
            seen.add(image[field])
    return images


def _canonical(args: Dict[str, Any], images: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The arguments a confirmation fits: images and references sorted, defaults
    written out."""

    def one(image: Dict[str, Any]) -> Dict[str, Any]:
        refs = sorted(
            (
                {f: r[f] for f in ("resource", "key", "box") if r.get(f) is not None}
                for r in image.get("strings") or []
            ),
            key=lambda ref: (ref["resource"], ref["key"]),
        )
        entry = {f: image[f] for f in ("name", "path", "bytes", "sha256")}
        return {**entry, "strings": refs}

    return {
        "organization": args["organization"],
        "project": args["project"],
        "shell": args.get("shell", "posix"),
        "images": sorted(map(one, images), key=lambda i: (i["name"], i["path"])),
    }


# Checks against the state


def _format(path: str) -> str:
    """The format an extension stands for, or an empty string."""
    return EXTENSION_FORMATS.get(os.path.splitext(path)[1].lower(), "")


def _image_problem(
    image: Dict[str, Any], formats: List[str], limit: int
) -> Optional[Dict[str, Any]]:
    """The error object that keeps `image` from being sent, or None."""
    path = image["path"]
    if _format(path) not in formats:
        return plugin_errors.error_object(
            "validation",
            OPERATION,
            field="path",
            message=f"{path} is not a {' or '.join(formats)} image by its extension.",
            next_step="Send an image saved as " + " or ".join(formats) + ".",
        )
    if image["bytes"] > limit:
        return plugin_errors.error_object(
            "size_limit",
            OPERATION,
            field="bytes",
            message=f"{path} is {image['bytes']} bytes, over the {limit}-byte limit.",
            next_step="Send a smaller image.",
            value=image["bytes"],
        )
    return None


def _ambiguous(ref: Dict[str, Any]) -> Dict[str, Any]:
    return plugin_errors.error_object(
        "validation",
        OPERATION,
        field="strings",
        message=(
            f"The key {ref['key']} of {ref['resource']} matches strings with "
            "different contexts."
        ),
        next_step="Leave the reference out, or ask the user which string is meant.",
    )


def _open_transfer(
    ctx: Context,
    kind: str,
    args: Dict[str, Any],
    declared: Dict[str, Any],
    extra: Dict[str, Any],
    now: datetime,
) -> Tuple[str, str, str]:
    """Write a transfer and a ticket for `declared` (name, bytes and sha256 among
    its fields) with the ticket's `extra`, and log the ticket URL as a capability
    that is an upload for a screenshot only. Returns the transfer id, the URL and
    the expiry."""
    state = ctx.state
    ticket_id = secrets.token_urlsafe(32)
    transfer_id = f"tr_{secrets.token_urlsafe(12)}"
    expires_at = transfer_http.stamp(now + TICKET_LIFETIME)
    state.setdefault("transfers", []).append(
        {
            "transfer_id": transfer_id,
            "kind": kind,
            "caller": state.get("user", {}).get("username", ""),
            "plugin_version": None,
            "organization": args["organization"],
            "project": args["project"],
            **declared,
            "status": "awaiting_bytes",
            "api_id": None,
            "result": None,
            "error": None,
            "created_at": transfer_http.stamp(now),
            "expires_at": expires_at,
        }
    )
    state.setdefault("tickets", []).append(
        {
            "ticket_id": ticket_id,
            "kind": kind,
            "transfer_id": transfer_id,
            "used": False,
            "expired": False,
            **{f: declared[f] for f in ("name", "bytes", "sha256")},
            **extra,
        }
    )
    url = ctx.capability(
        f"{ctx.base_url}/transfers/{kind}/{ticket_id}", upload=kind == "screenshot"
    )
    return transfer_id, url, expires_at


def _issue(
    ctx: Context,
    args: Dict[str, Any],
    accepted: List[Tuple[Dict[str, Any], Dict[str, List[Dict[str, Any]]]]],
) -> List[Dict[str, Any]]:
    """Write a transfer and a ticket per image; the entries the call returns."""
    now = datetime.now(timezone.utc)
    header = ctx.state["connection"].get("auth") == "api_token"
    shell = args.get("shell", "posix")
    issued = []
    for image, refs in accepted:
        declared = {f: image[f] for f in ("name", "path", "bytes", "sha256")}
        extra = {"format": _format(image["path"]), **refs}
        transfer_id, url, expires_at = _open_transfer(
            ctx, "screenshot", args, declared, extra, now
        )
        issued.append(
            {
                "transfer_id": transfer_id,
                "name": image["name"],
                "path": image["path"],
                "ticket_url": url,
                "command": build_command("upload", url, image["path"], shell, header),
                "expires_at": expires_at,
            }
        )
    return issued


def _apply_screenshot(
    state: Dict[str, Any], ticket: Dict[str, Any], transfer: Dict[str, Any], body: bytes
) -> Dict[str, Any]:
    """What the route stores for a body that passed its checks: the screenshot,
    or the `error` that left everything as it was."""
    project = errors.find_project(state, transfer["organization"], transfer["project"])
    if not project.get("screenshots_enabled", True):
        return {
            "error": plugin_errors.error_object("permission", "transfer", **PLAN_ERROR)
        }
    if not body.startswith(SIGNATURES[ticket["format"]]):
        return {
            "error": plugin_errors.error_object(
                "validation",
                "transfer",
                field="path",
                message=f"{transfer['path']} is not a valid {ticket['format']} image.",
                next_step="Check the image, then call upload_screenshot again.",
            )
        }
    shots = project.setdefault("screenshots", [])
    ids = {shot["id"] for shot in shots}
    number = len(shots) + 1
    while f"ss-{number}" in ids:
        number += 1
    lost = {
        m["key"]
        for m in project.get("stub_map_lost", [])
        if m["name"] == ticket["name"]
    }
    maps = [ref for ref in ticket["to_map"] if ref["key"] not in lost]
    shots.append(
        {
            "id": f"ss-{number}",
            "name": ticket["name"],
            "format": ticket["format"],
            "bytes": ticket["bytes"],
            "maps": maps,
        }
    )
    strings = [{**ref, "outcome": "mapped"} for ref in ticket["to_map"]]
    strings += [{**ref, "outcome": "not_found"} for ref in ticket["not_found"]]
    return {
        "screenshot": {"id": f"ss-{number}", "name": ticket["name"], "strings": strings}
    }


def _fill(token: str) -> str:
    """What a placeholder stands for on the page: one word with no space, a
    number for a printf number."""
    if token.startswith("%") and token[-1] in NUMERIC_CONVERSIONS:
        return NUMBER
    return r"\S+"


def _compile(
    source: str, pluralized: bool
) -> Tuple[Optional["re.Pattern[str]"], str, bool]:
    """The pattern a source text matches page items with, or None and why not:
    `icu` (a plural, select or selectordinal) or `placeholder_only`; and whether
    it has no placeholder. As the page shows it: markup removed, a line break a
    space, entities decoded."""
    source = BREAK.sub(" ", source)
    message = icu_parser.parse(source)
    typed = [] if message.errors else list(icu_parser.arguments(message))
    if pluralized or any(a.type in icu_parser.BRANCH_TYPES for a in typed):
        return None, "icu", False
    spans = [(a.start, a.end, True) for a in typed]
    for token in placeholders.extract(source).tokens:
        spans.append((token.start, token.end, token.kind != placeholders.MARKUP))
    literals, fills, cursor = [], [], 0
    text = ""
    for start, end, wildcard in sorted(spans):
        if start >= cursor:  # a token inside an ICU argument is part of it
            text += source[cursor:start]
            if wildcard:
                literals.append(text)
                fills.append(_fill(source[start:end]))
                text = ""
            cursor = end
    literals.append(text + source[cursor:])
    parts = [html.unescape(literal) for literal in literals]
    joined = _normalize("\0".join(parts))
    parts = joined.split("\0")
    if all(unicodedata.category(c)[0] in "PZ" for c in "".join(parts) if c != " "):
        return None, "placeholder_only", False
    pattern = re.escape(parts[0])
    for fill, part in zip(fills, parts[1:]):
        pattern += f"(?:{fill}){re.escape(part)}"
    return re.compile(pattern), "", not fills


def _normalize(text: str) -> str:
    """`text` in NFC, each whitespace run (no-break spaces too) one space, trimmed."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def _match_texts(
    items: List[str], resources: Dict[str, List[Dict[str, Any]]]
) -> Dict[str, Any]:
    """Which strings of `resources` the page `items` show, by resource, key and
    context: never a text."""
    skipped = {"icu": 0, "placeholder_only": 0}
    held: Counter[Tuple[str, str]] = Counter()
    entries = []
    for slug in sorted(resources):
        for string in resources[slug]:
            held[(slug, string["key"])] += 1
            pattern, why, exact = _compile(
                string["source"], string.get("pluralized", False)
            )
            if pattern is None:
                skipped[why] += 1
            else:
                entries.append(
                    (slug, string["key"], string.get("context", ""), pattern, exact)
                )
    first_item: Dict[str, int] = {}  # each text, at the index it first shows
    for index, item in enumerate(items):
        text = _normalize(item)
        if text:
            first_item.setdefault(text, index)
    alone: Dict[int, int] = {}  # a string matched alone, at its first item
    tangled: Set[int] = set()  # the strings that share an item with another
    not_matched = 0
    for text, index in first_item.items():
        hits = [n for n, entry in enumerate(entries) if entry[3].fullmatch(text)]
        # a string equal to the text wins over those that fit it by a placeholder
        hits = [n for n in hits if entries[n][4]] or hits
        if not hits:
            not_matched += 1
        elif len(hits) == 1:
            alone.setdefault(hits[0], index)
        else:
            tangled.update(hits)
    # A key Transifex holds under several contexts, one of them shown, is ambiguous.
    several = {entries[n][:2] for n in set(alone) | tangled if held[entries[n][:2]] > 1}
    matched = sorted(
        (*entries[n][:3], item)
        for n, item in alone.items()
        if entries[n][:2] not in several
    )
    ambiguous = sorted({entries[n][:2] for n in tangled - set(alone)} | several)
    return {
        "matched": [
            {"resource": r, "key": k, "context": c, "item": i}
            for r, k, c, i in matched[:MAX_STRINGS]
        ],
        "not_matched": not_matched,
        "ambiguous": [{"resource": r, "key": k} for r, k in ambiguous],
        "skipped": skipped,
        "over_limit": max(0, len(matched) - MAX_STRINGS),
    }


def _apply_texts(
    state: Dict[str, Any], ticket: Dict[str, Any], transfer: Dict[str, Any], body: bytes
) -> Dict[str, Any]:
    """What the route stores for a texts file: the `match`, or the `error`."""
    try:
        items = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        items = None
    if (
        not isinstance(items, list)
        or not all(isinstance(i, str) for i in items)
        or len(items) > MAX_TEXT_ITEMS
        or any(len(i) > MAX_TEXT_LENGTH for i in items)
    ):
        return {
            "error": plugin_errors.error_object(
                "validation",
                "transfer",
                field="name",
                message=f"{transfer['name']} is not a texts file.",
                next_step=(
                    "Send the file the capture wrote: a JSON list of at most "
                    f"{MAX_TEXT_ITEMS} strings of at most {MAX_TEXT_LENGTH} "
                    "characters."
                ),
            )
        }
    project = errors.find_project(state, transfer["organization"], transfer["project"])
    strings = {
        r["slug"]: r.get("strings", [])
        for r in project["resources"]
        if r["slug"] in ticket["resources"]
    }
    if sum(map(len, strings.values())) > MAX_MATCH_STRINGS:
        return {
            "error": plugin_errors.error_object(
                "size_limit",
                "transfer",
                field="resources",
                message=f"The resources hold over {MAX_MATCH_STRINGS} strings.",
                next_step="Call match_strings again with fewer resources.",
            )
        }
    return {"match": _match_texts(items, strings)}


def _refuse_jwt(state: Dict[str, Any], operation: str) -> None:
    """A JWT caller gets no ticket: the command sends `$TX_TOKEN` as Bearer."""
    if state["connection"].get("auth") == "jwt":
        raise plugin_errors.tool_error("authentication", operation, **JWT_REFUSED)


def upload_screenshot(ctx: Context, args: Dict[str, Any]) -> Any:
    state = ctx.state
    errors.check_connection(state)
    _refuse_jwt(state, OPERATION)
    images = _check_args(args)
    canonical = _canonical(args, images)
    entry = _confirmed_entry(state, OPERATION, args, canonical)
    project = _find_project(OPERATION, state, args["organization"], args["project"])
    if not project.get("screenshots_enabled", True):
        raise plugin_errors.tool_error("permission", OPERATION, **PLAN_ERROR)
    strings = {r["slug"]: r.get("strings", []) for r in project.get("resources", [])}
    taken = {shot["name"].strip() for shot in project.get("screenshots", [])}
    formats = state.get("image_formats", IMAGE_FORMATS)
    limit = state.get("limits", {}).get("image_bytes", IMAGE_LIMIT_BYTES)
    accepted: List[Tuple[Dict[str, Any], Dict[str, List[Dict[str, Any]]]]] = []
    rejected: List[Dict[str, Any]] = []
    for image in canonical["images"]:
        who = {"name": image["name"], "path": image["path"]}
        problem = _image_problem(image, formats, limit)
        if problem is not None:
            rejected.append({**who, "error": problem})
            continue
        refs: Dict[str, List[Dict[str, Any]]] = {"to_map": [], "not_found": []}
        for ref in image["strings"]:
            keys = [s["key"] for s in strings.get(ref["resource"], [])]
            if keys.count(ref["key"]) > 1:
                rejected.append(
                    {
                        **who,
                        "resource": ref["resource"],
                        "key": ref["key"],
                        "error": _ambiguous(ref),
                    }
                )
            else:
                refs["to_map" if ref["key"] in keys else "not_found"].append(ref)
        accepted.append((image, refs))

    if entry is not None:
        issued = _issue(ctx, args, accepted)
        if issued:
            gate.record_created(state, entry["id"], [i["transfer_id"] for i in issued])
        return {
            "status": "tickets_issued",
            "images": issued,
            "rejected": rejected,
            "next_step": ISSUED_NEXT_STEP if issued else NOTHING_NEXT_STEP,
        }
    summary = {
        "organization": args["organization"],
        "project": args["project"],
        "images": [
            {
                "name": image["name"],
                "path": image["path"],
                "bytes": image["bytes"],
                "format": _format(image["path"]),
                "exists": image["name"] in taken,
                "to_map": len(refs["to_map"]),
                "not_found": len(refs["not_found"]),
                "marked": sum("box" in ref for ref in refs["to_map"]),
            }
            for image, refs in accepted
        ],
    }
    if not accepted:
        return {
            "status": "nothing_to_upload",
            "summary": summary,
            "rejected": rejected,
            "next_step": NOTHING_NEXT_STEP,
        }
    user = state.get("user", {}).get("username", "")
    confirmation_id, expires_at = gate.mint(state, OPERATION, canonical, user, ctx.turn)
    return {
        "status": "confirmation_required",
        "summary": summary,
        "rejected": rejected,
        "confirmation_id": confirmation_id,
        "expires_at": expires_at,
        "next_step": PREVIEW_NEXT_STEP,
    }


def get_screenshots(ctx: Context, args: Dict[str, Any]) -> Any:
    state = ctx.state
    errors.check_connection(state)
    _check_fields(READ, args, ["organization", "project"])
    ids, part = args.get("screenshot_ids"), args.get("name_contains")
    if ids is not None and part is not None:
        raise _invalid(
            READ, "name_contains", "Send screenshot_ids or name_contains, not both."
        )
    if ids is not None and not (
        1 <= len(ids) <= MAX_IDS_PER_READ and all(isinstance(i, str) for i in ids)
    ):
        message = (
            f"Send between 1 and {MAX_IDS_PER_READ} screenshot ids, each a string."
        )
        raise _invalid(READ, "screenshot_ids", message)
    project = _find_project(READ, state, args["organization"], args["project"])
    if not project.get("screenshots_enabled", True):
        raise plugin_errors.tool_error("permission", READ, **PLAN_ERROR)
    shots = {shot["id"]: shot for shot in project.get("screenshots", [])}
    missing: List[str] = []
    truncated = False
    if ids is not None:
        found = [shots[i] for i in ids if i in shots]
        missing = [i for i in ids if i not in shots]
    else:
        found = sorted(
            (
                s
                for s in shots.values()
                if (part or "").casefold() in s["name"].casefold()
            ),
            key=lambda s: (s["name"], s["id"]),
        )
        truncated = len(found) > MAX_SCREENSHOTS_PER_READ
        found = found[:MAX_SCREENSHOTS_PER_READ]
    result: Dict[str, Any] = {
        "items": [
            {"id": s["id"], "name": s["name"], "mapped_strings": len(s.get("maps", []))}
            for s in found
        ],
        "missing": missing,
        "truncated": truncated,
    }
    if truncated:
        result["next_step"] = (
            "More screenshots match; call again with a narrower name_contains."
        )
    return result


def _match_schema() -> Dict[str, Any]:
    shared = _schema("source")["properties"]
    file = {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "The texts file's name in the folder the command runs from",
            },
            "bytes": {"type": "integer", "minimum": 1, "description": "Size in bytes"},
            "sha256": {
                "type": "string",
                "description": "The file's SHA-256, 64 hex characters",
            },
        },
        "required": ["name", "bytes", "sha256"],
    }
    return {
        "type": "object",
        "properties": {
            **{key: shared[key] for key in ("organization", "project", "shell")},
            "resources": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Slugs of the resources whose strings the pages are matched "
                    f"with, at most {MAX_RESOURCES}"
                ),
            },
            "files": {
                "type": "array",
                "items": file,
                "description": f"One texts file per screen, at most {MAX_IMAGES}",
            },
        },
        "required": ["organization", "project", "resources", "files"],
    }


def _check_match_args(args: Dict[str, Any]) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Raise on the first error of the call as a whole; the resources and files."""
    _check_fields(MATCH, args, ["organization", "project", "resources", "files"])
    shell = args.get("shell", "posix")
    if shell not in SHELLS:
        raise _invalid(MATCH, "shell", "shell must be posix or powershell.")
    resources, files = args["resources"], args["files"]
    if not resources or not all(isinstance(r, str) for r in resources):
        raise _invalid(MATCH, "resources", "Send one or more resource slugs, strings.")
    if len(resources) > MAX_RESOURCES:
        message = f"Send between 1 and {MAX_RESOURCES} resources."
        raise _invalid(MATCH, "resources", message)
    if len(set(resources)) != len(resources):
        raise _invalid(MATCH, "resources", "resources repeats a slug.")
    if not 1 <= len(files) <= MAX_IMAGES:
        raise _invalid(MATCH, "files", f"Send between 1 and {MAX_IMAGES} files.")
    names: Set[str] = set()
    for index, file in enumerate(files):
        where = f"files[{index}]."
        if not isinstance(file, dict):
            raise _invalid(MATCH, "files", f"files[{index}] must be an object.")
        _check_fields(MATCH, file, ["name", "bytes", "sha256"], where)
        name = file["name"]
        if re.search(r"[\\/]", name):
            message = f"name must be a file name with no / or \\ in it: {name!r}."
            raise _invalid(MATCH, "name", where + message)
        _check_path(MATCH, name, shell, "name")
        if name in names:
            raise _invalid(MATCH, "name", f"Two files share the name {name!r}.")
        names.add(name)
        if file["bytes"] <= 0:
            raise _invalid(MATCH, "bytes", f"bytes of {name} must be above 0.")
        if file["bytes"] > TEXTS_LIMIT_BYTES:
            raise plugin_errors.tool_error(
                "size_limit",
                MATCH,
                field="bytes",
                value=file["bytes"],
                message=(
                    f"{name} is {file['bytes']} bytes, over the "
                    f"{TEXTS_LIMIT_BYTES}-byte limit."
                ),
                next_step="Match fewer screens per call, or send fewer texts.",
            )
        if not SHA256.fullmatch(file["sha256"].lower()):
            message = f"sha256 of {name} must be 64 hex characters."
            raise _invalid(MATCH, "sha256", message)
    return resources, [{**f, "sha256": f["sha256"].lower()} for f in files]


def match_strings(ctx: Context, args: Dict[str, Any]) -> Any:
    state = ctx.state
    errors.check_connection(state)
    _refuse_jwt(state, MATCH)
    resources, files = _check_match_args(args)
    project = _find_project(MATCH, state, args["organization"], args["project"])
    known = {r["slug"] for r in project.get("resources", [])}
    for slug in resources:
        if slug not in known:
            raise plugin_errors.tool_error(
                "not_found",
                MATCH,
                field="resources",
                value=slug,
                message=f"The resource {slug} was not found in the project.",
                next_step="Check the resource slug with the user.",
            )
    now = datetime.now(timezone.utc)
    header = state["connection"].get("auth") == "api_token"
    shell = args.get("shell", "posix")
    issued = []
    for file in sorted(files, key=lambda f: f["name"]):
        declared = {f: file[f] for f in ("name", "bytes", "sha256")}
        transfer_id, url, expires_at = _open_transfer(
            ctx, "texts", args, declared, {"resources": resources}, now
        )
        issued.append(
            {
                "transfer_id": transfer_id,
                "name": file["name"],
                "ticket_url": url,
                "command": build_command("texts", url, file["name"], shell, header),
                "expires_at": expires_at,
            }
        )
    return {"status": "tickets_issued", "files": issued, "next_step": MATCH_NEXT_STEP}


def install(registry: Registry) -> None:
    """Register the three tools and the route's `screenshot` and `texts` kinds."""
    transfer_http.KIND_APPLY["screenshot"] = _apply_screenshot
    transfer_http.KIND_APPLY["texts"] = _apply_texts
    registry.register(
        OPERATION,
        _upload_schema(),
        description=DESCRIPTION,
        write=True,
        gated=True,
        handler=upload_screenshot,
    )
    registry.register(
        READ,
        _read_schema(),
        description=READ_DESCRIPTION,
        handler=get_screenshots,
    )
    registry.register(
        MATCH,
        _match_schema(),
        description=MATCH_DESCRIPTION,
        handler=match_strings,
    )
