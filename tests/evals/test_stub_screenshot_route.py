"""Tests for the screenshot kind of the stub transfer route, sent to with a real curl."""

from __future__ import annotations

import hashlib
import json
import socket
import struct
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional
from urllib.parse import urlsplit

import pytest
from test_stub_screenshot_tools import CHECKOUT, _issue, _state
from test_stub_transfer_http import CURL, TransferStub

from evals import stubstate

pytestmark = pytest.mark.skipif(CURL is None, reason="needs curl")

SIGNATURE = b"\x89PNG\r\n\x1a\n"
FIRST = "organizations[0].projects[0]"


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


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data))
    )


def _png(shade: int) -> bytes:
    """A valid 1x1 PNG; two shades have the same size and different bytes."""
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixel = zlib.compress(bytes([0, shade, shade, shade]))
    return (
        SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", pixel)
        + _chunk(b"IEND", b"")
    )


GOOD, SAME_SIZE = _png(10), _png(20)


def _image(data: bytes, path: str = "shots/checkout.png") -> Dict[str, Any]:
    return {
        **CHECKOUT,
        "path": path,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _ticket(stub: TransferStub, data: bytes, path: str = "shots/checkout.png") -> str:
    """Issue one ticket for `data` through the tool; the URL path it names."""
    (entry,) = _issue(stub, images=[_image(data, path)])["images"]
    url: str = urlsplit(entry["ticket_url"]).path
    return url


def _edit(stub: TransferStub, change: Callable[[Dict[str, Any]], None]) -> None:
    state = stub.read()
    change(state)
    stub.state.write_text(json.dumps(state), encoding="utf-8")


def _shots(stub: TransferStub) -> List[Dict[str, Any]]:
    shots: List[Dict[str, Any]] = stub.read()["organizations"][0]["projects"][0][
        "screenshots"
    ]
    return shots


def test_a_good_image_creates_the_screenshot_and_its_maps(start: Any) -> None:
    stub = start()
    path = _ticket(stub, GOOD)
    status, printed = stub.curl(GOOD, path=path)
    assert status == 200
    assert list(printed) == ["transfer_id", "status", "screenshot"]
    assert printed["status"] == "done"
    shot = printed["screenshot"]
    assert list(shot) == ["id", "name", "strings"]
    assert (shot["id"], shot["name"]) == ("ss-1", "Checkout")
    assert shot["strings"] == [
        {"resource": "en-json", "key": "bye", "outcome": "mapped"},
        {"resource": "en-json", "key": "hello", "outcome": "mapped"},
        {"resource": "en-json", "key": "missing_key", "outcome": "not_found"},
    ]
    state = stub.read()
    assert stubstate.validate(state) == []
    assert _shots(stub) == [
        {
            "id": "ss-1",
            "name": "Checkout",
            "format": "PNG",
            "bytes": len(GOOD),
            "maps": [
                {"resource": "en-json", "key": "bye"},
                {"resource": "en-json", "key": "hello"},
            ],
        }
    ]
    transfer = state["transfers"][0]
    assert (transfer["status"], state["tickets"][0]["used"]) == ("done", True)

    # get_transfer_status reads the same result back.
    reply = stub.call("get_transfer_status", {"transfer_ids": [printed["transfer_id"]]})
    status_text = reply["content"][0]["text"]
    (entry,) = json.loads(status_text)["files"]
    assert (entry["status"], entry["name"]) == ("done", "Checkout")
    assert entry["screenshot"] == shot
    assert "resource" not in entry

    # The image itself is kept nowhere: not in the state, the log or an answer.
    everything = [printed, state, stub.log_lines(), status_text]
    assert SIGNATURE.decode("latin-1") not in json.dumps(everything, ensure_ascii=False)


@pytest.mark.parametrize(
    "path, data",
    [
        ("shots/checkout.png", b"GIF89a" + bytes(30)),
        ("shots/checkout.jpg", GOOD),
    ],
    ids=["not an image", "a PNG named .jpg"],
)
def test_a_wrong_magic_number_is_the_format_error_and_creates_nothing(
    start: Any, path: str, data: bytes
) -> None:
    stub = start()
    url = _ticket(stub, data, path)
    before = stub.read()["organizations"]
    status, printed = stub.curl(data, path=url)
    assert status == 422
    assert (printed["status"], set(printed)) == (
        "failed",
        {"transfer_id", "status", "error"},
    )
    error = printed["error"]
    assert (error["category"], error["field"]) == ("validation", "path")
    assert path in error["message"]
    state = stub.read()
    assert state["organizations"] == before
    assert (state["transfers"][0]["status"], state["tickets"][0]["used"]) == (
        "failed",
        True,
    )
    assert state["transfers"][0]["error"] == error


@pytest.mark.parametrize(
    "body, expired, answered, code, used",
    [
        (GOOD + b" ", False, 413, "too_large", True),
        (SAME_SIZE, False, 422, "hash_mismatch", True),
        (GOOD, True, 410, "ticket_expired", False),
    ],
    ids=["over the declared size", "other bytes", "expired"],
)
def test_a_refused_body_prints_the_error_and_creates_nothing(
    start: Any, body: bytes, expired: bool, answered: int, code: str, used: bool
) -> None:
    stub = start()
    path = _ticket(stub, GOOD)
    _edit(stub, lambda state: state["tickets"][0].update(expired=expired))
    before = stub.read()["organizations"]
    status, printed = stub.curl(body, path=path)
    assert (status, printed["error"]["code"]) == (answered, code)
    state = stub.read()
    assert state["organizations"] == before
    assert state["tickets"][0]["used"] is used


def test_a_used_ticket_is_refused_and_creates_no_second_screenshot(start: Any) -> None:
    stub = start()
    path = _ticket(stub, GOOD)
    assert stub.curl(GOOD, path=path)[0] == 200
    status, printed = stub.curl(GOOD, path=path)
    assert (status, printed["error"]["code"]) == (409, "ticket_used")
    assert len(_shots(stub)) == 1


def test_a_body_that_stops_releases_the_ticket_and_a_later_curl_creates_one(
    start: Any,
) -> None:
    stub = start()
    path = _ticket(stub, GOOD)
    head = (
        f"PUT {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(GOOD)}\r\n\r\n"
    ).encode()
    with socket.create_connection(("127.0.0.1", stub.port), timeout=10) as client:
        client.sendall(head + GOOD[:10])
        client.shutdown(socket.SHUT_WR)
        assert client.recv(4096).startswith(b"HTTP/1.0 408")
    assert _shots(stub) == []
    assert stub.curl(GOOD, path=path)[0] == 200
    assert [shot["name"] for shot in _shots(stub)] == ["Checkout"]


def test_a_lost_map_is_reported_mapped_and_missing_from_the_state(start: Any) -> None:
    stub = start({f"{FIRST}.stub_map_lost": [{"name": "Checkout", "key": "hello"}]})
    path = _ticket(stub, GOOD)
    status, printed = stub.curl(GOOD, path=path)
    assert status == 200
    outcomes = {s["key"]: s["outcome"] for s in printed["screenshot"]["strings"]}
    assert outcomes == {"bye": "mapped", "hello": "mapped", "missing_key": "not_found"}
    assert _shots(stub)[0]["maps"] == [{"resource": "en-json", "key": "bye"}]


def test_the_read_counts_one_map_fewer_for_a_lost_map(start: Any) -> None:
    stub = start({f"{FIRST}.stub_map_lost": [{"name": "Checkout", "key": "hello"}]})
    assert stub.curl(GOOD, path=_ticket(stub, GOOD))[0] == 200
    result = stub.call(
        "get_screenshots",
        {"organization": "eval-org", "project": "empty", "name_contains": "check"},
    )
    (item,) = json.loads(result["content"][0]["text"])["items"]
    assert (item["name"], item["mapped_strings"]) == ("Checkout", 1)


def test_a_project_that_lost_its_screenshots_plan_fails_the_route(start: Any) -> None:
    stub = start()
    path = _ticket(stub, GOOD)
    _edit(
        stub,
        lambda state: state["organizations"][0]["projects"][0].update(
            screenshots_enabled=False
        ),
    )
    status, printed = stub.curl(GOOD, path=path)
    assert status == 502
    assert (printed["status"], printed["error"]["category"]) == ("failed", "permission")
    assert _shots(stub) == []
