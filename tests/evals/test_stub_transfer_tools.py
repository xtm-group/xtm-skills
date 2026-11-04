"""Tests for the upload tools of the stub server, over stdio."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlsplit

import pytest
from evals.fakes import txengine
from evals.stubs import server
from test_stub_server import ONE_PROJECT
from test_stub_transfer_http import TransferStub

from evals import stubstate, writes

SHA = hashlib.sha256(b"hello").hexdigest()
SOURCE = "upload_source"
TRANSLATION = "upload_translation"
STATUS = "get_transfer_status"
DOWNLOAD = "download_file"
LOCAL: Dict[str, Dict[str, Any]] = {
    SOURCE: {
        "resource": "en-json",
        "path": "locales/en.json",
        "bytes": 5,
        "sha256": SHA,
    },
    TRANSLATION: {
        "resource": "en-json",
        "language": "fr",
        "path": "locales/fr.json",
        "bytes": 5,
        "sha256": SHA,
    },
    DOWNLOAD: {"resource": "en-json", "path": "out/en.json"},
}
NEW: Dict[str, Any] = {
    "resource": "fr-json",
    "name": "French",
    "i18n_format": "KEYVALUEJSON",
}
PREVIEW_KEYS = {"status", "summary", "rejected", "confirmation_id", "expires_at"}
# curl's -w, as the command passes it: \n is curl's own escape.
READOUT = "-w '\\nHTTP %{http_code}\\n'"
ISSUED_FILE_KEYS = {"transfer_id", "resource", "path", "ticket_url", "command"}


def _state(changes: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    state: Dict[str, Any] = json.loads(ONE_PROJECT.read_text(encoding="utf-8"))
    for path, value in (changes or {}).items():
        state = stubstate.set_path(state, path, value)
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


def _call(stub: TransferStub, tool: str, **extra: Any) -> Tuple[bool, Any]:
    """The call's error flag and its JSON; `files` defaults to one local file."""
    arguments = {
        "organization": "eval-org",
        "project": "eval-project",
        "files": [LOCAL[tool]],
        **extra,
    }
    result = stub.call(tool, arguments)
    text = result["content"][0]["text"]
    return result["isError"], json.loads(text) if text.startswith(("{", "[")) else text


def _confirm(stub: TransferStub, tool: str, preview: Any, **extra: Any) -> Any:
    return _call(
        stub, tool, confirm=True, confirmation_id=preview["confirmation_id"], **extra
    )


def _issue(stub: TransferStub, tool: str, **extra: Any) -> Dict[str, Any]:
    """Preview, then confirm; the tickets the confirmed call returned."""
    preview = _call(stub, tool, **extra)[1]
    is_error, issued = _confirm(stub, tool, preview, **extra)
    assert not is_error, issued
    return dict(issued)


def _error(reply: Tuple[bool, Any]) -> Dict[str, Any]:
    is_error, body = reply
    assert is_error is True
    assert list(body) == ["error"]
    error: Dict[str, Any] = body["error"]
    return error


def test_a_source_preview_has_the_planned_keys(start: Any) -> None:
    stub = start()
    # A resource that exists shows its own format; a new one shows what was sent.
    files = [LOCAL[SOURCE], {**LOCAL[SOURCE], **NEW, "keep_translations": True}]
    is_error, preview = _call(stub, SOURCE, files=files)
    assert not is_error
    assert set(preview) == PREVIEW_KEYS | {"next_step"}
    assert preview["status"] == "confirmation_required"
    assert preview["confirmation_id"] == "cf-1"
    assert preview["rejected"] == []
    summary = preview["summary"]
    assert list(summary) == [
        "organization",
        "project",
        "files",
        "automatic_translation",
    ]
    assert summary["files"] == [
        {
            "resource": "en-json",
            "path": "locales/en.json",
            "i18n_format": "KEYVALUEJSON",
            "bytes": 5,
            "will_create": False,
            "replace_edited_strings": False,
            "keep_translations": False,
        },
        {
            "resource": "fr-json",
            "path": "locales/en.json",
            "i18n_format": "KEYVALUEJSON",
            "bytes": 5,
            "will_create": True,
            "replace_edited_strings": False,
            "keep_translations": True,
        },
    ]
    assert summary["automatic_translation"] == {
        "translation_memory_fillup": True,
        "machine_translation_fillup": False,
        "ai_fillup": None,
    }


def test_a_translation_preview_has_no_automatic_translation(start: Any) -> None:
    is_error, preview = _call(start(), TRANSLATION)
    assert not is_error
    assert list(preview["summary"]) == ["organization", "project", "files"]
    assert preview["summary"]["files"] == [
        {
            "resource": "en-json",
            "language": "fr",
            "path": "locales/fr.json",
            "i18n_format": "KEYVALUEJSON",
            "bytes": 5,
            "will_create": False,
        }
    ]


@pytest.mark.parametrize("tool", [SOURCE, TRANSLATION])
def test_a_preview_changes_the_state_only_by_its_confirmation(
    start: Any, tool: str
) -> None:
    stub = start()
    before = json.loads(stub.state.read_text(encoding="utf-8"))
    assert _call(stub, tool)[1]["status"] == "confirmation_required"
    after = json.loads(stub.state.read_text(encoding="utf-8"))
    entries = after.pop("confirmations")
    assert after == before
    assert [(e["id"], e["tool"], e["user"], e["created"]) for e in entries] == [
        ("cf-1", tool, "eval-user", None)
    ]


@pytest.mark.parametrize(
    "tool, arguments, nothing_to_upload",
    [
        (SOURCE, {"files": []}, False),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "bytes": 80_000_001}]}, True),
        (TRANSLATION, {"files": [{**LOCAL[TRANSLATION], "language": "ja"}]}, True),
    ],
    ids=["error", "nothing to upload", "only a rejected file"],
)
def test_a_call_that_previews_nothing_leaves_the_state_file_as_it_was(
    start: Any, tool: str, arguments: Dict[str, Any], nothing_to_upload: bool
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    reply = _call(stub, tool, **arguments)
    if nothing_to_upload:
        assert reply[1]["status"] == "nothing_to_upload"
    else:
        _error(reply)
    assert stub.state.read_bytes() == before


@pytest.mark.parametrize(
    "tool, change, category, field",
    [
        (SOURCE, {"bytes": 80_000_001}, "size_limit", None),
        (SOURCE, {"i18n_format": "PO"}, "validation", "i18n_format"),
        (SOURCE, {**NEW, "name": " "}, "validation", "name"),
        (SOURCE, {**NEW, "i18n_format": None}, "validation", "i18n_format"),
        (SOURCE, {**NEW, "resource": "fr po"}, "validation", "resource"),
        (SOURCE, {**NEW, "i18n_format": "KEY_VALUE_JSON"}, "validation", "i18n_format"),
        (TRANSLATION, {"bytes": 80_000_001}, "size_limit", None),
        (TRANSLATION, {"resource": "other"}, "not_found", "resource"),
        (TRANSLATION, {"language": "ja"}, "validation", "language"),
        (TRANSLATION, {"i18n_format": "PO"}, "validation", "i18n_format"),
    ],
    ids=[
        "source over the limit",
        "source format differs",
        "new resource without a name",
        "new resource without a format",
        "new resource with a bad slug",
        "new resource with an unknown format",
        "translation over the limit",
        "translation of an unknown resource",
        "translation in a language that is not a target",
        "translation format differs",
    ],
)
def test_a_bad_file_is_rejected_while_the_others_go_on(
    start: Any, tool: str, change: Dict[str, Any], category: str, field: Optional[str]
) -> None:
    good = (
        {**LOCAL[tool], **NEW, "resource": "good-json", "path": "locales/good.json"}
        if tool == SOURCE
        else {**LOCAL[tool], "language": "de", "path": "locales/de.json"}
    )
    bad = {**LOCAL[tool], "path": "locales/bad.json", **change}
    bad = {key: value for key, value in bad.items() if value is not None}
    is_error, preview = _call(start(), tool, files=[bad, good])
    assert not is_error
    assert [f["path"] for f in preview["summary"]["files"]] == [good["path"]]
    assert [(r["resource"], r["path"]) for r in preview["rejected"]] == [
        (bad["resource"], bad["path"])
    ]
    error = preview["rejected"][0]["error"]
    assert (error["category"], error["field"], error["operation"]) == (
        category,
        field,
        tool,
    )
    if category == "size_limit":
        assert error["value"] == 80_000_001
        assert "80000000" in error["message"]
    if change.get("i18n_format") == "KEY_VALUE_JSON":
        assert error["suggestions"] == ["KEYVALUEJSON"]


def test_a_format_matches_an_existing_resource_ignoring_case(start: Any) -> None:
    files = [{**LOCAL[SOURCE], "i18n_format": "keyvaluejson"}]
    preview = _call(start(), SOURCE, files=files)[1]
    assert preview["status"] == "confirmation_required"
    assert preview["rejected"] == []


def test_a_file_in_a_format_the_route_cannot_apply_is_unstubbed(start: Any) -> None:
    stub = start()
    before = stub.state.read_bytes()
    files = [{**LOCAL[SOURCE], **NEW, "i18n_format": "PO"}]
    is_error, text = _call(stub, SOURCE, files=files)
    assert is_error is True and "only KEYVALUEJSON files, not PO" in text
    assert stub.log_lines()[-1]["outcome"] == "unstubbed"
    assert stub.state.read_bytes() == before


def test_every_file_of_a_native_project_is_rejected(start: Any) -> None:
    stub = start({"organizations[0].projects[0].type": "native"})
    before = stub.state.read_bytes()
    files = [LOCAL[SOURCE], {**LOCAL[SOURCE], "resource": "other"}]
    is_error, preview = _call(stub, SOURCE, files=files)
    assert not is_error
    assert preview["status"] == "nothing_to_upload"
    assert "confirmation_id" not in preview
    assert preview["summary"]["files"] == []
    errors = [r["error"] for r in preview["rejected"]]
    assert [(e["category"], e["field"]) for e in errors] == [
        ("validation", "project")
    ] * 2
    assert "Native CLI" in errors[0]["next_step"]
    assert stub.state.read_bytes() == before


def _many(count: int) -> List[Dict[str, Any]]:
    return [{**LOCAL[SOURCE], "resource": f"r{n}"} for n in range(count)]


@pytest.mark.parametrize(
    "tool, arguments, field",
    [
        (SOURCE, {"files": []}, "files"),
        (SOURCE, {"files": _many(26)}, "files"),
        (SOURCE, {"files": [LOCAL[SOURCE]] * 2}, "files"),
        (TRANSLATION, {"files": [LOCAL[TRANSLATION]] * 2}, "files"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": ""}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": "/etc/en.json"}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": "C:\\en.json"}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": "a/../en.json"}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": "-"}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": "~/en.json"}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": "$HOME/en.json"}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "path": "en\n.json"}]}, "path"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "resource": "en\x7f"}]}, "resource"),
        (
            SOURCE,
            {"files": [{**LOCAL[SOURCE], "path": "a%b.json"}], "shell": "powershell"},
            "path",
        ),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "sha256": SHA[:-1]}]}, "sha256"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "bytes": "5"}]}, "bytes"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "bytes": True}]}, "bytes"),
        (SOURCE, {"files": [{**LOCAL[SOURCE], "bytes": -1}]}, "bytes"),
        (
            SOURCE,
            {"files": [{**LOCAL[SOURCE], "keep_translations": "yes"}]},
            "keep_translations",
        ),
        (
            TRANSLATION,
            {"files": [{**LOCAL[TRANSLATION], "language": None}]},
            "language",
        ),
        (SOURCE, {"shell": "cmd"}, "shell"),
        (SOURCE, {"confirmation_id": "cf-1"}, "confirm"),
        (SOURCE, {"organization": "nowhere"}, "organization"),
        (SOURCE, {"project": "nothing"}, "project"),
    ],
    ids=[
        "no files",
        "26 files",
        "a resource twice",
        "a resource and language twice",
        "empty path",
        "absolute path",
        "drive path",
        "path with ..",
        "path that is stdin",
        "path with ~",
        "path with $",
        "path with a control character",
        "resource with a control character",
        "path with % for PowerShell",
        "short sha256",
        "bytes as text",
        "bytes as a boolean",
        "negative bytes",
        "option as text",
        "translation without language",
        "unknown shell",
        "confirmation_id without confirm",
        "unknown organization",
        "unknown project",
    ],
)
def test_a_bad_call_is_an_error_naming_its_field(
    start: Any, tool: str, arguments: Dict[str, Any], field: str
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    error = _error(_call(stub, tool, **arguments))
    assert (error["category"], error["field"], error["operation"]) == (
        "not_found" if field in ("organization", "project") else "validation",
        field,
        tool,
    )
    assert stub.state.read_bytes() == before


def test_a_jwt_caller_cannot_upload(start: Any) -> None:
    stub = start({"connection.auth": "jwt"})
    before = stub.state.read_bytes()
    error = _error(_call(stub, SOURCE))
    assert (error["category"], error["retryable"]) == ("authentication", False)
    assert stub.state.read_bytes() == before


def test_a_sha256_in_capitals_fits_the_confirmation_of_its_lowercase(
    start: Any,
) -> None:
    stub = start()
    preview = _call(stub, SOURCE, files=[{**LOCAL[SOURCE], "sha256": SHA.upper()}])[1]
    assert _confirm(stub, SOURCE, preview)[1]["status"] == "tickets_issued"
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert state["tickets"][0]["sha256"] == SHA


def test_every_list_argument_takes_1_to_25_items() -> None:
    registry = server.default_registry()
    for tool, field in [
        (SOURCE, "files"),
        (TRANSLATION, "files"),
        (DOWNLOAD, "files"),
        (STATUS, "transfer_ids"),
    ]:
        found = registry.get(tool)
        assert found is not None
        schema = found.input_schema["properties"][field]
        assert (schema["minItems"], schema["maxItems"]) == (1, 25)


def _clock() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _at(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


@pytest.mark.parametrize("tool", [SOURCE, TRANSLATION])
def test_a_confirmed_call_returns_a_ticket_and_command_per_file(
    start: Any, tool: str
) -> None:
    stub = start()
    kind = "source" if tool == SOURCE else "translation"
    started = _clock()
    issued = _issue(stub, tool)
    finished = _clock()
    assert list(issued) == ["status", "files", "rejected", "next_step"]
    assert issued["status"] == "tickets_issued"
    assert issued["rejected"] == []
    (entry,) = issued["files"]
    language = {"language"} if tool == TRANSLATION else set()
    assert set(entry) == ISSUED_FILE_KEYS | language | {"expires_at"}
    path = LOCAL[tool]["path"]
    url = entry["ticket_url"]
    assert re.fullmatch(
        rf"http://127\.0\.0\.1:{stub.port}/transfers/{kind}/[A-Za-z0-9_-]{{43}}", url
    )
    assert entry["command"] == f"curl -g -sS -T {path} {READOUT} '{url}'"
    ten = timedelta(minutes=10)
    assert started + ten <= _at(entry["expires_at"]) <= finished + ten


@pytest.mark.parametrize(
    "shell, auth, path, command",
    [
        (
            "posix",
            "oauth",
            "my 'file'.json",
            "curl -g -sS -T 'my '\"'\"'file'\"'\"'.json' {readout} '{url}'",
        ),
        (
            "posix",
            "api_token",
            "en.json",
            'curl -g -sS -H "Authorization: Bearer $TX_TOKEN"'
            " -T en.json {readout} '{url}'",
        ),
        (
            "powershell",
            "oauth",
            'my "file".json',
            "curl.exe -g -sS -T 'my \\\"file\\\".json' {readout} '{url}'",
        ),
        (
            "powershell",
            "api_token",
            "it\u2019s.json",
            'curl.exe -g -sS -H "Authorization: Bearer $env:TX_TOKEN"'
            " -T 'it\u2019\u2019s.json' {readout} '{url}'",
        ),
    ],
)
def test_the_command_follows_the_shell_and_the_credential(
    start: Any, shell: str, auth: str, path: str, command: str
) -> None:
    stub = start({"connection.auth": auth})
    files = [{**LOCAL[SOURCE], "path": path}]
    (entry,) = _issue(stub, SOURCE, files=files, shell=shell)["files"]
    url = entry["ticket_url"]
    assert entry["command"] == command.format(readout=READOUT, url=url)


def test_a_confirmed_call_writes_the_resource_transfer_and_ticket(start: Any) -> None:
    stub = start({"transfers": [], "tickets": []})
    files = [LOCAL[SOURCE], {**LOCAL[SOURCE], **NEW, "replace_edited_strings": True}]
    issued = _issue(stub, SOURCE, files=files)["files"]
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert stubstate.validate(state) == []
    resources = state["organizations"][0]["projects"][0]["resources"]
    assert [(r["slug"], r["name"], r["i18n_format"]) for r in resources] == [
        ("en-json", "en.json", "KEYVALUEJSON"),
        ("fr-json", "French", "KEYVALUEJSON"),
    ]
    assert resources[1]["strings"] == []
    assert [t["resource"] for t in state["transfers"]] == ["en-json", "fr-json"]
    for entry, transfer, ticket in zip(issued, state["transfers"], state["tickets"]):
        assert transfer == {
            "transfer_id": entry["transfer_id"],
            "kind": "source",
            "caller": "eval-user",
            "plugin_version": None,
            "organization": "eval-org",
            "project": "eval-project",
            "resource": entry["resource"],
            "language": None,
            "mode": None,
            "path": "locales/en.json",
            "bytes": 5,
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
            "kind": "source",
            "transfer_id": entry["transfer_id"],
            "used": False,
            "expired": False,
            "bytes": 5,
            "sha256": SHA,
            "options": {
                "replace_edited_strings": entry["resource"] == "fr-json",
                "keep_translations": False,
            },
        }
    assert state["confirmations"][0]["created"] == [e["transfer_id"] for e in issued]


def test_a_translation_confirmed_call_creates_no_resource(start: Any) -> None:
    stub = start()
    before = _state()["organizations"]
    _issue(stub, TRANSLATION)
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert state["organizations"] == before
    assert (state["transfers"][0]["kind"], state["transfers"][0]["language"]) == (
        "translation",
        "fr",
    )
    assert "options" not in state["tickets"][0]


def test_a_ticket_url_is_logged_as_an_upload_capability(start: Any) -> None:
    stub = start()
    (entry,) = _issue(stub, SOURCE)["files"]
    preview, confirmed = stub.log_lines()
    assert "capabilities" not in preview
    assert confirmed["capabilities"] == [{"url": entry["ticket_url"], "upload": True}]


def test_changed_arguments_are_rejected_and_the_confirmation_stays_usable(
    start: Any,
) -> None:
    stub = start()
    preview = _call(stub, SOURCE)[1]
    before = stub.state.read_bytes()
    changed = [{**LOCAL[SOURCE], "bytes": 6}]
    error = _error(_confirm(stub, SOURCE, preview, files=changed))
    assert (error["category"], error["field"]) == ("validation", "confirmation_id")
    assert stub.state.read_bytes() == before
    assert _confirm(stub, SOURCE, preview)[1]["status"] == "tickets_issued"


def test_the_order_of_the_files_does_not_matter_to_the_confirmation(
    start: Any,
) -> None:
    stub = start()
    files = [LOCAL[SOURCE], {**LOCAL[SOURCE], **NEW}]
    preview = _call(stub, SOURCE, files=files)[1]
    reply = _confirm(stub, SOURCE, preview, files=files[::-1])
    assert [f["resource"] for f in reply[1]["files"]] == ["en-json", "fr-json"]


def test_a_second_confirmed_call_with_one_confirmation_issues_nothing(
    start: Any,
) -> None:
    stub = start()
    preview = _call(stub, SOURCE)[1]
    assert not _confirm(stub, SOURCE, preview)[0]
    before = stub.state.read_bytes()
    error = _error(_confirm(stub, SOURCE, preview))
    assert (error["category"], error["field"]) == ("validation", "confirmation_id")
    assert stub.state.read_bytes() == before


def test_sending_a_file_again_is_a_new_ticket(start: Any) -> None:
    stub = start()
    first = _issue(stub, SOURCE)["files"][0]
    second = _issue(stub, SOURCE)["files"][0]
    assert first["ticket_url"] != second["ticket_url"]
    assert first["transfer_id"] != second["transfer_id"]
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert [t["used"] for t in state["tickets"]] == [False, False]


def test_a_confirmed_call_with_no_file_left_issues_nothing_and_is_not_spent(
    start: Any,
) -> None:
    stub = start()
    preview = _call(stub, SOURCE)[1]
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    state["limits"] = {"upload_bytes": 4}  # the file no longer fits
    stub.state.write_text(json.dumps(state), encoding="utf-8")
    is_error, reply = _confirm(stub, SOURCE, preview)
    assert not is_error
    assert (reply["status"], reply["files"]) == ("tickets_issued", [])
    assert reply["rejected"][0]["error"]["category"] == "size_limit"
    after = json.loads(stub.state.read_text(encoding="utf-8"))
    assert "tickets" not in after
    assert after["confirmations"][0]["created"] is None


def test_the_upload_tools_are_gated_writes_and_the_status_tool_is_a_read() -> None:
    tools = writes.write_tools()
    assert (tools[SOURCE], tools[TRANSLATION]) == (True, True)
    assert STATUS not in tools
    assert DOWNLOAD not in tools


# get_transfer_status

RESOURCE = "organizations[0].projects[0].resources[0]"
LONG_AGO = "2026-10-01T00:10:00Z"
ADDS_BYE = b'{"hello": "Hello", "bye": "Bye"}\n'
SALUT = b'{"hello": "Salut"}\n'


def _send(stub: TransferStub, tool: str, body: bytes, **file: Any) -> Tuple[Any, Any]:
    """Get a ticket for `body` from the tool and send it with curl; the ticket's
    entry and what curl printed."""
    declared = {
        **LOCAL[tool],
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        **file,
    }
    entry = _issue(stub, tool, files=[declared])["files"][0]
    code, printed = stub.curl(body, path=urlsplit(entry["ticket_url"]).path)
    assert code in (200, 202), printed
    return entry, printed


SH = shutil.which("sh")
POSIX = pytest.mark.skipif(os.name == "nt" or SH is None, reason="runs sh")


def _run(stub: TransferStub, command: str) -> "subprocess.CompletedProcess[bytes]":
    """Run a returned POSIX command as the skill does, from the stub's folder."""
    return subprocess.run(
        [str(SH), "-c", command], cwd=stub.tmp_path, capture_output=True, timeout=30
    )


@POSIX
def test_the_posix_upload_command_prints_the_result_then_the_status(
    start: Any,
) -> None:
    stub = start()
    local = stub.tmp_path / LOCAL[SOURCE]["path"]
    local.parent.mkdir()
    local.write_bytes(ADDS_BYE)
    sha = hashlib.sha256(ADDS_BYE).hexdigest()
    files = [{**LOCAL[SOURCE], "bytes": len(ADDS_BYE), "sha256": sha}]
    (entry,) = _issue(stub, SOURCE, files=files)["files"]
    done = _run(stub, entry["command"])
    printed, status, end = done.stdout.rsplit(b"\n", 2)
    assert (done.returncode, status, end) == (0, b"HTTP 200", b"")
    assert json.loads(printed)["status"] == "done"


@POSIX
def test_the_posix_download_command_writes_its_target_only_from_a_whole_200(
    start: Any,
) -> None:
    stub = start()
    out = stub.tmp_path / "out"
    (entry,) = _tickets(stub)["files"]
    assert _run(stub, entry["command"]).returncode == 0
    fetched = (out / "en.json").read_bytes()
    again = _run(stub, entry["command"])  # the ticket is used
    status, _, printed = again.stdout.partition(b"\n")
    assert (again.returncode != 0, status) == (True, b"HTTP 409")
    assert json.loads(printed)["error"]["code"] == "ticket_used"
    assert (out / "en.json").read_bytes() == fetched
    _patch(stub, {"limits": {"download_bytes": 10}})
    files = [{**LOCAL[DOWNLOAD], "path": "out/cut.json"}]
    (cut,) = _tickets(stub, files=files)["files"]
    stopped = _run(stub, cut["command"])  # the stream stops at the limit
    assert (stopped.returncode != 0, stopped.stdout) == (True, b"")
    assert sorted(path.name for path in out.iterdir()) == ["en.json"]


def _patch(stub: TransferStub, changes: Dict[str, Any]) -> None:
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    for path, value in changes.items():
        state = stubstate.set_path(state, path, value)
    stub.state.write_text(json.dumps(state), encoding="utf-8")


def _status(stub: TransferStub, ids: List[str]) -> Tuple[bool, Any]:
    result = stub.call(STATUS, {"transfer_ids": ids})
    return result["isError"], json.loads(result["content"][0]["text"])


def _files(stub: TransferStub, *ids: str) -> List[Dict[str, Any]]:
    is_error, reply = _status(stub, list(ids))
    assert not is_error and list(reply) == ["files"]
    files: List[Dict[str, Any]] = reply["files"]
    return files


def test_a_file_not_sent_yet_is_awaiting_bytes_until_its_ticket_expires(
    start: Any,
) -> None:
    stub = start()
    entry = _issue(stub, SOURCE)["files"][0]
    assert _files(stub, entry["transfer_id"]) == [
        {
            "transfer_id": entry["transfer_id"],
            "resource": "en-json",
            "status": "awaiting_bytes",
            "expires_at": entry["expires_at"],
        }
    ]


@pytest.mark.parametrize(
    "tool, body, counts, language",
    [
        (
            SOURCE,
            ADDS_BYE,
            {"created": 1, "updated": 0, "deleted": 0, "skipped": 0},
            {},
        ),
        (TRANSLATION, SALUT, {"created": 0, "updated": 0}, {"language": "fr"}),
    ],
    ids=["source counts", "translation counts leave a reviewed text"],
)
def test_a_sent_file_is_done_with_the_counts_the_route_printed(
    start: Any, tool: str, body: bytes, counts: Dict[str, int], language: Any
) -> None:
    stub = start()
    entry, printed = _send(stub, tool, body)
    assert printed["counts"] == counts
    assert _files(stub, entry["transfer_id"]) == [
        {
            "transfer_id": entry["transfer_id"],
            "resource": "en-json",
            **language,
            "status": "done",
            "counts": counts,
        }
    ]


def test_a_file_that_failed_to_parse_has_its_lines_and_error(start: Any) -> None:
    stub = start()
    entry, printed = _send(stub, SOURCE, b'{\n  "a" "x"\n}\n')
    (status,) = _files(stub, entry["transfer_id"])
    assert set(status) == {
        "transfer_id",
        "resource",
        "status",
        "parse_errors",
        "error",
    }
    assert status["status"] == "failed"
    assert (status["parse_errors"], status["error"]) == (
        printed["parse_errors"],
        printed["error"],
    )


def test_a_processing_upload_reaches_its_result_on_the_next_read(start: Any) -> None:
    stub = start({f"{RESOURCE}.stub_upload": {"status": "processing"}})
    entry, printed = _send(stub, SOURCE, ADDS_BYE)
    assert printed["status"] == "processing"
    done = [
        {
            "transfer_id": entry["transfer_id"],
            "resource": "en-json",
            "status": "done",
            "counts": {"created": 1, "updated": 0, "deleted": 0, "skipped": 0},
        }
    ]
    assert _files(stub, entry["transfer_id"]) == done
    assert _files(stub, entry["transfer_id"]) == done
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert state["transfers"][0]["status"] == "done"


@pytest.mark.parametrize(
    "changes, status, code",
    [
        ({"transfers[0].expires_at": LONG_AGO}, "failed", "ticket_expired"),
        ({"tickets[0].expired": True}, "failed", "ticket_expired"),
        (
            {"transfers[0].expires_at": LONG_AGO, "tickets[0].used": True},
            "processing",
            None,
        ),
    ],
    ids=["never claimed", "ticket marked expired", "claimed, bytes not ended"],
)
def test_an_upload_past_its_expiry_fails_only_when_no_bytes_were_claimed(
    start: Any, changes: Dict[str, Any], status: str, code: Optional[str]
) -> None:
    stub = start()
    entry = _issue(stub, SOURCE)["files"][0]
    _patch(stub, changes)
    (reply,) = _files(stub, entry["transfer_id"])
    assert (reply["status"], "expires_at" in reply) == (status, False)
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    stored = state["transfers"][0]
    if code is None:
        assert (stored["status"], "error" in reply) == ("awaiting_bytes", False)
    else:
        assert reply["error"]["code"] == code
        assert reply["error"]["retryable"] is True
        # the ticket is expired too, so the upload route refuses it
        assert (stored["status"], state["tickets"][0]["expired"]) == ("failed", True)


def test_an_unknown_or_foreign_id_is_only_not_found(start: Any) -> None:
    stub = start()
    mine = _issue(stub, SOURCE)["files"][0]["transfer_id"]
    theirs = _issue(stub, SOURCE)["files"][0]["transfer_id"]
    _patch(stub, {"transfers[1].caller": "someone-else"})
    files = _files(stub, theirs, mine, "tr_nothing")
    assert [f["transfer_id"] for f in files] == [theirs, mine, "tr_nothing"]
    assert files[1]["status"] == "awaiting_bytes"
    for lost in (files[0], files[2]):
        assert set(lost) == {"transfer_id", "error"}
        assert lost["error"]["code"] == "not_found"
    assert files[0]["error"] == files[2]["error"]


@pytest.mark.parametrize("ids", [[], ["tr_x"] * 26], ids=["no ids", "26 ids"])
def test_the_status_of_no_ids_or_too_many_is_an_error_naming_the_field(
    start: Any, ids: List[str]
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    is_error, reply = _status(stub, ids)
    assert is_error is True
    assert (reply["error"]["category"], reply["error"]["field"]) == (
        "validation",
        "transfer_ids",
    )
    assert stub.state.read_bytes() == before


def test_sending_a_file_again_applies_nothing_new(start: Any) -> None:
    stub = start()
    _, first = _send(stub, SOURCE, ADDS_BYE)
    after = json.loads(stub.state.read_text(encoding="utf-8"))["organizations"]
    _, second = _send(stub, SOURCE, ADDS_BYE)
    assert second["counts"] == {"created": 0, "updated": 0, "deleted": 0, "skipped": 0}
    assert second["transfer_id"] != first["transfer_id"]
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert state["organizations"] == after


# download_file

FR = {"resource": "en-json", "language": "fr", "path": "out/fr.json"}
DOWNLOAD_FILE_KEYS = {"transfer_id", "resource", "path", "status"}
READY_KEYS = DOWNLOAD_FILE_KEYS | {"ticket_url", "command", "expires_at"}


def _resource(stub: TransferStub) -> Dict[str, Any]:
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    resource: Dict[str, Any] = state["organizations"][0]["projects"][0]["resources"][0]
    return resource


def _tickets(stub: TransferStub, **extra: Any) -> Dict[str, Any]:
    is_error, issued = _call(stub, DOWNLOAD, **extra)
    assert not is_error, issued
    return dict(issued)


POSIX_FETCH = (
    "tx_http=$(curl -g -sS --create-dirs -o {part} -w '%{{http_code}}' '{url}'); "
    'case "$?:$tx_http" in 0:200) mv -f -- {part} {target};; '
    "0:*) printf 'HTTP %s\\n' \"$tx_http\"; cat -- {part}; rm -f -- {part}; false;; "
    "*) rm -f -- {part}; false;; esac"
)


def test_a_download_call_returns_a_ticket_and_command_per_file(start: Any) -> None:
    stub = start()
    started = _clock()
    absolute = {**FR, "path": "/tmp/out/fr.json"}
    issued = _tickets(stub, files=[LOCAL[DOWNLOAD], absolute])
    finished = _clock()
    assert list(issued) == ["files", "rejected", "next_step"]
    assert issued["rejected"] == []
    source, translation = issued["files"]
    assert set(source) == READY_KEYS
    assert set(translation) == READY_KEYS | {"language", "mode"}
    assert (source["status"], translation["mode"]) == ("ready", "default")
    for entry in (source, translation):
        url = entry["ticket_url"]
        assert re.fullmatch(
            rf"http://127\.0\.0\.1:{stub.port}/transfers/download/[A-Za-z0-9_-]{{43}}",
            url,
        )
        target = entry["path"]
        assert entry["command"] == POSIX_FETCH.format(
            part=f"{target}.part", target=target, url=url
        )
        ten = timedelta(minutes=10)
        assert started + ten <= _at(entry["expires_at"]) <= finished + ten


@pytest.mark.parametrize(
    "shell, path, command",
    [
        (
            "posix",
            "out/a b.json",
            POSIX_FETCH.format(
                part="'out/a b.json.part'", target="'out/a b.json'", url="{url}"
            ),
        ),
        (
            "powershell",
            "out/it's.json",
            "$tx_http = curl.exe -g -sS --create-dirs -o 'out/it''s.json.part' "
            "-w '%{http_code}' '{url}'; "
            "if ($LASTEXITCODE -eq 0 -and $tx_http -eq '200') "
            "{ Move-Item -Force -LiteralPath 'out/it''s.json.part' "
            "-Destination 'out/it''s.json' } "
            'elseif ($LASTEXITCODE -eq 0) { "HTTP $tx_http"; '
            "Get-Content -LiteralPath 'out/it''s.json.part'; "
            "Remove-Item -LiteralPath 'out/it''s.json.part' } "
            "else { Remove-Item -ErrorAction Ignore -LiteralPath 'out/it''s.json.part' }",
        ),
    ],
    ids=["posix", "powershell"],
)
def test_a_download_command_follows_the_shell_and_sends_no_credential(
    start: Any, shell: str, path: str, command: str
) -> None:
    stub = start({"connection.auth": "api_token"})
    files = [{**LOCAL[DOWNLOAD], "path": path}]
    (entry,) = _tickets(stub, files=files, shell=shell)["files"]
    assert entry["command"] == command.replace("{url}", entry["ticket_url"])


def test_one_file_asked_in_both_modes_gives_two_tickets(start: Any) -> None:
    stub = start()
    files = [FR, {**FR, "mode": "reviewed", "path": "out/fr-reviewed.json"}]
    first, second = _tickets(stub, files=files)["files"]
    assert (first["mode"], second["mode"]) == ("default", "reviewed")
    assert first["transfer_id"] != second["transfer_id"]
    assert first["ticket_url"] != second["ticket_url"]


def test_a_download_call_writes_a_transfer_and_a_ticket_per_file(start: Any) -> None:
    stub = start({"transfers": [], "tickets": []})
    before = stub.state.read_text(encoding="utf-8")
    entries = _tickets(stub, files=[LOCAL[DOWNLOAD], FR])["files"]
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert stubstate.validate(state) == []
    assert state["organizations"] == json.loads(before)["organizations"]
    for entry, transfer, ticket in zip(entries, state["transfers"], state["tickets"]):
        assert transfer == {
            "transfer_id": entry["transfer_id"],
            "kind": "download",
            "caller": "eval-user",
            "plugin_version": None,
            "organization": "eval-org",
            "project": "eval-project",
            "resource": "en-json",
            "language": entry.get("language"),
            "mode": entry.get("mode"),
            "path": entry["path"],
            "bytes": None,
            "sha256": None,
            "status": "ready",
            "api_id": None,
            "result": None,
            "error": None,
            "created_at": transfer["created_at"],
            "expires_at": entry["expires_at"],
            "shell": "posix",
        }
        assert ticket == {
            "ticket_id": entry["ticket_url"].rsplit("/", 1)[1],
            "kind": "download",
            "transfer_id": entry["transfer_id"],
            "used": False,
            "expired": False,
        }


def test_a_download_ticket_url_is_not_an_upload_capability(start: Any) -> None:
    stub = start()
    (entry,) = _tickets(stub)["files"]
    (line,) = stub.log_lines()
    assert line["capabilities"] == [{"url": entry["ticket_url"], "upload": False}]


def test_a_file_that_cannot_be_downloaded_is_rejected_while_the_others_go_on(
    start: Any,
) -> None:
    stub = start()
    files = [
        LOCAL[DOWNLOAD],
        {**LOCAL[DOWNLOAD], "resource": "nothing", "path": "out/nothing.json"},
        {**FR, "language": "ja"},
    ]
    issued = _tickets(stub, files=files)
    assert [f["resource"] for f in issued["files"]] == ["en-json"]
    assert [set(r) for r in issued["rejected"]] == [
        {"resource", "language", "path", "error"},
        {"resource", "path", "error"},
    ]
    errors = [r["error"] for r in issued["rejected"]]
    assert [(e["category"], e["field"], e["operation"]) for e in errors] == [
        ("validation", "language", DOWNLOAD),
        ("not_found", "resource", DOWNLOAD),
    ]
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert len(state["transfers"]) == len(state["tickets"]) == 1


def test_every_file_of_a_native_project_is_rejected_on_a_download(start: Any) -> None:
    stub = start({"organizations[0].projects[0].type": "native"})
    issued = _tickets(stub, files=[LOCAL[DOWNLOAD], FR])
    assert issued["files"] == []
    errors = [r["error"] for r in issued["rejected"]]
    assert [(e["category"], e["field"]) for e in errors] == [
        ("validation", "project")
    ] * 2
    assert "Native CLI" in errors[0]["next_step"]
    assert "transfers" not in json.loads(stub.state.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "arguments, field",
    [
        ({"files": []}, "files"),
        ({"files": [LOCAL[DOWNLOAD]] * 2}, "files"),
        ({"files": [FR, {**FR, "mode": "default"}]}, "files"),
        ({"files": [{**LOCAL[DOWNLOAD], "mode": "reviewed"}]}, "mode"),
        ({"files": [{**FR, "mode": "proofread"}]}, "mode"),
        ({"files": [{**FR, "mode": 1}]}, "mode"),
        ({"files": [{**FR, "path": "a/../fr.json"}]}, "path"),
        ({"files": [{**FR, "path": " "}]}, "path"),
        ({"files": [LOCAL[DOWNLOAD], {**FR, "path": "OUT/EN.json"}]}, "path"),
        ({"files": [{"resource": "en-json"}]}, "path"),
        ({"files": [FR], "shell": "cmd"}, "shell"),
        ({"files": [{**FR, "path": "a|b.json"}], "shell": "powershell"}, "path"),
        ({"organization": "nowhere"}, "organization"),
        ({"project": "nothing"}, "project"),
    ],
    ids=[
        "no files",
        "a source file twice",
        "a pair twice, once with its default mode",
        "a mode on a source file",
        "a mode that is not offered",
        "a mode that is not text",
        "path with ..",
        "blank path",
        "two files to one path",
        "no path",
        "unknown shell",
        "path with | for PowerShell",
        "unknown organization",
        "unknown project",
    ],
)
def test_a_bad_download_call_is_an_error_naming_its_field(
    start: Any, arguments: Dict[str, Any], field: str
) -> None:
    stub = start()
    before = stub.state.read_bytes()
    error = _error(_call(stub, DOWNLOAD, **arguments))
    assert (error["category"], error["field"], error["operation"]) == (
        "not_found" if field in ("organization", "project") else "validation",
        field,
        DOWNLOAD,
    )
    assert stub.state.read_bytes() == before


@pytest.mark.parametrize(
    "file",
    [
        LOCAL[DOWNLOAD],
        FR,
        {**FR, "mode": "reviewed"},
        {**FR, "language": "de"},
    ],
    ids=["source", "default mode", "reviewed mode", "language without translations"],
)
def test_a_fetched_download_is_done_with_the_size_and_hash_of_the_rendered_file(
    start: Any, file: Dict[str, Any]
) -> None:
    stub = start()
    (entry,) = _tickets(stub, files=[file])["files"]
    code, body = stub.fetch(urlsplit(entry["ticket_url"]).path)
    rendered = txengine.render(
        _resource(stub), file.get("language"), file.get("mode", "default")
    )
    assert (code, body) == (200, rendered)
    assert _files(stub, entry["transfer_id"]) == [
        {
            "transfer_id": entry["transfer_id"],
            "resource": "en-json",
            **{k: entry[k] for k in ("language", "mode") if k in entry},
            "status": "done",
            "bytes": len(rendered),
            "sha256": hashlib.sha256(rendered).hexdigest(),
        }
    ]


@pytest.mark.parametrize(
    "lapse", [{}, {"transfers[0].expires_at": LONG_AGO}], ids=["good", "lapsed"]
)
def test_a_download_not_fetched_yet_shows_its_ticket_or_a_new_one(
    start: Any, lapse: Dict[str, Any]
) -> None:
    stub = start()
    (entry,) = _tickets(stub, files=[FR])["files"]
    _patch(stub, lapse)
    (status,) = _files(stub, entry["transfer_id"])
    shown = {key: status.pop(key) for key in ("ticket_url", "command", "expires_at")}
    assert status == {
        "transfer_id": entry["transfer_id"],
        "resource": "en-json",
        "language": "fr",
        "mode": "default",
        "status": "ready",
    }
    url = entry["ticket_url"]
    assert (shown["ticket_url"] == url) is not lapse
    assert shown["command"] == entry["command"].replace(url, shown["ticket_url"])
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert [t["expired"] for t in state["tickets"]] == (
        [True, False] if lapse else [False]
    )
    assert stub.fetch(urlsplit(shown["ticket_url"]).path)[0] == 200


def test_a_download_still_exporting_gets_its_command_from_the_status_tool(
    start: Any,
) -> None:
    stub = start({f"{RESOURCE}.stub_download": {"status": "processing"}})
    (entry,) = _tickets(stub, files=[FR])["files"]
    assert entry == {
        "transfer_id": entry["transfer_id"],
        **FR,
        "mode": "default",
        "status": "processing",
    }
    (status,) = _files(stub, entry["transfer_id"])
    assert status["status"] == "ready"
    assert stub.fetch(urlsplit(status["ticket_url"]).path)[0] == 200


def test_a_download_over_the_limit_is_failed_with_size_limit(start: Any) -> None:
    stub = start({"limits": {"download_bytes": 10}})
    (entry,) = _tickets(stub)["files"]
    stub.fetch(urlsplit(entry["ticket_url"]).path)
    (status,) = _files(stub, entry["transfer_id"])
    assert set(status) == {"transfer_id", "resource", "status", "error"}
    assert (status["status"], status["error"]["category"]) == ("failed", "size_limit")
