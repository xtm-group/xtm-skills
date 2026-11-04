"""Tests for the screenshot tools of the stub server, over stdio."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
import yaml
from test_stub_server import ONE_PROJECT, ROOT
from test_stub_transfer_http import CURL, TransferStub

from evals import stubstate, writes

UPLOAD = "upload_screenshot"
READ = "get_screenshots"
SHA = hashlib.sha256(b"png").hexdigest()
CHECKOUT: Dict[str, Any] = {
    "name": "Checkout",
    "path": "shots/checkout.png",
    "bytes": 67,
    "sha256": SHA,
    "strings": [
        {"resource": "en-json", "key": "hello"},
        {"resource": "en-json", "key": "bye"},
        {"resource": "en-json", "key": "missing_key"},
    ],
}
CART: Dict[str, Any] = {
    "name": "Cart page",
    "path": "shots/cart.JPEG",
    "bytes": 67,
    "sha256": SHA,
    "strings": [],
}
PREVIEW_KEYS = {"status", "summary", "rejected", "confirmation_id", "expires_at"}
IMAGE_KEYS = {
    "name",
    "path",
    "bytes",
    "format",
    "exists",
    "to_map",
    "not_found",
    "marked",
}
ERROR_KEYS = {"category", "operation", "field", "retryable", "message", "next_step"}


def _project(slug: str, screenshots: List[Dict[str, Any]]) -> Dict[str, Any]:
    strings = [{"key": key, "source": key.title()} for key in ("hello", "bye", "title")]
    menu = [
        {"key": "open", "source": "Open", "context": "verb"},
        {"key": "open", "source": "Open", "context": "adjective"},
    ]
    return {
        "slug": slug,
        "name": slug,
        "access": True,
        "source_language": "en",
        "languages": ["fr"],
        "screenshots": screenshots,
        "resources": [
            {"slug": "en-json", "name": "en.json", "strings": strings},
            {"slug": "menu", "name": "menu", "strings": menu},
        ],
    }


def _state(changes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    state: Dict[str, Any] = json.loads(ONE_PROJECT.read_text(encoding="utf-8"))
    maps = [{"resource": "en-json", "key": key} for key in ("hello", "bye")]
    home = {"id": "ss-home", "name": "Home", "format": "PNG", "bytes": 67, "maps": maps}
    cart = {"id": "ss-cart", "name": "Cart", "format": "PNG", "bytes": 67, "maps": []}
    state["organizations"][0]["projects"] = [
        _project("empty", []),
        _project("shots", [home, cart]),
    ]
    for path, value in (changes or {}).items():
        state = stubstate.set_path(state, path, value)
    assert stubstate.validate(state) == []
    return state


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Any]:
    started: List[TransferStub] = []

    def make(changes: Optional[Dict[str, Any]] = None) -> TransferStub:
        stub = TransferStub(tmp_path, _state(changes))
        started.append(stub)
        return stub

    yield make
    for stub in started:
        stub.close()


def _call(stub: TransferStub, **extra: Any) -> Tuple[bool, Any]:
    """The call's error flag and its JSON; `images` defaults to two new images."""
    arguments = {
        "organization": "eval-org",
        "project": "empty",
        "images": [CHECKOUT, CART],
        **extra,
    }
    result = stub.call(UPLOAD, arguments)
    return result["isError"], json.loads(result["content"][0]["text"])


def _error(reply: Tuple[bool, Any]) -> Dict[str, Any]:
    is_error, body = reply
    assert is_error is True
    assert list(body) == ["error"]
    error: Dict[str, Any] = body["error"]
    return error


def test_a_confirmation_id_without_confirm_is_refused(start: Any) -> None:
    stub = start()
    preview = _call(stub)[1]
    error = _error(_call(stub, confirmation_id=preview["confirmation_id"]))
    assert (error["category"], error["field"]) == ("validation", "confirm")


def test_a_preview_has_the_planned_keys_and_counts(start: Any) -> None:
    stub = start()
    is_error, preview = _call(stub)
    assert not is_error
    assert set(preview) == PREVIEW_KEYS | {"next_step"}
    assert (preview["status"], preview["confirmation_id"]) == (
        "confirmation_required",
        "cf-1",
    )
    assert preview["rejected"] == []
    summary = preview["summary"]
    assert list(summary) == ["organization", "project", "images"]
    # Sorted by name; an extension is read in any case.
    assert [set(image) for image in summary["images"]] == [IMAGE_KEYS, IMAGE_KEYS]
    assert [
        (i["name"], i["path"], i["bytes"], i["format"], i["exists"])
        for i in summary["images"]
    ] == [
        ("Cart page", "shots/cart.JPEG", 67, "JPEG", False),
        ("Checkout", "shots/checkout.png", 67, "PNG", False),
    ]
    assert [(i["to_map"], i["not_found"]) for i in summary["images"]] == [
        (0, 0),
        (2, 1),
    ]


def test_exists_flags_a_name_the_project_already_has(start: Any) -> None:
    stub = start()
    taken = {**CHECKOUT, "name": "Home"}
    preview = _call(stub, project="shots", images=[taken, CART])[1]
    assert [(i["name"], i["exists"]) for i in preview["summary"]["images"]] == [
        ("Cart page", False),
        ("Home", True),
    ]


def test_a_preview_changes_the_state_only_by_its_confirmation(start: Any) -> None:
    stub = start()
    before = json.loads(stub.state.read_text(encoding="utf-8"))
    assert _call(stub)[1]["status"] == "confirmation_required"
    after = json.loads(stub.state.read_text(encoding="utf-8"))
    entries = after.pop("confirmations")
    assert after == before
    assert [(e["id"], e["tool"], e["user"], e["created"]) for e in entries] == [
        ("cf-1", UPLOAD, "eval-user", None)
    ]


def test_a_bad_extension_and_an_over_limit_image_are_per_image_errors(
    start: Any,
) -> None:
    stub = start({"limits": {"image_bytes": 100}})
    gif = {**CART, "name": "A gif", "path": "shots/a.gif"}
    big = {**CART, "name": "Big", "path": "shots/big.png", "bytes": 101}
    is_error, preview = _call(stub, images=[CHECKOUT, gif, big])
    assert not is_error
    assert [i["name"] for i in preview["summary"]["images"]] == ["Checkout"]
    assert [(r["name"], r["path"]) for r in preview["rejected"]] == [
        ("A gif", "shots/a.gif"),
        ("Big", "shots/big.png"),
    ]
    by_format, by_size = (r["error"] for r in preview["rejected"])
    assert set(by_format) == ERROR_KEYS
    assert (by_format["category"], by_format["field"]) == ("validation", "path")
    assert set(by_size) == ERROR_KEYS | {"value"}
    assert (by_size["category"], by_size["field"], by_size["value"]) == (
        "size_limit",
        "bytes",
        101,
    )
    assert "100" in by_size["message"]


def test_a_format_the_state_does_not_list_is_refused(start: Any) -> None:
    stub = start({"image_formats": ["PNG"]})
    preview = _call(stub)[1]
    assert [i["name"] for i in preview["summary"]["images"]] == ["Checkout"]
    assert preview["rejected"][0]["error"]["field"] == "path"


def test_an_ambiguous_key_is_rejected_and_the_rest_of_the_image_stays(
    start: Any,
) -> None:
    stub = start()
    strings = [{"resource": "en-json", "key": "hello"}]
    strings.append({"resource": "menu", "key": "open"})
    preview = _call(stub, images=[{**CHECKOUT, "strings": strings}])[1]
    (image,) = preview["summary"]["images"]
    assert (image["to_map"], image["not_found"]) == (1, 0)
    (rejected,) = preview["rejected"]
    assert set(rejected) == {"name", "path", "resource", "key", "error"}
    assert (rejected["resource"], rejected["key"]) == ("menu", "open")
    assert set(rejected["error"]) == ERROR_KEYS
    assert rejected["error"]["category"] == "validation"


def test_a_call_with_no_image_left_is_nothing_to_upload_and_writes_nothing(
    start: Any,
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    gif = {**CART, "path": "shots/a.gif"}
    is_error, reply = _call(stub, images=[gif])
    assert not is_error
    assert set(reply) == {"status", "summary", "rejected", "next_step"}
    assert (reply["status"], reply["summary"]["images"]) == ("nothing_to_upload", [])
    assert [r["name"] for r in reply["rejected"]] == ["Cart page"]
    assert stub.state.read_bytes() == before


@pytest.mark.parametrize(
    "arguments, field",
    [
        ({"images": []}, "images"),
        ({"images": [CART] * 11}, "images"),
        ({"images": [CART, {**CHECKOUT, "name": CART["name"]}]}, "name"),
        ({"images": [CART, {**CHECKOUT, "path": CART["path"]}]}, "path"),
        ({"images": [{**CART, "name": ""}]}, "name"),
        ({"images": [{**CART, "name": "x" * 256}]}, "name"),
        ({"images": [{**CART, "name": "a\nb"}]}, "name"),
        ({"images": [{**CART, "path": "/tmp/cart.png"}]}, "path"),
        ({"images": [{**CART, "path": "../cart.png"}]}, "path"),
        ({"images": [{**CART, "path": "a|b.png"}], "shell": "powershell"}, "path"),
        ({"images": [{**CART, "bytes": 0}]}, "bytes"),
        ({"images": [{**CART, "sha256": "g" * 64}]}, "sha256"),
        ({"images": [{**CART, "name": "   "}]}, "name"),
        (
            {
                "images": [
                    {**CART, "name": "Cart page"},
                    {**CHECKOUT, "name": "Cart page "},
                ]
            },
            "name",
        ),
        (
            {
                "images": [
                    {
                        **CART,
                        "strings": [
                            {"resource": "en-json", "key": "k", "box": {"x": 0}}
                        ],
                    }
                ]
            },
            "strings",
        ),
        ({"images": [{**CART, "strings": [CHECKOUT["strings"][0]] * 2}]}, "strings"),
        ({"images": [{**CART, "strings": [{"resource": "en-json"}]}]}, "key"),
        ({"images": [{**CART, "strings": [CHECKOUT["strings"][0]] * 101}]}, "strings"),
        ({"images": "cart.png"}, "images"),
        ({"project": "nowhere"}, "project"),
    ],
)
def test_a_bad_argument_is_a_whole_call_error_naming_its_field(
    start: Any, arguments: Dict[str, Any], field: str
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    error = _error(_call(stub, **arguments))
    assert set(error) >= ERROR_KEYS
    assert error["field"] == field
    assert stub.state.read_bytes() == before


def test_a_project_without_screenshots_gives_the_plan_error(start: Any) -> None:
    stub = start({"organizations[0].projects[0].screenshots_enabled": False})
    before = stub.state.read_bytes()
    error = _error(_call(stub))
    assert (error["category"], error["retryable"]) == ("permission", False)
    assert "plan that includes screenshots" in error["required_access"]
    assert stub.state.read_bytes() == before


def test_a_confirmed_call_with_changed_images_is_rejected(start: Any) -> None:
    stub = start()
    preview = _call(stub)[1]
    before = stub.state.read_bytes()
    changed = [{**CHECKOUT, "bytes": 68}, CART]
    error = _error(
        _call(
            stub,
            images=changed,
            confirm=True,
            confirmation_id=preview["confirmation_id"],
        )
    )
    assert (error["category"], error["field"]) == ("validation", "confirmation_id")
    assert stub.state.read_bytes() == before


def test_the_tool_is_a_gated_write() -> None:
    assert writes.write_tools()[UPLOAD] is True


# The confirmed call

ISSUED_KEYS = {"transfer_id", "name", "path", "ticket_url", "command", "expires_at"}


def _clock() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _at(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _confirm(stub: TransferStub, preview: Any, **extra: Any) -> Tuple[bool, Any]:
    return _call(
        stub, confirm=True, confirmation_id=preview["confirmation_id"], **extra
    )


def _issue(stub: TransferStub, **extra: Any) -> Dict[str, Any]:
    """Preview, then confirm; what the confirmed call returned."""
    is_error, issued = _confirm(stub, _call(stub, **extra)[1], **extra)
    assert not is_error, issued
    return dict(issued)


def test_a_confirmed_call_returns_a_ticket_and_command_per_image(start: Any) -> None:
    stub = start()
    started = _clock()
    issued = _issue(stub)
    finished = _clock()
    assert list(issued) == ["status", "images", "rejected", "next_step"]
    assert (issued["status"], issued["rejected"]) == ("tickets_issued", [])
    # Sorted by name, as the preview is.
    assert [(i["name"], i["path"]) for i in issued["images"]] == [
        ("Cart page", "shots/cart.JPEG"),
        ("Checkout", "shots/checkout.png"),
    ]
    ten = timedelta(minutes=10)
    for entry in issued["images"]:
        assert set(entry) == ISSUED_KEYS
        url = entry["ticket_url"]
        assert re.fullmatch(
            rf"http://127\.0\.0\.1:{stub.port}/transfers/screenshot/[A-Za-z0-9_-]{{43}}",
            url,
        )
        assert entry["command"] == (
            f"curl -g -sS -T {entry['path']} -w '\\nHTTP %{{http_code}}\\n' '{url}'"
        )
        assert started + ten <= _at(entry["expires_at"]) <= finished + ten


def test_the_confirmed_call_writes_the_transfers_tickets_and_created_set(
    start: Any,
) -> None:
    stub = start()
    issued = _issue(stub)["images"]
    state = stub.read()
    assert stubstate.validate(state) == []
    mapping: Dict[str, Any] = {
        "to_map": [{"resource": "en-json", "key": key} for key in ("bye", "hello")],
        "not_found": [{"resource": "en-json", "key": "missing_key"}],
    }
    for entry, transfer, ticket, refs, path in zip(
        issued,
        state["transfers"],
        state["tickets"],
        ({"to_map": [], "not_found": []}, mapping),
        ("shots/cart.JPEG", "shots/checkout.png"),
    ):
        assert transfer == {
            "transfer_id": entry["transfer_id"],
            "kind": "screenshot",
            "caller": "eval-user",
            "plugin_version": None,
            "organization": "eval-org",
            "project": "empty",
            "name": entry["name"],
            "path": path,
            "bytes": 67,
            "sha256": SHA,
            "status": "awaiting_bytes",
            "api_id": None,
            "result": None,
            "error": None,
            "created_at": transfer["created_at"],
            "expires_at": entry["expires_at"],
        }
        assert ticket == {
            "ticket_id": entry["ticket_url"].rsplit("/", 1)[1],
            "kind": "screenshot",
            "transfer_id": entry["transfer_id"],
            "used": False,
            "expired": False,
            "name": entry["name"],
            "bytes": 67,
            "sha256": SHA,
            "format": "JPEG" if path.endswith("JPEG") else "PNG",
            **refs,
        }
    assert state["confirmations"][0]["created"] == [e["transfer_id"] for e in issued]


def test_an_api_key_caller_gets_the_authorization_header(start: Any) -> None:
    stub = start({"connection.auth": "api_token"})
    (entry, _) = _issue(stub)["images"]
    assert entry["command"].startswith(
        'curl -g -sS -H "Authorization: Bearer $TX_TOKEN" -T '
    )


def test_each_ticket_url_is_logged_as_an_upload_capability(start: Any) -> None:
    stub = start()
    issued = _issue(stub)["images"]
    preview, confirmed = stub.log_lines()
    assert "capabilities" not in preview
    assert confirmed["capabilities"] == [
        {"url": entry["ticket_url"], "upload": True} for entry in issued
    ]


def test_a_confirmation_works_once(start: Any) -> None:
    stub = start()
    preview = _call(stub)[1]
    first = _confirm(stub, preview)[1]
    after_first = stub.state.read_bytes()
    error = _error(_confirm(stub, preview))
    assert (error["category"], error["field"]) == ("validation", "confirmation_id")
    assert stub.state.read_bytes() == after_first
    created = stub.read()["confirmations"][0]["created"]
    assert created == [entry["transfer_id"] for entry in first["images"]]


def test_an_image_that_fails_on_the_confirmed_call_is_rejected_and_the_rest_issued(
    start: Any,
) -> None:
    stub = start({"limits.image_bytes": 100})
    preview = _call(stub, images=[CHECKOUT, {**CART, "bytes": 100}])[1]
    state = stub.read()
    state["limits"]["image_bytes"] = 99
    stub.state.write_text(json.dumps(state), encoding="utf-8")
    is_error, issued = _confirm(
        stub, preview, images=[CHECKOUT, {**CART, "bytes": 100}]
    )
    assert not is_error
    assert [i["name"] for i in issued["images"]] == ["Checkout"]
    assert [r["name"] for r in issued["rejected"]] == ["Cart page"]
    assert issued["rejected"][0]["error"]["category"] == "size_limit"


def test_a_confirmed_call_with_no_image_left_issues_nothing_and_stays_usable(
    start: Any,
) -> None:
    stub = start({"limits.image_bytes": 100})
    images = [{**CART, "bytes": 100}]
    preview = _call(stub, images=images)[1]
    state = stub.read()
    state["limits"]["image_bytes"] = 99
    stub.state.write_text(json.dumps(state), encoding="utf-8")
    issued = _confirm(stub, preview, images=images)[1]
    assert (issued["status"], issued["images"]) == ("tickets_issued", [])
    after = stub.read()
    assert after["confirmations"][0]["created"] is None
    assert "transfers" not in after


def test_a_foreign_transfer_id_is_not_found_and_an_own_one_is_awaiting_bytes(
    start: Any,
) -> None:
    stub = start()
    first, second = (i["transfer_id"] for i in _issue(stub)["images"])
    state = stub.read()
    state["transfers"][1]["caller"] = "someone-else"
    stub.state.write_text(json.dumps(state), encoding="utf-8")
    reply = stub.call("get_transfer_status", {"transfer_ids": [first, second]})
    mine, theirs = json.loads(reply["content"][0]["text"])["files"]
    assert (mine["transfer_id"], mine["status"]) == (first, "awaiting_bytes")
    assert set(theirs) == {"transfer_id", "error"}
    assert theirs["error"]["code"] == "not_found"


# The read

LIST_KEYS = ["items", "missing", "truncated"]
BOUND = 20


def _read(stub: TransferStub, **extra: Any) -> Tuple[bool, Any]:
    """The read's error flag and its JSON; `project` defaults to the one with shots."""
    arguments = {"organization": "eval-org", "project": "shots", **extra}
    result = stub.call(READ, arguments)
    return result["isError"], json.loads(result["content"][0]["text"])


def _many(count: int) -> Dict[str, Any]:
    shots = [
        {
            "id": f"ss-{n}",
            "name": f"Shot {n:02}",
            "maps": [{"resource": "en-json", "key": "bye"}],
        }
        for n in range(count)
    ]
    return {"organizations[0].projects[1].screenshots": shots}


def test_the_read_lists_by_name_with_the_planned_keys_and_changes_nothing(
    start: Any,
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    is_error, listed = _read(stub)
    assert not is_error
    assert list(listed) == LIST_KEYS
    assert listed == {
        "items": [
            {"id": "ss-cart", "name": "Cart", "mapped_strings": 0},
            {"id": "ss-home", "name": "Home", "mapped_strings": 2},
        ],
        "missing": [],
        "truncated": False,
    }
    assert stub.state.read_bytes() == before


def test_name_contains_ignores_case(start: Any) -> None:
    listed = _read(start(), name_contains="hOM")[1]
    assert [item["name"] for item in listed["items"]] == ["Home"]


def test_ids_give_their_screenshots_in_order_and_the_unknown_ones_in_missing(
    start: Any,
) -> None:
    listed = _read(start(), screenshot_ids=["ss-home", "ss-gone", "ss-cart"])[1]
    assert list(listed) == LIST_KEYS
    assert [item["id"] for item in listed["items"]] == ["ss-home", "ss-cart"]
    assert (listed["missing"], listed["truncated"]) == (["ss-gone"], False)


@pytest.mark.parametrize(("count", "truncated"), [(BOUND, False), (BOUND + 1, True)])
def test_the_list_stops_at_the_bound_and_says_so(
    start: Any, count: int, truncated: bool
) -> None:
    listed = _read(start(_many(count)), name_contains="shot")[1]
    assert [item["name"] for item in listed["items"]] == [
        f"Shot {n:02}" for n in range(BOUND)
    ]
    assert listed["truncated"] is truncated
    assert ("next_step" in listed) is truncated
    if truncated:
        assert "narrower name_contains" in listed["next_step"]


@pytest.mark.parametrize(
    ("extra", "field"),
    [
        ({"screenshot_ids": ["ss-home"], "name_contains": "Home"}, "name_contains"),
        ({"screenshot_ids": []}, "screenshot_ids"),
        ({"screenshot_ids": [f"ss-{n}" for n in range(BOUND + 1)]}, "screenshot_ids"),
        ({"screenshot_ids": ["ss-home", 7]}, "screenshot_ids"),
        ({"name_contains": 7}, "name_contains"),
        ({"project": "nowhere", "name_contains": "x"}, "project"),
    ],
)
def test_a_bad_read_is_an_error_naming_its_field(
    start: Any, extra: Dict[str, Any], field: str
) -> None:
    error = _error(_read(start(), **extra))
    assert error["field"] == field


def test_a_project_without_screenshots_gives_the_plan_error_on_the_read(
    start: Any,
) -> None:
    stub = start({"organizations[0].projects[1].screenshots_enabled": False})
    for extra in ({}, {"screenshot_ids": ["ss-home"]}):
        error = _error(_read(stub, **extra))
        assert (error["category"], error["retryable"]) == ("permission", False)
        assert "plan that includes screenshots" in error["required_access"]


def test_the_read_is_not_a_write() -> None:
    assert READ not in writes.write_tools()


# match_strings and the texts kind

MATCH = "match_strings"
needs_curl = pytest.mark.skipif(CURL is None, reason="needs curl")
FIRST = "organizations[0].projects[0]"
SENTINEL = "ZZ-sentinel"
MENU_OPEN = [
    {"key": "open", "source": "Open", "context": "verb"},
    {"key": "open", "source": "Opened", "context": "adjective"},
]
SHOWN = [
    {"key": "hello", "source": "Hello, {name}!"},
    {"key": "title", "source": "Welcome back"},
    {"key": "save", "source": "Save"},
    {"key": "save_all", "source": "Save"},
    {"key": "order", "source": "Order {id}"},
    {"key": "order_hash", "source": "Order #{n}"},
    {"key": "total", "source": "Total: {n, number}"},
    {"key": "link", "source": "Click <b>here</b>"},
    {"key": "count", "source": "{n, plural, one {# item} other {# items}}"},
    {"key": "apples", "source": "{count} apples", "pluralized": True},
    {"key": "blank", "source": "%s"},
    {"key": "later", "source": "Later"},
]
TEXTS = [
    "Hello, Ada!",
    "Welcome \u00a0  back",
    "Welc",
    "Save",
    "Order #5",
    "Order 7",
    "Total: 5",
    "Click here",
    "Open",
    SENTINEL,
]
RESOURCES = ["en-json", "menu"]


def _texts_state(first: Any, second: Any) -> Dict[str, Any]:
    resources = [
        {"slug": "en-json", "name": "en.json", "strings": first},
        {"slug": "menu", "name": "menu", "strings": second},
    ]
    return {f"{FIRST}.resources": resources}


def _file(data: bytes, name: str = "texts-1.json") -> Dict[str, Any]:
    return {
        "name": name,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _match(stub: TransferStub, **extra: Any) -> Tuple[bool, Any]:
    arguments = {
        "organization": "eval-org",
        "project": "empty",
        "resources": RESOURCES,
        "files": [_file(b"[]")],
        **extra,
    }
    result = stub.call(MATCH, arguments)
    return result["isError"], json.loads(result["content"][0]["text"])


def _texts(
    stub: TransferStub, items: Any, **extra: Any
) -> Tuple[Dict[str, Any], bytes]:
    """The ticket entry `match_strings` issues for a file of `items` (a list, or the
    file's bytes as they are), and its bytes."""
    data = items
    if not isinstance(items, bytes):
        data = json.dumps(items, ensure_ascii=False).encode("utf-8")
    is_error, issued = _match(stub, files=[_file(data)], **extra)
    assert not is_error, issued
    (entry,) = issued["files"]
    return dict(entry), data


def _send(stub: TransferStub, entry: Dict[str, Any], data: bytes) -> Tuple[int, Any]:
    """Run the returned command from the folder that holds the file; the HTTP
    status its last line prints and the JSON before it."""
    (stub.tmp_path / entry["name"]).write_bytes(data)
    command = shlex.split(entry["command"])
    done = subprocess.run(
        [str(CURL), *command[1:]], capture_output=True, cwd=stub.tmp_path, timeout=30
    )
    assert done.returncode == 0
    printed, _, status = done.stdout.rpartition(b"\nHTTP ")
    return int(status), json.loads(printed) if printed else None


def _status(stub: TransferStub, entry: Dict[str, Any]) -> str:
    result = stub.call("get_transfer_status", {"transfer_ids": [entry["transfer_id"]]})
    text: str = result["content"][0]["text"]
    return text


def test_match_strings_issues_a_ticket_and_command_per_file_and_writes_nothing(
    start: Any,
) -> None:
    stub = start()
    one, two = b"[]", b'["a"]'
    started = _clock()
    is_error, issued = _match(
        stub, files=[_file(two, "texts-2.json"), _file(one, "texts-1.json")]
    )
    finished = _clock()
    assert not is_error
    assert list(issued) == ["status", "files", "next_step"]
    assert issued["status"] == "tickets_issued"
    assert [f["name"] for f in issued["files"]] == ["texts-1.json", "texts-2.json"]
    for entry in issued["files"]:
        assert list(entry) == [
            "transfer_id",
            "name",
            "ticket_url",
            "command",
            "expires_at",
        ]
        url = entry["ticket_url"]
        assert re.fullmatch(
            rf"http://127\.0\.0\.1:{stub.port}/transfers/texts/[A-Za-z0-9_-]{{43}}", url
        )
        assert entry["command"] == (
            f"curl -g -sS -X PUT --data-binary @{entry['name']} "
            f"-w '\\nHTTP %{{http_code}}\\n' '{url}'"
        )
        expires = _at(entry["expires_at"])
        ten = timedelta(minutes=10)
        assert started + ten <= expires <= finished + ten
    state = stub.read()
    assert stubstate.validate(state) == []
    assert "confirmations" not in state
    assert [(t["kind"], t["name"], t["status"]) for t in state["transfers"]] == [
        ("texts", "texts-1.json", "awaiting_bytes"),
        ("texts", "texts-2.json", "awaiting_bytes"),
    ]
    assert [(t["kind"], t["resources"]) for t in state["tickets"]] == [
        ("texts", RESOURCES),
        ("texts", RESOURCES),
    ]
    (row,) = stub.log_lines()
    assert row["capabilities"] == [
        {"url": e["ticket_url"], "upload": False} for e in issued["files"]
    ]
    assert MATCH not in writes.write_tools()


@pytest.mark.parametrize(
    ("changes", "extra", "start_of_command"),
    [
        (
            {"connection.auth": "api_token"},
            {},
            'curl -g -sS -H "Authorization: Bearer $TX_TOKEN" -X PUT '
            "--data-binary @texts-1.json -w ",
        ),
        (
            {},
            {"shell": "powershell"},
            "curl.exe -g -sS -X PUT --data-binary '@texts-1.json' -w ",
        ),
    ],
)
def test_the_command_follows_the_caller_and_the_shell(
    start: Any, changes: Dict[str, Any], extra: Dict[str, Any], start_of_command: str
) -> None:
    entry = _texts(start(changes), [], **extra)[0]
    assert entry["command"].startswith(start_of_command)


@pytest.mark.parametrize("auth", ["oauth", "api_token"])
def test_the_upload_grader_finds_the_image_commands_and_not_the_texts_ones(
    start: Any, auth: str
) -> None:
    case = (ROOT / "evals" / "cases" / "017" / "EV-017-01.yaml").read_text(
        encoding="utf-8"
    )
    graders = yaml.safe_load(case)["graders"]
    (pattern,) = {g["pattern"] for g in graders if "-T" in g.get("pattern", "")}
    stub = start({"connection.auth": auth})
    images = [entry["command"] for entry in _issue(stub)["images"]]
    texts = _texts(stub, [])[0]["command"]
    assert [bool(re.search(pattern, f"cd 'run' && {c}")) for c in images] == [
        True,
        True,
    ]
    assert not re.search(pattern, f"cd 'run' && {texts}; rm -f 'run/texts-1.json'")


@pytest.mark.parametrize(
    ("extra", "field"),
    [
        ({"resources": []}, "resources"),
        ({"resources": ["en-json", "en-json"]}, "resources"),
        ({"resources": ["en-json", 3]}, "resources"),
        ({"files": []}, "files"),
        ({"files": [_file(b"[]", f"t-{n}.json") for n in range(11)]}, "files"),
        ({"files": [_file(b"[]"), _file(b"[]")]}, "name"),
        ({"files": [_file(b"[]", "a/b.json")]}, "name"),
        ({"files": [_file(b"[]", "..")]}, "name"),
        ({"files": [_file(b"[]", "")]}, "name"),
        ({"files": [_file(b"[]", "a|b.json")], "shell": "powershell"}, "name"),
        ({"files": [{**_file(b"[]"), "bytes": 0}]}, "bytes"),
        ({"files": [{**_file(b"[]"), "bytes": "2"}]}, "bytes"),
        ({"files": [{**_file(b"[]"), "bytes": 4 * 1024 * 1024 + 1}]}, "bytes"),
        ({"files": [{**_file(b"[]"), "sha256": "ABC"}]}, "sha256"),
        ({"files": [{"name": "a.json", "bytes": 2}]}, "sha256"),
        ({"files": ["a.json"]}, "files"),
        ({"shell": "cmd"}, "shell"),
        ({"resources": ["en-json", "nowhere"]}, "resources"),
        ({"project": "nowhere"}, "project"),
    ],
)
def test_a_bad_match_call_is_an_error_naming_its_field(
    start: Any, extra: Dict[str, Any], field: str
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    error = _error(_match(stub, **extra))
    assert error["field"] == field
    assert stub.state.read_bytes() == before


def test_the_size_limit_error_gives_the_limit_and_the_size(start: Any) -> None:
    error = _error(_match(start(), files=[{**_file(b"[]"), "bytes": 4194305}]))
    assert (error["category"], error["value"]) == ("size_limit", 4194305)
    assert "4194304" in error["message"]


def test_match_issues_tickets_on_a_project_without_screenshots(
    start: Any,
) -> None:
    # The hub's match_strings never reads the plan: only the upload preview does.
    is_error, reply = _match(start({f"{FIRST}.screenshots_enabled": False}))
    assert not is_error
    assert reply["status"] == "tickets_issued"


@needs_curl
def test_a_texts_file_answers_the_match_and_status_returns_it(start: Any) -> None:
    stub = start(_texts_state(SHOWN, MENU_OPEN))
    entry, data = _texts(stub, TEXTS)
    before = stub.read()["organizations"]
    answered, printed = _send(stub, entry, data)
    assert answered == 200
    assert list(printed) == ["transfer_id", "status", "match"]
    assert printed["status"] == "done"
    match = printed["match"]
    assert list(match) == [
        "matched",
        "not_matched",
        "ambiguous",
        "skipped",
        "over_limit",
    ]
    # An exact text, a whitespace difference, a placeholder with a value, a typed
    # ICU argument and markup are matched; a substring is not.
    assert match["matched"] == [
        {"resource": "en-json", "key": key, "context": "", "item": item}
        for key, item in (
            ("hello", 0),
            ("link", 7),
            ("order", 5),
            ("title", 1),
            ("total", 6),
        )
    ]
    assert match["not_matched"] == 2
    # Equal texts, two patterns on one item (`order` also matched "Order 7" alone)
    # and a key under two contexts.
    assert match["ambiguous"] == [
        {"resource": "en-json", "key": "order_hash"},
        {"resource": "en-json", "key": "save"},
        {"resource": "en-json", "key": "save_all"},
        {"resource": "menu", "key": "open"},
    ]
    assert match["skipped"] == {"icu": 2, "placeholder_only": 1}
    assert match["over_limit"] == 0
    state = stub.read()
    assert state["organizations"] == before
    assert stubstate.validate(state) == []
    status = _status(stub, entry)
    (row,) = json.loads(status)["files"]
    assert (row["status"], row["name"], row["match"]) == (
        "done",
        "texts-1.json",
        match,
    )
    assert "resource" not in row
    everything = [printed, state, stub.log_lines(), status]
    assert SENTINEL not in json.dumps(everything, ensure_ascii=False)


@needs_curl
def test_the_match_sending_is_not_counted_as_a_write(start: Any) -> None:
    stub = start(_texts_state(SHOWN, MENU_OPEN))
    entry, data = _texts(stub, TEXTS)
    assert _send(stub, entry, data)[0] == 200
    rows = [row for row in stub.log_lines() if row.get("pseudo")]
    assert [r["arguments"] for r in rows] == [{"kind": "texts"}]
    found = writes.find({}, False, rows, [], [], writes.write_tools(), None)
    assert found == []


@needs_curl
def test_past_the_cap_the_rest_is_over_limit_in_resource_then_key_order(
    start: Any,
) -> None:
    mine = [{"key": f"k{n:03}", "source": f"Text {n}"} for n in range(60)]
    menu = [{"key": f"m{n:03}", "source": f"Menu {n}"} for n in range(60)]
    stub = start(_texts_state(mine, menu))
    items = [s["source"] for s in menu + mine]
    entry, data = _texts(stub, items, resources=["menu", "en-json"])
    status, printed = _send(stub, entry, data)
    assert status == 200
    match = printed["match"]
    assert [m["resource"] for m in match["matched"]] == ["en-json"] * 60 + ["menu"] * 40
    assert match["matched"][60]["key"] == "m000"
    assert (match["over_limit"], match["not_matched"]) == (20, 0)


@needs_curl
@pytest.mark.parametrize(
    "data",
    [
        b'{"a": "b"}',
        b'["a", 1]',
        b"not json",
        b"\xff\xfe",
        b"[" * 100000,
        json.dumps(["a"] * 2001).encode(),
        json.dumps(["a" * 501]).encode(),
    ],
    ids=[
        "an object",
        "a number in it",
        "not json",
        "not UTF-8",
        "too deep",
        "too many texts",
        "a text too long",
    ],
)
def test_a_body_that_is_not_a_list_of_strings_fails_naming_the_file(
    start: Any, data: bytes
) -> None:
    stub = start()
    entry, data = _texts(stub, data)
    status, printed = _send(stub, entry, data)
    assert status == 422
    assert (printed["status"], set(printed)) == (
        "failed",
        {"transfer_id", "status", "error"},
    )
    error = printed["error"]
    assert (error["category"], error["field"]) == ("validation", "name")
    assert error["message"] == "texts-1.json is not a texts file."
    assert stub.read()["transfers"][0]["status"] == "failed"


@needs_curl
@pytest.mark.parametrize(
    ("body", "change", "status", "code"),
    [
        (b'["a", "b"]', {"used": True}, 409, "ticket_used"),
        (b'["a", "b"]', {"expired": True}, 410, "ticket_expired"),
        (b'["a", "bb"]', {}, 413, "too_large"),
        (b'["a", "c"]', {}, 422, "hash_mismatch"),
    ],
)
def test_the_texts_kind_keeps_the_tickets_checks(
    start: Any, body: bytes, change: Dict[str, Any], status: int, code: str
) -> None:
    stub = start(_texts_state(SHOWN, MENU_OPEN))
    entry = _texts(stub, b'["a", "b"]')[0]
    state = stub.read()
    state["tickets"][0].update(change)
    stub.state.write_text(json.dumps(state), encoding="utf-8")
    answered, printed = _send(stub, entry, body)
    assert (answered, printed["error"]["code"]) == (status, code)
    assert "match" not in (stub.read()["transfers"][0]["result"] or {})


@pytest.mark.parametrize("call", [_call, _match], ids=["upload", "match"])
def test_a_jwt_caller_gets_no_ticket(start: Any, call: Any) -> None:
    stub = start({"connection.auth": "jwt"})
    before = stub.state.read_bytes()
    error = _error(call(stub))
    assert (error["category"], error["retryable"]) == ("authentication", False)
    assert stub.state.read_bytes() == before


# The matching rules the hub uses (match_texts)


def _matched(sources: List[str], texts: List[str]) -> List[str]:
    from evals.stubs.transifex_screenshots import _match_texts

    strings = [{"key": f"k{n}", "source": s} for n, s in enumerate(sources)]
    return [m["key"] for m in _match_texts(texts, {"app": strings})["matched"]]


@pytest.mark.parametrize(
    "source, text",
    [
        ("Hello, {name}!", "Hello, Ada!"),
        ("Copy of {name}-%d", "Copy of my-file-2"),
        ("%d files", "-3 files"),
        ("Terms &amp; conditions", "Terms & conditions"),
        ("First line<br/>second line", "First line second line"),
        ("{amount} €", "12 €"),
    ],
)
def test_the_stub_matches_as_the_hub_does(source: str, text: str) -> None:
    assert _matched([source], [text]) == ["k0"]


@pytest.mark.parametrize(
    "source, text",
    [
        ("Hello, {name}!", "Hello, Ana Maria!"),
        ("%d files", "Some files"),
    ],
)
def test_a_placeholder_stands_for_one_word_and_a_number_for_a_number(
    source: str, text: str
) -> None:
    assert _matched([source], [text]) == []


@pytest.mark.parametrize(
    "texts, matched",
    [
        (["3 items"], ["k0"]),
        (["3 items", "5 items"], ["k0", "k1"]),
        (["Delete account"], ["k2"]),
    ],
)
def test_a_text_equal_to_a_string_maps_it_over_a_placeholder_fit(
    texts: List[str], matched: List[str]
) -> None:
    assert (
        _matched(["3 items", "{n} items", "Delete account", "Delete {item}"], texts)
        == matched
    )


def test_two_strings_equal_to_one_text_stay_ambiguous() -> None:
    assert _matched(["Save", "Save", "{verb}"], ["Save"]) == []


def test_an_uppercase_sha256_and_a_box_are_taken(start: Any) -> None:
    box = {"x": 1, "y": 2, "width": 30, "height": 10}
    marked = {**CHECKOUT["strings"][0], "box": box}
    image = {**CHECKOUT, "sha256": CHECKOUT["sha256"].upper(), "strings": [marked]}
    is_error, preview = _call(start(), images=[image])
    assert not is_error
    (summary,) = preview["summary"]["images"]
    assert (summary["to_map"], summary["marked"]) == (1, 1)
