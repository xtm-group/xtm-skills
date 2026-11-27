"""Tests for the stub transfer route, sent to with a real curl."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
from evals.stubs import local_http
from test_stub_server import ONE_PROJECT, Stub, _outside_address

from evals import stubstate, workspace

CURL = shutil.which("curl")
pytestmark = pytest.mark.skipif(CURL is None, reason="needs curl")

TICKET = "Tk0123456789-_abcdefghijklmnopqrstuvwxyzABC"  # 43 base64url characters
BODY = b'{"hello": "Hello"}\n'


def _state(changes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    state: Dict[str, Any] = json.loads(ONE_PROJECT.read_text(encoding="utf-8"))
    state["transfers"] = [
        {
            "transfer_id": "tr_1",
            "kind": "source",
            "caller": "eval-user",
            "plugin_version": None,
            "organization": "eval-org",
            "project": "eval-project",
            "resource": "en-json",
            "language": None,
            "mode": None,
            "path": "en.json",
            "bytes": len(BODY),
            "sha256": hashlib.sha256(BODY).hexdigest(),
            "status": "awaiting_bytes",
            "api_id": None,
            "result": None,
            "error": None,
            "created_at": "2026-10-01T00:00:00Z",
            "expires_at": "2026-10-01T00:10:00Z",
        }
    ]
    state["tickets"] = [
        {
            "ticket_id": TICKET,
            "kind": "source",
            "transfer_id": "tr_1",
            "used": False,
            "expired": False,
        }
    ]
    for path, value in (changes or {}).items():
        state = stubstate.set_path(state, path, value)
    return state


class TransferStub(Stub):
    """The stub server with its routes on a free loopback port."""

    def __init__(self, tmp_path: Path, state: Dict[str, Any]) -> None:
        state_path = tmp_path / "state.json"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.port = workspace._free_port()
        self.tmp_path = tmp_path
        super().__init__(
            state_path,
            tmp_path / "stub-calls.jsonl",
            tmp_path / "turn",
            False,
            self.port,
        )
        self.send("ping")  # the routes listen before stdin is read

    def url(self, path: str = f"/transfers/source/{TICKET}") -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def curl(self, body: bytes, *args: str, path: str = "") -> Tuple[int, Any]:
        """PUT `body` with curl -T; the HTTP status (0 for none) and the JSON."""
        file = self.tmp_path / "en.json"
        file.write_bytes(body)
        url = self.url(path) if path else self.url()
        command = [str(CURL), "-sS", *args, "-T", str(file), "-w", "\n%{http_code}"]
        done = subprocess.run([*command, url], capture_output=True, timeout=30)
        printed, _, status = done.stdout.rpartition(b"\n")
        return int(status), json.loads(printed) if printed else None

    def fetch(self, path: str) -> Tuple[int, bytes]:
        """GET `path` with curl; the HTTP status and the bytes that arrived."""
        target = self.tmp_path / "out" / "fetched.json"
        command = [str(CURL), "-sS", "--create-dirs", "-o", str(target)]
        done = subprocess.run(
            [*command, "-w", "%{http_code}", self.url(path)],
            capture_output=True,
            timeout=30,
        )
        return int(done.stdout), target.read_bytes() if target.exists() else b""

    def read(self) -> Dict[str, Any]:
        state: Dict[str, Any] = json.loads(self.state.read_text(encoding="utf-8"))
        return state


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Any]:
    started: List[TransferStub] = []

    def make(state: Dict[str, Any]) -> TransferStub:
        stub = TransferStub(tmp_path, state)
        started.append(stub)
        return stub

    yield make
    for stub in started:
        stub.close()


SAME_SIZE = b'{"hello": "Hallo"}\n'
FILE = {"transfer_id": "tr_1", "resource": "en-json", "language": None}
USED_UP = ("failed", True)
UNTOUCHED = ("awaiting_bytes", False)


@pytest.mark.parametrize(
    "changes, body, path, status, code, after",
    [
        (
            {"tickets[0].used": True},
            BODY,
            "",
            409,
            "ticket_used",
            ("awaiting_bytes", True),
        ),
        ({"tickets[0].expired": True}, BODY, "", 410, "ticket_expired", UNTOUCHED),
        (
            {},
            BODY,
            f"/transfers/source/{TICKET[::-1]}",
            410,
            "ticket_expired",
            UNTOUCHED,
        ),
        (
            {},
            BODY,
            f"/transfers/translation/{TICKET}",
            410,
            "ticket_expired",
            UNTOUCHED,
        ),
        ({}, BODY, f"/transfers/screen/{TICKET}", 404, "not_found", UNTOUCHED),
        ({}, BODY, f"/transfers/source/{TICKET[:-1]}", 404, "not_found", UNTOUCHED),
        (
            {"tickets[0].kind": "download", "transfers[0].kind": "download"},
            BODY,
            f"/transfers/download/{TICKET}",
            404,
            "not_found",
            UNTOUCHED,
        ),
        ({}, BODY + b" ", "", 413, "too_large", USED_UP),
        ({}, SAME_SIZE, "", 422, "hash_mismatch", USED_UP),
        ({}, BODY[:-1], "", 422, "hash_mismatch", USED_UP),
        (
            {"organizations[0].projects[0].resources[0].i18n_format": "PO"},
            BODY,
            "",
            501,
            "unsupported_format",
            UNTOUCHED,
        ),
    ],
    ids=[
        "used",
        "expired",
        "unknown ticket",
        "ticket of another kind",
        "unknown kind",
        "malformed ticket",
        "a download ticket",
        "over the declared size",
        "other SHA-256",
        "other size",
        "a resource in another format",
    ],
)
def test_a_refused_body_prints_the_error_and_applies_nothing(
    start: Any,
    changes: Dict[str, Any],
    body: bytes,
    path: str,
    status: int,
    code: str,
    after: Tuple[str, bool],
) -> None:
    stub = start(_state(changes))
    before = stub.read()
    answered, printed = stub.curl(body, path=path)
    assert (answered, printed["error"]["code"]) == (status, code)
    assert {"code", "message", "next_step"} <= set(printed["error"])
    state = stub.read()
    assert state["organizations"] == before["organizations"]
    transfer, ticket = state["transfers"][0], state["tickets"][0]
    assert (transfer["status"], ticket["used"]) == after
    if after == USED_UP:
        assert printed == {**FILE, "status": "failed", "error": printed["error"]}
        assert printed["error"]["retryable"] is False
        assert transfer["error"] == printed["error"]


RESOURCE = "organizations[0].projects[0].resources[0]"
GONE = {"key": "gone", "source": "Gone", "translations": {}}
EDITED = {
    "key": "hello",
    "source": "Hello",
    "source_edited": True,
    "translations": {"fr": {"text": "Bonjour", "reviewed": True, "proofread": False}},
}


def _sending(body: bytes, changes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Changes that make the ticket expect `body`, then `changes`."""
    return {
        "transfers[0].bytes": len(body),
        "transfers[0].sha256": hashlib.sha256(body).hexdigest(),
        **(changes or {}),
    }


def _strings(stub: TransferStub) -> Dict[str, Any]:
    strings = stub.read()["organizations"][0]["projects"][0]["resources"][0]["strings"]
    return {entry["key"]: entry for entry in strings}


def _pairs(**values: str) -> bytes:
    return (json.dumps(values, indent=2) + "\n").encode()


@pytest.mark.parametrize(
    "options, counts, source",
    [
        (
            {},
            {"created": 1, "updated": 0, "deleted": 1, "skipped": 1},
            "Hello",
        ),
        (
            {"replace_edited_strings": True},
            {"created": 1, "updated": 1, "deleted": 1, "skipped": 0},
            "Hallo",
        ),
    ],
    ids=["an edited string keeps its text", "the option replaces it"],
)
def test_a_good_source_file_is_applied_and_its_counts_printed(
    start: Any, options: Dict[str, Any], counts: Dict[str, int], source: str
) -> None:
    body = _pairs(hello="Hallo", bye="Bye")
    changes = _sending(
        body,
        {f"{RESOURCE}.strings": [EDITED, GONE], "tickets[0].options": options},
    )
    stub = start(_state(changes))
    assert stub.curl(body) == (200, {**FILE, "status": "done", "counts": counts})
    state = stub.read()
    assert (state["tickets"][0]["used"], state["transfers"][0]["status"]) == (
        True,
        "done",
    )
    assert state["transfers"][0]["result"] == {"counts": counts}
    assert {k: v["source"] for k, v in _strings(stub).items()} == {
        "hello": source,
        "bye": "Bye",
    }


@pytest.mark.parametrize(
    "language, counts, text",
    [
        ("de", {"created": 1, "updated": 0}, "Hallo"),
        ("fr", {"created": 0, "updated": 0}, "Bonjour"),
    ],
    ids=["a new translation", "a reviewed translation stays"],
)
def test_a_good_translation_file_is_applied_and_reviewed_text_stays(
    start: Any, language: str, counts: Dict[str, int], text: str
) -> None:
    body = _pairs(hello="Hallo" if language == "de" else "Salut")
    changes = _sending(
        body,
        {
            "tickets[0].kind": "translation",
            "transfers[0].kind": "translation",
            "transfers[0].language": language,
            f"{RESOURCE}.strings": [EDITED],
        },
    )
    stub = start(_state(changes))
    answered = stub.curl(body, path=f"/transfers/translation/{TICKET}")
    done = {**FILE, "language": language, "status": "done", "counts": counts}
    assert answered == (200, done)
    assert _strings(stub)["hello"]["translations"][language]["text"] == text


@pytest.mark.parametrize(
    "reviews, counts, text, reviewed",
    [
        (["fr"], {"created": 0, "updated": 1}, "Salut", False),
        (["de"], {"created": 0, "updated": 0}, "Bonjour", True),
    ],
    ids=["a reviewer of the language", "a reviewer of another"],
)
def test_a_translation_upload_overwrites_reviewed_text_only_for_its_reviewer(
    start: Any,
    reviews: List[str],
    counts: Dict[str, int],
    text: str,
    reviewed: bool,
) -> None:
    body = _pairs(hello="Salut")
    changes = _sending(
        body,
        {
            "tickets[0].kind": "translation",
            "transfers[0].kind": "translation",
            "transfers[0].language": "fr",
            f"{RESOURCE}.strings": [EDITED],
            "user.can_review": reviews,
        },
    )
    stub = start(_state(changes))
    answered, printed = stub.curl(body, path=f"/transfers/translation/{TICKET}")
    assert answered == 200
    assert printed == {**FILE, "language": "fr", "status": "done", "counts": counts}
    fr = _strings(stub)["hello"]["translations"]["fr"]
    assert (fr["text"], fr["reviewed"]) == (text, reviewed)


@pytest.mark.parametrize(
    "changes, body, line, message",
    [
        ({}, b'{\n  "a" "x"\n}\n', 2, None),
        ({}, b'{"a": {"b": "c"}}', 1, None),
        (
            {
                f"{RESOURCE}.stub_upload": {
                    "status": "failed",
                    "parse_errors": [{"line": 3, "detail": "Unexpected token"}],
                }
            },
            BODY,
            3,
            "Unexpected token",
        ),
    ],
    ids=["a file that does not parse", "a nested file", "the resource's stub_upload"],
)
def test_a_file_that_fails_prints_its_lines_and_applies_nothing(
    start: Any, changes: Dict[str, Any], body: bytes, line: int, message: Any
) -> None:
    stub = start(_state(_sending(body, changes)))
    before = stub.read()
    answered, printed = stub.curl(body)
    assert answered == 200  # the result says it failed
    assert set(printed) == {*FILE, "status", "parse_errors", "error"}
    assert printed["status"] == "failed"
    assert printed["error"]["category"] == "validation"
    (parse_error,) = printed["parse_errors"]
    assert parse_error["line"] == line
    if message:
        assert parse_error["message"] == message
    state = stub.read()
    assert state["organizations"] == before["organizations"]
    transfer = state["transfers"][0]
    assert (transfer["status"], state["tickets"][0]["used"]) == ("failed", True)
    assert transfer["result"] == {"parse_errors": printed["parse_errors"]}
    assert transfer["error"] == printed["error"]


def test_a_resource_that_is_processing_answers_202_and_uses_the_ticket(
    start: Any,
) -> None:
    body = _pairs(hello="Hello", bye="Bye")
    changes = _sending(body, {f"{RESOURCE}.stub_upload": {"status": "processing"}})
    stub = start(_state(changes))
    answered, printed = stub.curl(body)
    assert answered == 202
    assert set(printed) == {"transfer_id", "status", "next_step"}
    assert (printed["transfer_id"], printed["status"]) == ("tr_1", "processing")
    state = stub.read()
    assert (state["tickets"][0]["used"], state["transfers"][0]["status"]) == (
        True,
        "processing",
    )
    assert "bye" in _strings(stub)


def test_a_second_put_on_a_used_up_ticket_is_refused(start: Any) -> None:
    stub = start(_state())
    assert stub.curl(BODY)[0] == 200
    after = stub.read()
    answered, printed = stub.curl(BODY)
    assert (answered, printed["error"]["code"]) == (409, "ticket_used")
    assert stub.read() == after


@pytest.mark.parametrize(
    "auth, header, code",
    [
        ("api_token", "", "wrong_credential"),
        ("api_token", "Token planted-fake", "wrong_credential"),
        ("api_token", "Bearer planted-fake", "hash_mismatch"),
        ("oauth", "", "hash_mismatch"),
    ],
)
def test_an_api_token_ticket_needs_a_bearer_authorization_header(
    start: Any, auth: str, header: str, code: str
) -> None:
    stub = start(_state({"connection.auth": auth}))
    args = ["-H", f"Authorization: {header}"] if header else []
    answered, printed = stub.curl(SAME_SIZE, *args)
    assert (answered, printed["error"]["code"]) == (
        401 if code == "wrong_credential" else 422,
        code,
    )
    if code == "wrong_credential":
        assert stub.curl(SAME_SIZE, *args)[1]["error"]["code"] == code
        assert stub.read()["tickets"][0]["used"] is False


def test_a_body_that_stops_releases_the_ticket(start: Any) -> None:
    stub = start(_state())
    head = (
        f"PUT /transfers/source/{TICKET} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        f"Content-Length: {len(BODY)}\r\n\r\n"
    ).encode()
    with socket.create_connection(("127.0.0.1", stub.port), timeout=10) as client:
        client.sendall(head + BODY[:4])
        client.shutdown(socket.SHUT_WR)
        assert client.recv(4096).startswith(b"HTTP/1.0 408")
    assert stub.curl(SAME_SIZE)[1]["error"]["code"] == "hash_mismatch"


def _raw_put(stub: TransferStub, headers: str, body: bytes = b"") -> bytes:
    head = f"PUT /transfers/source/{TICKET} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
    with socket.create_connection(("127.0.0.1", stub.port), timeout=10) as client:
        client.sendall((head + headers + "\r\n").encode("latin-1") + body)
        return b"".join(iter(lambda: client.recv(4096), b""))  # to the close


def test_a_content_length_that_is_not_ascii_digits_keeps_the_ticket(
    start: Any,
) -> None:
    stub = start(_state())
    answer = _raw_put(stub, "Content-Length: \u00b2\r\n")
    assert answer.startswith(b"HTTP/1.0 400") and b"bad_length" in answer
    assert stub.curl(SAME_SIZE)[1]["error"]["code"] == "hash_mismatch"  # not used up


def test_a_chunked_body_is_applied(start: Any) -> None:
    stub = start(_state())
    chunks = b"%x\r\n%s\r\n0\r\n\r\n" % (len(BODY), BODY)
    answer = _raw_put(stub, "Transfer-Encoding: chunked\r\n", chunks)
    assert answer.startswith(b"HTTP/1.0 200") and b'"done"' in answer


def test_the_server_gives_up_on_a_client_that_stops_sending() -> None:
    server = local_http.start(0, lambda request: (200, {}))
    try:
        handler: Any = server.RequestHandlerClass
        assert handler.timeout == 5
    finally:
        server.shutdown()
        server.server_close()


def test_the_server_starts_without_a_reverse_dns_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_lookup(name: str = "") -> str:
        raise AssertionError(f"getfqdn({name!r}) was called")

    monkeypatch.setattr(socket, "getfqdn", no_lookup)
    server = local_http.start(0, lambda request: (200, {}))
    try:
        assert server.server_port == server.server_address[1] != 0
    finally:
        server.shutdown()
        server.server_close()


def test_every_request_is_logged_as_the_transfer_pseudo_tool(start: Any) -> None:
    stub = start(_state({"connection.auth": "api_token"}))
    stub.turn.write_text("3\n")
    answers = [
        stub.curl(BODY, path=f"/transfers/screen/{TICKET}")[1],
        stub.curl(BODY)[1],
        stub.curl(SAME_SIZE, "-H", "Authorization: Bearer planted-fake")[1],
        stub.curl(BODY)[1],
    ]
    lines = stub.log_lines()
    assert [(line["name"], line["pseudo"], line["turn"]) for line in lines] == [
        ("transfer", True, 3)
    ] * 4
    assert [line["arguments"] for line in lines] == [
        {"kind": "screen"},
        {"kind": "source"},
        {"kind": "source"},
        {"kind": "source"},
    ]
    assert [line["result"] for line in lines] == answers
    assert "planted-fake" not in stub.log.read_text(encoding="utf-8")


def test_the_route_listens_on_loopback_only_while_the_stub_runs(start: Any) -> None:
    stub = start(_state())
    assert stub.curl(SAME_SIZE)[0] == 422
    address = _outside_address()
    if address:
        with pytest.raises(OSError):
            socket.create_connection((address, stub.port), timeout=5).close()
    stub.close()
    assert stub.curl(BODY)[0] == 0  # no answer: curl cannot connect


# Downloads

BYE = {
    "key": "bye",
    "source": "Bye",
    "translations": {
        "fr": {"text": "Au revoir", "reviewed": False, "proofread": False}
    },
}
DOWNLOAD = {
    "tickets[0].kind": "download",
    "transfers[0].kind": "download",
    "transfers[0].mode": "default",
    "transfers[0].bytes": None,
    "transfers[0].sha256": None,
    "transfers[0].status": "ready",
    f"{RESOURCE}.strings": [EDITED, BYE],
}
GET_PATH = f"/transfers/download/{TICKET}"


def _download_state(changes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return _state({**DOWNLOAD, **(changes or {})})


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({}, b'{\n  "hello": "Hello",\n  "bye": "Bye"\n}\n'),
        (
            {"transfers[0].language": "fr"},
            b'{\n  "hello": "Bonjour",\n  "bye": "Au revoir"\n}\n',
        ),
        (
            {"transfers[0].language": "fr", "transfers[0].mode": "reviewed"},
            b'{\n  "hello": "Bonjour",\n  "bye": "Bye"\n}\n',
        ),
    ],
    ids=["source", "translation in default mode", "translation in reviewed mode"],
)
def test_a_download_serves_the_rendered_file_once(
    start: Any, changes: Dict[str, Any], expected: bytes
) -> None:
    stub = start(_download_state(changes))
    assert stub.fetch(GET_PATH) == (200, expected)
    state = stub.read()
    assert (state["tickets"][0]["used"], state["transfers"][0]["status"]) == (
        True,
        "done",
    )
    assert state["transfers"][0]["bytes"] == len(expected)
    assert state["transfers"][0]["sha256"] == hashlib.sha256(expected).hexdigest()
    code, body = stub.fetch(GET_PATH)
    assert (code, json.loads(body)["error"]["code"]) == (409, "ticket_used")


@pytest.mark.parametrize(
    "changes, path, status, code",
    [
        ({"tickets[0].expired": True}, GET_PATH, 410, "ticket_expired"),
        ({}, f"/transfers/download/{TICKET[::-1]}", 410, "ticket_expired"),
        ({}, f"/transfers/source/{TICKET}", 404, "not_found"),
    ],
    ids=["expired", "unknown ticket", "ticket of another kind"],
)
def test_a_download_ticket_that_is_not_good_serves_nothing(
    start: Any, changes: Dict[str, Any], path: str, status: int, code: str
) -> None:
    stub = start(_download_state(changes))
    before = stub.read()
    answered, body = stub.fetch(path)
    assert (answered, json.loads(body)["error"]["code"]) == (status, code)
    assert stub.read() == before


def test_a_head_request_gets_405_and_claims_nothing(start: Any) -> None:
    stub = start(_download_state())
    before = stub.read()
    command = [str(CURL), "-sS", "-I", "-o", os.devnull, "-w", "%{http_code}"]
    done = subprocess.run([*command, stub.url(GET_PATH)], capture_output=True)
    assert done.stdout == b"405"
    assert stub.read() == before


def test_a_download_over_the_limit_is_cut_off_and_uses_the_ticket_up(
    start: Any,
) -> None:
    stub = start(_download_state({"limits": {"download_bytes": 10}}))
    assert stub.fetch(GET_PATH) == (200, b'{\n  "hello')  # then the stream stops
    state = stub.read()
    transfer = state["transfers"][0]
    assert (state["tickets"][0]["used"], transfer["status"]) == (True, "failed")
    assert transfer["error"]["category"] == "size_limit"
    assert transfer.get("bytes") is None


def test_a_download_is_logged_as_the_transfer_pseudo_tool_without_its_bytes(
    start: Any,
) -> None:
    stub = start(_download_state())
    code, body = stub.fetch(GET_PATH)
    (line,) = stub.log_lines()
    assert (line["name"], line["pseudo"], line["arguments"]) == (
        "transfer",
        True,
        {"kind": "download"},
    )
    assert line["result"] == {"status": "done", "bytes": len(body)}
