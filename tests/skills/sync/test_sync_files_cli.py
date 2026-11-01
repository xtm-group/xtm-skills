"""`sync_files.py` as a child process, on built copies of the shop fixture.

Each run starts the script as a user would, in its own interpreter with a
private temporary folder, and keeps what it printed with a record of the
network modules it loaded and the processes it tried to start. The fetched
copies are what the stub server would send, rendered by the eval fakes.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Tuple

import pytest
from evals.fakes import txengine

from evals import fixtures, stubstate, workspace

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "plugin" / "skills" / "sync" / "scripts" / "sync_files.py"
FIXTURE = "shop-linked-wip"
EN, FR = "src/locales/en.json", "src/locales/fr.json"
MARKER = "MARKER-5d1c0e"
# past the 80 characters a preview text is cut to
LONG = "." * 100

# runs the script in this interpreter, with the ways to start a process
# replaced, and reports the network modules loaded and the starts tried
PROBE = """
import json, os, runpy, subprocess, sys
started = []
def trap(*args, **kwargs):
    started.append(1)
    raise OSError("no process may start")
subprocess.Popen.__init__ = trap
for name in ("system", "fork", "posix_spawn", "spawnv", "execv"):
    if hasattr(os, name):
        setattr(os, name, trap)
NETWORK = {"socket", "ssl", "http", "ftplib", "smtplib", "socketserver", "xmlrpc", "asyncio"}
sys.argv = sys.argv[1:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    loaded = sorted(m for m in sys.modules if m.split(".")[0] in NETWORK or m == "urllib.request")
    sys.stderr.write("\\n" + json.dumps({"network": loaded, "started": len(started)}))
"""


class Run(NamedTuple):
    code: int
    raw: bytes
    value: Dict[str, Any]
    network: List[str]
    started: int


class Runner:
    """Runs the script with a temporary folder of its own."""

    def __init__(self, tmp: Path) -> None:
        self.temp = tmp / "temp"
        self.temp.mkdir()
        self.runs: List[Run] = []

    def run(self, *args: object, stdin: Any = None) -> Run:
        env = {
            key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ
        }
        env.update(TMPDIR=str(self.temp), TMP=str(self.temp), TEMP=str(self.temp))
        data = b"" if stdin is None else json.dumps(stdin).encode("utf-8")
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", PROBE, str(SCRIPT), *map(str, args)],
            input=data,
            capture_output=True,
            env=env,
            cwd=str(self.temp),
            timeout=120,
        )
        report = json.loads(done.stderr.splitlines()[-1])
        run = Run(
            done.returncode,
            done.stdout,
            json.loads(done.stdout),
            report["network"],
            report["started"],
        )
        self.runs.append(run)
        return run

    def ok(self, *args: object, stdin: Any = None) -> Dict[str, Any]:
        run = self.run(*args, stdin=stdin)
        assert run.code == 0, run.value
        return run.value


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fill(folder: str, name: str, data: bytes) -> bytes:
    path = Path(folder) / "tx" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def _snapshot(root: Path) -> Dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class Shop:
    """A built copy of the shop fixture, with the stub state's resource."""

    def __init__(self, tmp: Path) -> None:
        self.root = tmp / "shop"
        (tmp / "home").mkdir()
        env = workspace.git_env(os.environ, tmp / "home")
        workspace.build_repo(fixtures.ROOT, FIXTURE, self.root, env)
        state, problems = stubstate.resolve(FIXTURE, fixtures.ROOT)
        assert problems == []
        (self.resource,) = state["organizations"][0]["projects"][0]["resources"]
        self.runner = Runner(tmp)

    def request(self, *languages: str) -> Dict[str, Any]:
        rows = [
            {
                "resource": None,
                "language": code,
                "translated_strings": 8,
                "reviewed_strings": 0,
                "total_strings": 8,
            }
            for code in languages
        ]
        return {
            "resources": {"total_resources": 1, "resources": ["en-json"]},
            "stats": rows,
            "parse": None,
        }


class Pushed(NamedTuple):
    shop: Shop
    before: Dict[str, bytes]
    after: Dict[str, bytes]
    check: Dict[str, Any]


def _push(shop: Shop) -> Pushed:
    """A whole push check, with a marker in what Transifex holds: past a cut
    text and in a string only it has."""
    run = shop.runner
    before = _snapshot(shop.root)
    resource = copy.deepcopy(shop.resource)
    resource["strings"][0]["source"] += " " + LONG + MARKER
    resource["strings"].append(
        {"key": "legacy.note", "source": f"old {MARKER}", "translations": {}}
    )
    repo = ["--repo", shop.root]
    scope = [*repo, "--op", "push_source"]
    request = shop.request()
    run.ok("fetch", *scope, "--route", "mcp", stdin=request)
    first = run.ok("fetch", *scope, "--route", "cli", stdin=request)["fetch"]
    data = _fill(first, EN, txengine.render(resource, None, "default"))
    files = [{"path": f"tx/{EN}", "bytes": len(data), "sha256": _sha256(data)}]
    run.ok("check", "--fetch", first, stdin={"files": files})
    run.ok("diff", *repo, "--fetch", first, "--op", "push_source")
    run.ok("diff", *repo, "--fetch", first, "--op", "push_source", "--page", "1")
    # after the push: the three new strings are in, the editor's text stays,
    # and the string only Transifex had is gone
    pushed = copy.deepcopy(resource)
    pushed["strings"].pop()
    pushed["strings"] += [
        {"key": key, "source": text, "translations": {}}
        for key, text in (
            ("profile.title", "Your profile"),
            ("profile.save", "Save changes"),
            ("profile.delete", "Delete account"),
        )
    ]
    second = run.ok("fetch", *repo, "--after", first, stdin=request)["fetch"]
    _fill(second, EN, txengine.render(pushed, None, "default"))
    check = run.ok("diff", "--fetch", second, "--op", "push_source", "--after", first)
    run.ok("clean", "--fetch", first)
    run.ok("clean", "--fetch", second)
    return Pushed(shop, before, _snapshot(shop.root), check)


def _pull(shop: Shop, resource: Dict[str, Any]) -> bytes:
    """A whole pull of French, the fetched file from `resource`; returns the
    French file in the repo after `apply`."""
    run = shop.runner
    repo = ["--repo", shop.root]
    fetched = run.ok(
        "fetch",
        *repo,
        "--op",
        "pull_translations",
        "--route",
        "cli",
        "--languages",
        "fr",
        stdin=shop.request("fr"),
    )["fetch"]
    data = _fill(fetched, FR, txengine.render(resource, "fr", "default"))
    files = [{"path": f"tx/{FR}", "bytes": len(data), "sha256": _sha256(data)}]
    run.ok("check", "--fetch", fetched, stdin={"files": files})
    run.ok("diff", *repo, "--fetch", fetched, "--op", "pull_translations")
    run.ok(
        "diff", *repo, "--fetch", fetched, "--op", "pull_translations", "--page", "1"
    )
    assert run.ok("apply", *repo, "--fetch", fetched)["written"] == [FR]
    assert not Path(fetched).exists()
    return (shop.root / FR).read_bytes()


@pytest.fixture(scope="module")
def pushed(tmp_path_factory: pytest.TempPathFactory) -> Pushed:
    return _push(Shop(tmp_path_factory.mktemp("pushed")))


@pytest.fixture(scope="module")
def pulled(tmp_path_factory: pytest.TempPathFactory) -> Shop:
    shop = Shop(tmp_path_factory.mktemp("pulled"))
    resource = copy.deepcopy(shop.resource)
    resource["strings"][-1]["translations"]["fr"]["text"] += " " + LONG + MARKER
    _pull(shop, resource)
    return shop


def test_every_command_prints_one_json_line_of_at_most_4kb(
    pushed: Pushed, pulled: Shop
) -> None:
    runs = pushed.shop.runner.runs + pulled.runner.runs
    assert len(runs) > 10
    for run in runs:
        assert run.raw.endswith(b"\n") and len(run.raw) <= 4096
        assert run.raw.count(b"\n") == 1


def test_push_source_leaves_every_repo_file_byte_identical(pushed: Pushed) -> None:
    assert pushed.before and pushed.before == pushed.after


def test_the_check_after_the_push_reads_the_second_fetch(pushed: Pushed) -> None:
    (resource,) = pushed.check["resources"]
    assert pushed.check["ok"] is True
    assert resource["kept"] == ["app.title", "nav.home"]
    assert resource["added"] == {"expected": 3, "found": 3}
    assert resource["removed"] == {"expected": 1, "found": 1}
    assert resource["not_applied"] == []


def test_a_marker_in_a_fetched_file_appears_in_no_output(
    pushed: Pushed, pulled: Shop
) -> None:
    runs = pushed.shop.runner.runs + pulled.runner.runs
    assert [run for run in runs if MARKER.encode() in run.raw] == []
    # the preview did show the start of a planted text, cut
    assert [run for run in runs if b"Web Shop ." in run.raw]


def test_no_command_loads_a_network_module_or_starts_a_process(
    pushed: Pushed, pulled: Shop
) -> None:
    for run in pushed.shop.runner.runs + pulled.runner.runs:
        assert run.network == [] and run.started == 0


def test_the_probe_sees_a_network_module_and_a_started_process(
    tmp_path: Path,
) -> None:
    script = tmp_path / "script.py"
    script.write_text(
        "import socket, subprocess\n"
        "try:\n    subprocess.run(['true'])\nexcept OSError:\n    pass\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", PROBE, str(script)],
        capture_output=True,
        timeout=60,
    )
    report = json.loads(done.stderr.splitlines()[-1])
    assert "socket" in report["network"] and report["started"] == 1


EXPECTED = ROOT / "evals" / "cases" / "011" / "expected" / "EV-011-05" / "fr.json"


def test_the_french_file_apply_copies_is_the_expected_one_byte_for_byte(
    tmp_path: Path,
) -> None:
    shop = Shop(tmp_path)
    assert _pull(shop, shop.resource) == EXPECTED.read_bytes()


def test_a_worst_case_preview_goes_to_the_overflow_file(tmp_path: Path) -> None:
    """25 source files with 30 changed strings each."""
    names = [f"r{n:02}" for n in range(25)]
    config = "[main]\nhost = https://app.transifex.com\n" + "".join(
        f"\n[o:eval-org:p:web-app:r:{name}]\nfile_filter = {name}/<lang>.json\n"
        f"source_file = {name}/en.json\nsource_lang = en\ntype = KEYVALUEJSON\n"
        for name in names
    )
    repo = tmp_path / "repo"
    (repo / ".tx").mkdir(parents=True)
    (repo / ".tx" / "config").write_text(config, encoding="utf-8")

    def strings(text: str) -> bytes:
        return json.dumps({f"key.{n:02}": f"{text} {n}" for n in range(30)}).encode()

    for name in names:
        (repo / name).mkdir()
        (repo / name / "en.json").write_bytes(strings("Local"))
    runner = Runner(tmp_path)
    request: Dict[str, Any] = {
        "resources": {"total_resources": 25, "resources": names},
        "stats": [],
        "parse": None,
    }
    scope = ["--repo", repo, "--op", "push_source"]
    # 25 resources overflow the fetch result too
    pointer = runner.ok("fetch", *scope, "--route", "mcp", stdin=request)
    fetched = json.loads(Path(pointer["file"]).read_text(encoding="utf-8"))["fetch"]
    for name in names:
        _fill(fetched, f"{name}/en.json", strings("Transifex"))
    run = runner.run("diff", "--repo", repo, "--fetch", fetched, "--op", "push_source")
    assert run.code == 0 and len(run.raw) <= 4096
    assert set(run.value) == {"file", "bytes", "counts"}
    overflow = Path(run.value["file"])
    assert overflow.parent == Path(fetched)
    preview = json.loads(overflow.read_text(encoding="utf-8"))
    assert [r["changed"] for r in preview["resources"]] == [30] * 25
    assert sum(len(r["lines"]) for r in preview["resources"]) == 20
    assert len(preview["commands"]["mcp"]["upload_source"]) == 1


URL = "https://transfer.example/t/9f2c7a41?token=abc"
COMMAND = "tx push -s; touch pwned"


@pytest.mark.parametrize("value", [URL, COMMAND], ids=["ticket-url", "command"])
def test_no_input_field_takes_a_ticket_url_or_a_command(
    tmp_path: Path, value: str
) -> None:
    """A URL or a command in any option or stdin field is refused or taken as
    a name: nothing is fetched or run, and the repo is left as it was."""
    shop = Shop(tmp_path)
    run = shop.runner
    before = _snapshot(shop.root)
    request = shop.request()
    repo = ["--repo", shop.root]
    scope = ["--op", "push_source"]
    fetched = run.ok("fetch", *repo, *scope, "--route", "cli", stdin=request)["fetch"]

    def with_value(**fields: Any) -> Dict[str, Any]:
        return {**request, **fields}

    cases: List[Tuple[List[object], Any]] = [
        (["fetch", "--repo", value, *scope, "--route", "cli"], request),
        (["fetch", *repo, "--op", value, "--route", "cli"], request),
        (["fetch", *repo, *scope, "--route", value], request),
        (["fetch", *repo, *scope, "--route", "cli", "--project", value], request),
        (["fetch", *repo, *scope, "--route", "cli", "--resources", value], request),
        (["fetch", *repo, *scope, "--route", "cli", "--languages", value], request),
        (["fetch", *repo, "--after", value], request),
        (
            ["fetch", *repo, *scope, "--route", "cli"],
            with_value(resources={"resources": [value]}),
        ),
        (
            ["fetch", *repo, *scope, "--route", "cli"],
            with_value(stats=[{"resource": value, "language": value}]),
        ),
        (
            ["fetch", *repo, *scope, "--route", "cli"],
            with_value(parse={"unparseable": [{"file": value}]}),
        ),
        (["check", "--fetch", value], {"files": []}),
        (
            ["check", "--fetch", fetched],
            {"files": [{"path": value, "bytes": 1, "sha256": value}]},
        ),
        (["diff", *repo, "--fetch", value, *scope], None),
        (["diff", *repo, "--fetch", fetched, "--op", value], None),
        (["diff", *repo, "--fetch", fetched, *scope, "--page", value], None),
        (
            ["diff", *repo, "--fetch", fetched, *scope, "--page", "1", "--file", value],
            None,
        ),
        (["diff", "--fetch", fetched, *scope, "--after", value], None),
        (["apply", *repo, "--fetch", value], None),
        (["apply", *repo, "--fetch", fetched, "--files", value], None),
        (["clean", "--fetch", value], None),
    ]
    for args, stdin in cases:
        result = run.run(*args, stdin=stdin)
        assert result.network == [] and result.started == 0, args
    assert _snapshot(shop.root) == before
