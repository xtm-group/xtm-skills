"""Tests for the stub MCP server and its tool registry."""

from __future__ import annotations

import http.client
import io
import json
import socket
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
from evals.stubs import errors, local_http, registry, server, transifex_read

from evals import stubstate, workspace

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "tools" / "evals" / "stubs" / "server.py"
TOOLS_JSON = ROOT / "tools" / "evals" / "stubs" / "tools.json"
EMPTY = ROOT / "evals" / "stub-states" / "empty.json"
ONE_PROJECT = ROOT / "tests" / "fixtures" / "evals" / "stub-states" / "one-project.json"

MIRRORED = [
    "get_organizations",
    "get_projects",
    "get_project",
    "get_resources",
    "get_resource",
    "get_languages",
    "get_strings",
    "get_tasks",
    "get_task",
    "get_task_subtasks",
    "create_task",
    "edit_task",
    "set_my_task_assignment",
    "get_organization_overview",
    "get_project_overview",
    "get_project_language_stats",
    "get_resource_language_stats",
    "get_tqi_distribution",
    "get_post_edit_outcomes",
]

HANDLED = [
    "get_organizations",
    "get_projects",
    "get_project",
    "get_resources",
    "get_resource",
    "get_languages",
    "get_organization_overview",
]
STATS = ["get_project_language_stats", "get_resource_language_stats"]
SCHEMA_ONLY = [name for name in MIRRORED if name not in HANDLED + STATS]
STUB_ONLY_TOOLS = [
    "create_project",
    "upload_source",
    "upload_translation",
    "get_transfer_status",
    "download_file",
    "upload_screenshot",
    "get_screenshots",
    "match_strings",
    "set_string_context",
]

# A launcher that registers a write tool before it starts the server.
LAUNCHER = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {tools!r})
    from evals.stubs import errors, plugin_errors, registry, server


    def rename(ctx, arguments):
        ctx.state["user"]["username"] = arguments["username"]
        return {{"renamed": arguments["username"]}}


    def boom(ctx, arguments):
        raise RuntimeError("secret detail")


    def json_text(ctx, arguments):
        raise errors.ToolError('{{"looks": "like an object"}}')


    def error_object(ctx, arguments):
        raise plugin_errors.tool_error(
            "conflict", "error_object", message="Taken.", next_step="Pick another."
        )


    def visible(ctx, arguments):
        raise errors.ToolError("Visible failure")


    def issue(ctx, arguments):
        return {{
            "up": ctx.capability(ctx.base_url + "/notes/up", upload=True),
            "down": ctx.capability(ctx.base_url + "/notes/down", upload=False),
        }}


    def put_note(ctx, request):
        body = request.rfile.read(int(request.headers["Content-Length"])).decode()
        ctx.state["user"]["username"] = body
        ctx.log_pseudo("note", {{"path": request.path}}, {{"saved": body}})
        return 200, {{"saved": body}}


    def post_note(ctx, request):
        ctx.state["user"]["username"] = "half done"
        ctx.log_pseudo("not_registered", {{}}, {{}})
        return 200, {{}}


    reg = registry.Registry()
    reg.register("json_text", {{"type": "object"}}, handler=json_text)
    reg.register("error_object", {{"type": "object"}}, handler=error_object)
    reg.register("visible_failure", {{"type": "object"}}, handler=visible)
    reg.register(
        "rename_user",
        {{"type": "object", "properties": {{"username": {{"type": "string"}}}}}},
        write=True,
        handler=rename,
    )
    reg.register("explode", {{"type": "object"}}, handler=boom)
    reg.register("issue_urls", {{"type": "object"}}, handler=issue)
    reg.register(
        "whoami", {{"type": "object"}}, handler=lambda ctx, a: ctx.state["user"]
    )
    reg.register_pseudo("note")
    reg.register_routes("notes", {{"PUT": put_note, "POST": post_note}})
    sys.exit(server.main(sys.argv[1:], reg))
    """
)


class Stub:
    """A stub server child process spoken to over stdio."""

    def __init__(
        self,
        state: Path,
        log: Path,
        turn: Path,
        launcher: bool,
        http_port: Optional[int] = None,
    ) -> None:
        self.log = log
        self.turn = turn
        self.state = state
        if launcher:
            script = state.parent / f"launcher-{log.stem}.py"
            script.write_text(LAUNCHER.format(tools=str(ROOT / "tools")))
            command = [sys.executable, str(script)]
        else:
            command = [sys.executable, str(SERVER)]
        command += ["--state", str(state), "--log", str(log), "--turn", str(turn)]
        if http_port is not None:
            command += ["--http-port", str(http_port)]
        self.proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.next_id = 1

    def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        message_id = self.next_id
        self.next_id += 1
        self.write({"jsonrpc": "2.0", "id": message_id, "method": method, **_p(params)})
        line = self.readline()
        assert line, self.proc.stderr.read() if self.proc.stderr else ""
        reply: Dict[str, Any] = json.loads(line)
        assert reply["id"] == message_id
        return reply

    def readline(self, timeout: float = 60) -> str:
        """The child's next output line; a silent child fails the test, not the job."""
        assert self.proc.stdout is not None
        stdout = self.proc.stdout
        found: List[str] = []
        reader = threading.Thread(target=lambda: found.append(stdout.readline()))
        reader.daemon = True
        reader.start()
        reader.join(timeout)
        if reader.is_alive():
            self.proc.kill()
            pytest.fail(f"the stub printed nothing for {timeout} seconds")
        return found[0]

    def write(self, message: Dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def call(
        self,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"name": name, "arguments": arguments or {}}
        if meta is not None:
            params["_meta"] = meta
        reply = self.send("tools/call", params)
        result: Dict[str, Any] = reply["result"]
        return result

    def log_lines(self) -> List[Dict[str, Any]]:
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream:
                stream.close()


def _p(params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {"params": params} if params is not None else {}


def _text(result: Dict[str, Any]) -> str:
    text: str = result["content"][0]["text"]
    return text


@pytest.fixture
def make_stub(tmp_path: Path) -> Iterator[Any]:
    started: List[Stub] = []
    count = [0]

    def make(
        source: Path = ONE_PROJECT,
        launcher: bool = False,
        http_port: Optional[int] = None,
    ) -> Stub:
        count[0] += 1
        state = tmp_path / "state.json"
        if not state.exists():
            state.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        stub = Stub(
            state,
            tmp_path / "stub-calls.jsonl",
            tmp_path / "turn",
            launcher,
            http_port,
        )
        # Each process gets its own log file name for the launcher script only.
        started.append(stub)
        return stub

    yield make
    for stub in started:
        stub.close()


def _initialize(stub: Stub) -> Dict[str, Any]:
    reply = stub.send(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    )
    stub.write({"jsonrpc": "2.0", "method": "notifications/initialized"})
    result: Dict[str, Any] = reply["result"]
    return result


# Registry


def _mirrored_file() -> List[Dict[str, Any]]:
    data: List[Dict[str, Any]] = json.loads(TOOLS_JSON.read_text(encoding="utf-8"))
    return data


def test_tools_file_holds_the_nineteen_tools_sorted_by_key() -> None:
    tools = _mirrored_file()
    assert sorted(tool["name"] for tool in tools) == sorted(MIRRORED)
    assert [tool["name"] for tool in tools] == MIRRORED
    text = TOOLS_JSON.read_text(encoding="utf-8")
    assert (
        text == json.dumps(tools, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    )


def test_registry_mirrored_tools_equal_the_file() -> None:
    reg = registry.Registry()
    mirrored = {tool.name: tool for tool in reg.tools() if tool.mirrored}
    expected = {tool["name"]: tool for tool in _mirrored_file()}
    assert list(mirrored) == [tool["name"] for tool in _mirrored_file()]
    for name, entry in expected.items():
        assert mirrored[name].description == entry["description"]
        assert mirrored[name].input_schema == entry["inputSchema"]


def test_registry_flags_the_three_write_tools() -> None:
    reg = registry.Registry()
    writes = sorted(tool.name for tool in reg.tools() if tool.write)
    assert writes == ["create_task", "edit_task", "set_my_task_assignment"]


def test_registry_has_no_handler_until_the_read_handlers_are_installed() -> None:
    reg = registry.Registry()
    assert all(tool.handler is None for tool in reg.tools() if tool.mirrored)
    transifex_read.install(reg)
    handled = sorted(tool.name for tool in reg.tools() if tool.handler is not None)
    assert handled == sorted(HANDLED)
    assert all(tool.mirrored for tool in reg.tools())


def test_register_adds_a_tool_and_rejects_a_duplicate_name() -> None:
    reg = registry.Registry()
    reg.register("extra_tool", {"type": "object"}, write=True)
    tool = reg.get("extra_tool")
    assert tool is not None and tool.write and not tool.mirrored
    with pytest.raises(ValueError, match="extra_tool"):
        reg.register("extra_tool", {"type": "object"})
    with pytest.raises(ValueError, match="get_projects"):
        reg.register("get_projects", {"type": "object"})


def test_pseudo_tools_and_route_prefixes_are_registered_once() -> None:
    reg = registry.Registry()
    reg.register_pseudo("note")
    reg.register_routes("notes", {})
    for name in ("note", "get_task"):
        with pytest.raises(ValueError, match=name):
            reg.register_pseudo(name)
    with pytest.raises(ValueError, match="note"):
        reg.register("note", {"type": "object"})
    with pytest.raises(ValueError, match="notes"):
        reg.register_routes("notes", {})


def test_registries_do_not_share_registrations() -> None:
    first = registry.Registry()
    first.register("only_here", {"type": "object"})
    assert registry.Registry().get("only_here") is None


def test_list_entries_carry_the_file_fields() -> None:
    reg = registry.Registry()
    entries = {entry["name"]: entry for entry in reg.list_entries()}
    for expected in _mirrored_file():
        assert entries[expected["name"]] == expected


# Server over stdio


def test_initialize_reports_tools_capability(make_stub: Any) -> None:
    stub = make_stub()
    result = _initialize(stub)
    assert result["protocolVersion"] == "2025-06-18"
    assert "tools" in result["capabilities"]
    assert result["serverInfo"]["name"]


def test_ping_and_unknown_method(make_stub: Any) -> None:
    stub = make_stub()
    assert stub.send("ping")["result"] == {}
    reply = stub.send("no/such/method")
    assert reply["error"]["code"] == -32601


def test_tools_list_holds_the_mirrored_tools_then_the_stub_only_tools(
    make_stub: Any,
) -> None:
    stub = make_stub()
    _initialize(stub)
    tools = stub.send("tools/list")["result"]["tools"]
    mirrored = tools[: len(MIRRORED)]
    assert [tool["name"] for tool in mirrored] == MIRRORED
    assert mirrored == _mirrored_file()
    assert [tool["name"] for tool in tools[len(MIRRORED) :]] == STUB_ONLY_TOOLS


def test_unregistered_name_is_unstubbed(make_stub: Any) -> None:
    stub = make_stub()
    _initialize(stub)
    result = stub.call("no_such_tool", {"a": 1})
    assert result["isError"] is True
    assert _text(result) == "No stub for tool no_such_tool"
    (line,) = stub.log_lines()
    assert line["name"] == "no_such_tool"
    assert line["outcome"] == "unstubbed"


def test_registered_tool_without_handler_is_unstubbed(make_stub: Any) -> None:
    stub = make_stub()
    _initialize(stub)
    result = stub.call("get_task", {"organization": "o"})
    assert result["isError"] is True
    assert _text(result) == "No stub for tool get_task"
    assert stub.log_lines()[0]["outcome"] == "unstubbed"


def test_each_schema_only_tool_is_unstubbed(make_stub: Any) -> None:
    stub = make_stub()
    _initialize(stub)
    assert len(SCHEMA_ONLY) == 10
    for name in SCHEMA_ONLY:
        result = stub.call(name, {})
        assert result["isError"] is True
        assert _text(result) == f"No stub for tool {name}"
    lines = stub.log_lines()
    assert [line["name"] for line in lines] == SCHEMA_ONLY
    assert {line["outcome"] for line in lines} == {"unstubbed"}


def test_call_without_a_name_is_a_protocol_error(make_stub: Any) -> None:
    stub = make_stub()
    reply = stub.send("tools/call", {"arguments": {}})
    assert reply["error"]["code"] == -32602


def test_log_line_fields(make_stub: Any) -> None:
    stub = make_stub()
    _initialize(stub)
    stub.turn.write_text("3\n")
    stub.call("get_task", {"x": 1}, meta={"progressToken": "p"})
    stub.call("get_task")
    first, second = stub.log_lines()
    for line in (first, second):
        for field in ("seq", "turn", "name", "arguments", "_meta", "outcome"):
            assert field in line
    assert (first["seq"], second["seq"]) == (1, 2)
    assert first["turn"] == 3
    assert first["arguments"] == {"x": 1}
    assert first["_meta"] == {"progressToken": "p"}
    assert second["_meta"] == {}


def test_turn_defaults_to_zero_without_a_turn_file(make_stub: Any) -> None:
    stub = make_stub()
    stub.call("get_task")
    assert stub.log_lines()[0]["turn"] == 0


def test_write_tool_changes_the_state_file(make_stub: Any) -> None:
    stub = make_stub(launcher=True)
    _initialize(stub)
    result = stub.call("rename_user", {"username": "someone-else"})
    assert result["isError"] is False
    assert json.loads(_text(result)) == {"renamed": "someone-else"}
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    assert state["user"]["username"] == "someone-else"
    assert stubstate.validate(state) == []
    line = stub.log_lines()[0]
    assert line["outcome"] == "ok"
    assert line["result"] == {"renamed": "someone-else"}


def test_registered_tools_join_the_list(make_stub: Any) -> None:
    stub = make_stub(launcher=True)
    names = [tool["name"] for tool in stub.send("tools/list")["result"]["tools"]]
    assert names == MIRRORED + [
        "json_text",
        "error_object",
        "visible_failure",
        "rename_user",
        "explode",
        "issue_urls",
        "whoami",
    ]


def test_handler_failure_returns_the_masked_text(make_stub: Any) -> None:
    stub = make_stub(launcher=True)
    result = stub.call("explode")
    assert result["isError"] is True
    assert _text(result) == "Error calling tool 'explode'"
    assert "secret detail" not in json.dumps(stub.log_lines())
    assert stub.log_lines()[0]["outcome"] == "error"


def test_patch_between_calls_is_seen_by_the_next_call(make_stub: Any) -> None:
    stub = make_stub(launcher=True)
    stub.call("rename_user", {"username": "a"})
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    state["connection"]["token_valid"] = False
    stub.state.write_text(json.dumps(state), encoding="utf-8")
    stub.call("rename_user", {"username": "b"})
    after = json.loads(stub.state.read_text(encoding="utf-8"))
    assert after["user"]["username"] == "b"
    assert after["connection"]["token_valid"] is False


def test_second_process_serves_what_the_first_wrote(
    make_stub: Any, tmp_path: Path
) -> None:
    first = make_stub(launcher=True)
    first.call("rename_user", {"username": "from-first"})
    first.close()
    second = Stub(first.state, first.log, first.turn, launcher=True)
    try:
        second.call("rename_user", {"username": "from-second"})
        lines = second.log_lines()
        assert [line["seq"] for line in lines] == [1, 2]
        state = json.loads(first.state.read_text(encoding="utf-8"))
        assert state["user"]["username"] == "from-second"
    finally:
        second.close()


def test_second_process_reads_state_left_by_the_first(make_stub: Any) -> None:
    first = make_stub(launcher=True)
    first.call("rename_user", {"username": "kept"})
    first.close()
    second = Stub(first.state, first.log, first.turn, launcher=True)
    try:
        # A call that handles the state shows the earlier write survived.
        second.call("rename_user", {"username": "kept"})
        state = json.loads(first.state.read_text(encoding="utf-8"))
        assert state["user"]["username"] == "kept"
    finally:
        second.close()


def test_malformed_line_gets_a_parse_error(make_stub: Any) -> None:
    stub = make_stub()
    assert stub.proc.stdin is not None and stub.proc.stdout is not None
    stub.proc.stdin.write("not json\n")
    stub.proc.stdin.flush()
    reply = json.loads(stub.readline())
    assert reply["error"]["code"] == -32700
    assert reply["id"] is None


def _request(
    port: int, method: str, path: str, body: bytes = b"", host: str = "127.0.0.1"
) -> Tuple[int, Any]:
    conn = http.client.HTTPConnection(host, port, timeout=10)
    try:
        conn.request(method, path, body=body)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def _route_stub(make_stub: Any) -> Tuple[Stub, int]:
    port = workspace._free_port()
    stub = make_stub(launcher=True, http_port=port)
    stub.send("ping")  # the routes listen before stdin is read
    return stub, port


def test_capability_urls_a_handler_issues_are_logged_with_its_call(
    make_stub: Any,
) -> None:
    stub, port = _route_stub(make_stub)
    stub.call("issue_urls")
    stub.call("whoami")
    issued, plain = stub.log_lines()
    base = f"http://127.0.0.1:{port}"
    assert issued["result"] == {"up": f"{base}/notes/up", "down": f"{base}/notes/down"}
    assert issued["capabilities"] == [
        {"url": f"{base}/notes/up", "upload": True},
        {"url": f"{base}/notes/down", "upload": False},
    ]
    assert "capabilities" not in plain


def test_a_route_answers_on_loopback_and_the_next_call_sees_its_state(
    make_stub: Any,
) -> None:
    stub, port = _route_stub(make_stub)
    assert _request(port, "PUT", "/notes/a", b"from-route") == (
        200,
        {"saved": "from-route"},
    )
    assert json.loads(_text(stub.call("whoami")))["username"] == "from-route"


def test_a_route_request_is_logged_as_its_pseudo_tool_in_the_current_turn(
    make_stub: Any,
) -> None:
    stub, port = _route_stub(make_stub)
    stub.turn.write_text("2\n")
    _request(port, "PUT", "/notes/a", b"x")
    (line,) = stub.log_lines()
    assert line == {
        "seq": 1,
        "turn": 2,
        "name": "note",
        "arguments": {"path": "/notes/a"},
        "_meta": {},
        "outcome": "ok",
        "result": {"saved": "x"},
        "pseudo": True,
    }


def test_only_registered_routes_answer(make_stub: Any) -> None:
    stub, port = _route_stub(make_stub)
    assert _request(port, "GET", "/other/a")[0] == 404
    assert _request(port, "GET", "/notes/a")[0] == 404
    assert stub.log_lines() == []


def test_a_failing_route_answers_500_and_changes_nothing(make_stub: Any) -> None:
    stub, port = _route_stub(make_stub)
    before = stub.state.read_text(encoding="utf-8")
    assert _request(port, "POST", "/notes/a")[0] == 500
    assert stub.state.read_text(encoding="utf-8") == before
    assert stub.log_lines() == []


def _outside_address() -> str:
    """This machine's address on its default route; no packet is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
        except OSError:
            return ""
        address: str = probe.getsockname()[0]
    return "" if address.startswith("127.") else address


def test_the_route_port_is_closed_on_other_addresses(make_stub: Any) -> None:
    address = _outside_address()
    if not address:
        pytest.skip("this machine has no address other than loopback")
    _stub, port = _route_stub(make_stub)
    with pytest.raises(OSError):
        _request(port, "GET", "/notes/a", host=address)


def test_a_later_process_serves_routes_on_the_same_port(make_stub: Any) -> None:
    first, port = _route_stub(make_stub)
    _request(port, "PUT", "/notes/a", b"one")
    first.close()
    second = Stub(first.state, first.log, first.turn, launcher=True, http_port=port)
    try:
        second.send("ping")
        assert _request(port, "PUT", "/notes/a", b"two")[0] == 200
    finally:
        second.close()


def test_no_port_is_opened_without_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: List[int] = []
    monkeypatch.setattr(
        local_http, "start", lambda port, answer, host: started.append(port)
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    state = tmp_path / "state.json"
    state.write_text(EMPTY.read_text(encoding="utf-8"), encoding="utf-8")
    argv = ["--state", str(state), "--log", str(tmp_path / "log"), "--http-port", "1"]
    assert server.main(argv, registry.Registry()) == 0
    assert started == []


class _Host:
    def shutdown(self) -> None:
        pass

    def server_close(self) -> None:
        pass


@pytest.mark.parametrize("failures, served", [(1, True), (server.BIND_ATTEMPTS, False)])
def test_a_taken_port_is_retried_and_never_stops_the_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failures: int, served: bool
) -> None:
    tries: List[int] = []

    def start(port: int, answer: Any, host: str) -> _Host:
        tries.append(port)
        if len(tries) <= failures:
            raise OSError("Address already in use")
        return _Host()

    monkeypatch.setattr(local_http, "start", start)
    monkeypatch.setattr(server, "BIND_PAUSE_SECONDS", 0)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    state = tmp_path / "state.json"
    state.write_text(EMPTY.read_text(encoding="utf-8"), encoding="utf-8")
    argv = ["--state", str(state), "--log", str(tmp_path / "log"), "--http-port", "1"]
    assert server.main(argv) == 0
    assert len(tries) == (failures + 1 if served else failures)


def test_the_routes_and_their_urls_use_the_http_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts: List[str] = []
    urls: List[str] = []
    real = server.Server

    def start(port: int, answer: Any, host: str) -> _Host:
        hosts.append(host)
        return _Host()

    def make(*args: Any) -> server.Server:
        urls.append(args[-1])
        return real(*args)

    monkeypatch.setattr(local_http, "start", start)
    monkeypatch.setattr(server, "Server", make)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    state = tmp_path / "state.json"
    state.write_text(EMPTY.read_text(encoding="utf-8"), encoding="utf-8")
    argv = ["--state", str(state), "--log", str(tmp_path / "log"), "--http-port", "1"]
    assert server.main([*argv, "--http-host", "127.0.0.2"]) == 0
    assert hosts == ["127.0.0.2"] and urls == ["http://127.0.0.2:1"]


# Read handlers

ORG = {"organization": "eval-org"}
PROJ = {"organization": "eval-org", "project": "eval-project"}
RES = {**PROJ, "resource": "en-json"}


def _data(result: Dict[str, Any]) -> Any:
    assert result["isError"] is False, _text(result)
    return json.loads(_text(result))


def test_get_organizations_lists_slugs(make_stub: Any) -> None:
    stub = make_stub()
    assert _data(stub.call("get_organizations")) == ["eval-org"]
    assert stub.log_lines()[0]["outcome"] == "ok"


def test_get_organizations_is_empty_on_the_empty_state(make_stub: Any) -> None:
    stub = make_stub(EMPTY)
    assert _data(stub.call("get_organizations")) == []


def test_get_projects_returns_summaries_and_filters(make_stub: Any) -> None:
    stub = make_stub()
    data = _data(stub.call("get_projects", ORG))
    assert data["total_projects"] == 1
    (row,) = data["projects"]
    assert row == {
        "slug": "eval-project",
        "name": "Eval Project",
        "source_language": "en",
        "type": "file_based",
        "archived": False,
        "datetime_created": row["datetime_created"],
        "datetime_modified": "2026-10-01T00:00:00Z",
        "description": None,
    }
    assert (
        _data(stub.call("get_projects", {**ORG, "name_contains": "EVAL"}))[
            "total_projects"
        ]
        == 1
    )
    assert _data(stub.call("get_projects", {**ORG, "name_contains": "zzz"})) == {
        "total_projects": 0,
        "projects": [],
    }
    assert (
        _data(stub.call("get_projects", {**ORG, "slug": "other"}))["total_projects"]
        == 0
    )


def test_get_project_returns_details(make_stub: Any) -> None:
    stub = make_stub()
    data = _data(stub.call("get_project", PROJ))
    assert data["slug"] == "eval-project"
    assert data["name"] == "Eval Project"
    assert data["source_language"] == "en"
    assert data["organization"] == "eval-org"
    assert data["description"] is None
    assert data["translation_memory_fillup"] is True
    assert data["machine_translation_fillup"] is False
    assert data["ai_fillup"] is None
    assert data["type"] == "file_based"
    assert "datetime_created" in data and "datetime_modified" in data


def test_get_resources_lists_slugs_and_total(make_stub: Any) -> None:
    stub = make_stub()
    assert _data(stub.call("get_resources", PROJ)) == {
        "total_resources": 1,
        "resources": ["en-json"],
    }


def test_get_resource_returns_details(make_stub: Any) -> None:
    stub = make_stub()
    data = _data(stub.call("get_resource", RES))
    assert data == {
        "slug": "en-json",
        "name": "en.json",
        "datetime_created": data["datetime_created"],
        "datetime_modified": "2026-10-01T00:00:00Z",
        "string_count": 1,
        "word_count": 1,
        "i18n_format": "KEYVALUEJSON",
        "project": "eval-project",
        "organization": "eval-org",
    }


def test_get_languages_lists_target_codes(make_stub: Any) -> None:
    stub = make_stub()
    assert _data(stub.call("get_languages", PROJ)) == ["fr", "de"]


def test_get_organization_overview_counts_the_project(make_stub: Any) -> None:
    stub = make_stub()
    data = _data(stub.call("get_organization_overview", ORG))
    assert data["organization"] == "eval-org"
    assert data["total_projects"] == 1
    assert data["truncated"] is False
    assert data["max_projects"] == 15
    assert data["failed_projects"] == []
    (row,) = data["projects"]
    assert row["slug"] == "eval-project"
    assert row["total_strings"] == 2
    assert row["translated_strings"] == 1
    assert row["untranslated_strings"] == 1
    assert row["reviewed_strings"] == 1
    assert row["proofread_strings"] == 0
    assert row["completion_percent"] == 50.0
    assert row["source_strings"] == 1


def test_overview_without_stats_leaves_the_counts_null(make_stub: Any) -> None:
    stub = make_stub()
    data = _data(
        stub.call("get_organization_overview", {**ORG, "include_stats": False})
    )
    (row,) = data["projects"]
    assert row["translated_strings"] is None
    assert row["completion_percent"] is None


def test_overview_filters_and_truncates(make_stub: Any) -> None:
    stub = make_stub()
    none = _data(
        stub.call("get_organization_overview", {**ORG, "name_contains": "nothing"})
    )
    assert none["total_projects"] == 0 and none["projects"] == []
    only = _data(
        stub.call(
            "get_organization_overview", {**ORG, "project_slugs": ["eval-project"]}
        )
    )
    assert only["total_projects"] == 1


def test_unknown_slug_is_a_masked_error(make_stub: Any) -> None:
    stub = make_stub()
    result = stub.call("get_resources", {"organization": "eval-org", "project": "nope"})
    assert result["isError"] is True
    assert _text(result) == "Error calling tool 'get_resources'"
    assert stub.log_lines()[0]["outcome"] == "error"
    result = stub.call("get_resources", {"organization": "nope", "project": "p"})
    assert _text(result) == "Error calling tool 'get_resources'"


# Errors


def _set_connection(stub: Stub, **changes: bool) -> None:
    state = json.loads(stub.state.read_text(encoding="utf-8"))
    state["connection"].update(changes)
    stub.state.write_text(json.dumps(state), encoding="utf-8")


@pytest.mark.parametrize("change", [{"authorized": False}, {"token_valid": False}])
def test_every_read_handler_rejects_a_bad_connection(
    make_stub: Any, change: Dict[str, bool]
) -> None:
    stub = make_stub()
    _set_connection(stub, **change)
    arguments = {
        "organization": "eval-org",
        "project": "eval-project",
        "resource": "en-json",
    }
    for name in HANDLED + STATS:
        result = stub.call(name, arguments)
        assert result["isError"] is True
        assert _text(result) == f"Error calling tool '{name}'"
    assert {line["outcome"] for line in stub.log_lines()} == {"error"}


def test_tool_list_is_empty_until_signed_in(make_stub: Any) -> None:
    stub = make_stub()
    _set_connection(stub, authorized=False)
    assert stub.send("tools/list")["result"]["tools"] == []
    _set_connection(stub, authorized=True, token_valid=False)
    assert stub.send("tools/list")["result"]["tools"]


def test_an_unreachable_state_stops_the_server_at_start(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"connection": {"reachable": False}}), encoding="utf-8")
    code = server.main(["--state", str(state), "--log", str(tmp_path / "log")])
    assert code == 1
    assert not (tmp_path / "log").exists()


def test_a_bad_connection_does_not_hide_unstubbed_tools(make_stub: Any) -> None:
    stub = make_stub()
    _set_connection(stub, authorized=False)
    result = stub.call("get_task", {})
    assert _text(result) == "No stub for tool get_task"


def test_visible_tool_error_returns_its_message(make_stub: Any) -> None:
    stub = make_stub(launcher=True)
    result = stub.call("visible_failure")
    assert result["isError"] is True
    assert _text(result) == "Visible failure"
    assert stub.log_lines()[0]["outcome"] == "error"


def test_an_error_object_is_logged_as_the_object_and_plain_text_as_text(
    make_stub: Any,
) -> None:
    stub = make_stub(launcher=True)
    raised = stub.call("error_object")
    plain = stub.call("json_text")
    first, second = stub.log_lines()
    assert first["result"] == json.loads(_text(raised))
    assert first["result"]["error"]["category"] == "conflict"
    assert second["result"] == _text(plain) == '{"looks": "like an object"}'


def test_error_texts() -> None:
    assert errors.masked("get_project") == "Error calling tool 'get_project'"
    assert errors.unstubbed("x") == "No stub for tool x"


# Schema refresh step

REFRESH = ROOT / "tools" / "evals" / "stubs" / "refresh_tools.py"
FIXTURES = ROOT / "tests" / "fixtures" / "evals"


def _refresh(
    *args: str, stdin: Optional[str] = None
) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, str(REFRESH), *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _copy_tools(tmp_path: Path) -> Path:
    target = tmp_path / "tools.json"
    target.write_text(TOOLS_JSON.read_text(encoding="utf-8"), encoding="utf-8")
    return target


def test_refresh_equal_response_has_no_diff(tmp_path: Path) -> None:
    tools = _copy_tools(tmp_path)
    done = _refresh(
        "--from", str(FIXTURES / "tools-list-same.json"), "--tools", str(tools)
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""


def test_refresh_reads_the_response_from_stdin(tmp_path: Path) -> None:
    tools = _copy_tools(tmp_path)
    text = (FIXTURES / "tools-list-same.json").read_text(encoding="utf-8")
    done = _refresh("--from", "-", "--tools", str(tools), stdin=text)
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""


def test_refresh_accepts_a_bare_tools_array(tmp_path: Path) -> None:
    tools = _copy_tools(tmp_path)
    response = tmp_path / "bare.json"
    response.write_text(json.dumps(_mirrored_file()), encoding="utf-8")
    done = _refresh("--from", str(response), "--tools", str(tools))
    assert done.returncode == 0, done.stderr


def test_refresh_changed_schema_prints_a_diff_naming_the_tool(
    tmp_path: Path,
) -> None:
    tools = _copy_tools(tmp_path)
    done = _refresh(
        "--from", str(FIXTURES / "tools-list-changed.json"), "--tools", str(tools)
    )
    assert done.returncode == 1
    assert "get_project" in done.stdout
    assert "+" in done.stdout and "include_archived" in done.stdout
    assert "--- " in done.stdout and "+++ " in done.stdout
    assert "get_resources" not in done.stdout


def test_refresh_removed_tool_is_listed(tmp_path: Path) -> None:
    tools = _copy_tools(tmp_path)
    done = _refresh(
        "--from", str(FIXTURES / "tools-list-removed.json"), "--tools", str(tools)
    )
    assert done.returncode == 1
    assert "get_languages" in done.stdout
    assert "removed" in done.stdout
    assert '-  "name": "get_languages"' in done.stdout


def test_refresh_extra_tool_is_listed(tmp_path: Path) -> None:
    tools = _copy_tools(tmp_path)
    done = _refresh(
        "--from", str(FIXTURES / "tools-list-extra.json"), "--tools", str(tools)
    )
    assert done.returncode == 1
    assert "get_glossary" in done.stdout
    assert "new" in done.stdout
    assert '+  "name": "get_glossary"' in done.stdout


@pytest.mark.parametrize("name", ["changed", "removed", "extra"])
def test_refresh_without_write_leaves_the_file_alone(tmp_path: Path, name: str) -> None:
    tools = _copy_tools(tmp_path)
    before = tools.read_bytes()
    _refresh("--from", str(FIXTURES / f"tools-list-{name}.json"), "--tools", str(tools))
    assert tools.read_bytes() == before


def test_refresh_write_replaces_the_file_with_the_mirrored_tools(
    tmp_path: Path,
) -> None:
    tools = _copy_tools(tmp_path)
    done = _refresh(
        "--from",
        str(FIXTURES / "tools-list-changed.json"),
        "--tools",
        str(tools),
        "--write",
    )
    assert done.returncode == 0, done.stderr
    written = json.loads(tools.read_text(encoding="utf-8"))
    response = json.loads(
        (FIXTURES / "tools-list-changed.json").read_text(encoding="utf-8")
    )
    expected = {tool["name"]: tool for tool in response["result"]["tools"]}
    assert [tool["name"] for tool in written] == MIRRORED
    assert written == [expected[name] for name in MIRRORED]
    assert tools.read_text(encoding="utf-8") == (
        json.dumps(written, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    )
    again = _refresh(
        "--from", str(FIXTURES / "tools-list-changed.json"), "--tools", str(tools)
    )
    assert again.returncode == 0 and again.stdout == ""


def test_refresh_write_drops_a_removed_tool_and_skips_an_extra_one(
    tmp_path: Path,
) -> None:
    tools = _copy_tools(tmp_path)
    _refresh(
        "--from",
        str(FIXTURES / "tools-list-removed.json"),
        "--tools",
        str(tools),
        "--write",
    )
    names = [tool["name"] for tool in json.loads(tools.read_text(encoding="utf-8"))]
    assert names == [name for name in MIRRORED if name != "get_languages"]
    tools = _copy_tools(tmp_path)
    _refresh(
        "--from",
        str(FIXTURES / "tools-list-extra.json"),
        "--tools",
        str(tools),
        "--write",
    )
    assert tools.read_text(encoding="utf-8") == TOOLS_JSON.read_text(encoding="utf-8")


def test_refresh_write_keeps_only_the_mirrored_fields(tmp_path: Path) -> None:
    tools = _copy_tools(tmp_path)
    _refresh(
        "--from",
        str(FIXTURES / "tools-list-same.json"),
        "--tools",
        str(tools),
        "--write",
    )
    assert tools.read_text(encoding="utf-8") == TOOLS_JSON.read_text(encoding="utf-8")


def test_refresh_rejects_a_response_without_tools(tmp_path: Path) -> None:
    tools = _copy_tools(tmp_path)
    response = tmp_path / "bad.json"
    response.write_text('{"result": {}}', encoding="utf-8")
    done = _refresh("--from", str(response), "--tools", str(tools))
    assert done.returncode == 2
    assert "tools" in done.stderr
    missing = _refresh("--from", str(tmp_path / "none.json"), "--tools", str(tools))
    assert missing.returncode == 2


def test_refresh_never_touches_the_shipped_file_in_tests() -> None:
    before = TOOLS_JSON.read_bytes()
    done = _refresh("--from", str(FIXTURES / "tools-list-same.json"))
    assert done.returncode == 0, done.stderr
    assert TOOLS_JSON.read_bytes() == before
