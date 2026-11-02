"""Unit tests for the sync skill's `sync_files.py`.

`fetch`'s scope: which resources, languages and files of `.tx/config` an
operation covers, and what it leaves out or is blocked on; the fetch folder,
with its CLI commands or `download_file` arguments; `check`; the two-way
compare; the push and pull `diff`, with the push commands and the pages;
`apply` and `clean`; and the check after a push.
The path rules themselves are `tx_config.resources`' tests. Each case calls
`main` in process on a repo in `tmp_path`, with the system temporary folder in
`tmp_path` too.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import ANY

import json_parser
import pytest
import sync_files
from evals.fakes import tx_main, txengine
from locale_entries import Entry
from script_result import run

from evals import fixtures, stubstate, workspace

CONFIG = """\
[main]
host = https://app.transifex.com

[o:eval-org:p:web-app:r:en-json]
file_filter = src/locales/<lang>.json
source_file = src/locales/en.json
source_lang = en
type = KEYVALUEJSON
"""

OTHER_PROJECT = """
[o:eval-org:p:mobile:r:strings-xml]
file_filter = res/values-<lang>/strings.xml
source_file = res/values/strings.xml
source_lang = en
type = ANDROID
"""

SECOND = """
[o:eval-org:p:web-app:r:admin-json]
file_filter = admin/<lang>.json
source_file = admin/en.json
source_lang = en
type = KEYVALUEJSON
"""

NEW = """
[o:eval-org:p:web-app:r:new-json]
file_filter = new/<lang>.json
source_file = new/en.json
source_lang = en
type = KEYVALUEJSON
"""

FILES = {"src/locales/en.json": '{"a": "A"}', "src/locales/fr.json": '{"a": "Á"}'}
ID = "web-app.en-json"
EN = "src/locales/en.json"

Result = Tuple[int, Dict[str, Any]]


def _request(
    resources: Optional[List[str]] = None,
    stats: Any = None,
    parse: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    slugs = ["en-json"] if resources is None else resources
    return {
        "resources": {"total_resources": len(slugs), "resources": slugs},
        "stats": stats or [],
        "parse": parse,
    }


def _row(language: str) -> Dict[str, Any]:
    # as the stats tools return it: no row names its resource
    return {
        "language": language,
        "translated_strings": 1,
        "reviewed_strings": 0,
        "total_strings": 1,
    }


@pytest.fixture(autouse=True)
def system_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The system temporary folder, outside the repo folder, for each test."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def repo(tmp_path: Path) -> Callable[..., Path]:
    """Write `.tx/config` (unless None) and `files` into a repo folder."""

    def make(
        config: Optional[str] = CONFIG, files: Optional[Dict[str, str]] = None
    ) -> Path:
        root = tmp_path / "repo"
        written = dict(FILES if files is None else files)
        if config is not None:
            written[".tx/config"] = config
        for name, text in written.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        root.mkdir(exist_ok=True)
        return root

    return make


@pytest.fixture
def fetch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Result]:
    """Run `fetch` on `root`; return the exit code and the printed JSON."""

    def call(
        root: Path,
        *args: str,
        op: Optional[str] = "push_source",
        route: Optional[str] = "mcp",
        request: Optional[Dict[str, Any]] = None,
    ) -> Result:
        argv = ["fetch", "--repo", str(root)]
        argv += [] if op is None else ["--op", op]
        argv += [] if route is None else ["--route", route]
        data = json.dumps(_request() if request is None else request)
        return _main(monkeypatch, capsys, [*argv, *args], data)

    return call


def _main(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: List[str],
    stdin: str,
) -> Result:
    monkeypatch.setattr(sys, "argv", ["sync_files.py", *args])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin.encode())))
    with pytest.raises(SystemExit) as exited:
        run(sync_files.main)
    code = exited.value.code
    assert isinstance(code, int)
    out = capsys.readouterr().out
    return code, json.loads(out)


def _ok(result: Result) -> Dict[str, Any]:
    code, value = result
    assert code == 0, value
    assert value["blocked"] is None
    return value


def _resource(result: Result) -> Dict[str, Any]:
    (found,) = _ok(result)["resources"]
    assert isinstance(found, dict)
    return found


@pytest.mark.parametrize(
    ("config", "op", "stats", "expected"),
    [
        (None, "push_source", [], {"blocked": "no-config", "resources": []}),
        (
            CONFIG + OTHER_PROJECT,
            "push_source",
            [],
            {"blocked": "several-projects", "resources": ["mobile", "web-app"]},
        ),
        (
            CONFIG + "minimum_perc = 50\n",
            "pull_translations",
            [_row("fr")],
            {"blocked": "resource-stats-needed", "resources": [ID]},
        ),
    ],
)
def test_blocked_results_make_no_folder(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
    config: Optional[str],
    op: str,
    stats: List[Dict[str, Any]],
    expected: Dict[str, Any],
) -> None:
    def no_folder(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("a blocked fetch made a folder")

    monkeypatch.setattr(tempfile, "mkdtemp", no_folder)
    request = _request(stats=stats)
    assert fetch(repo(config), op=op, request=request) == (0, expected)


def test_project_picks_one_of_several(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    result = _ok(fetch(repo(CONFIG + OTHER_PROJECT), "--project", "web-app"))
    assert (result["organization"], result["project"]) == ("eval-org", "web-app")
    assert [r["id"] for r in result["resources"]] == [ID]


def test_resources_narrow_the_scope(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo()
    result = _ok(fetch(root, "--resources", ID))
    assert [r["id"] for r in result["resources"]] == [ID]
    assert fetch(root, "--resources", " , ") == (
        1,
        {"error": "usage", "option": "--resources"},
    )


@pytest.mark.parametrize(
    ("route", "stats", "files"),
    [
        ("mcp", {"en-json": [_row("fr")]}, FILES),
        ("cli", [_row("fr")], FILES),
        # no language to pull: nothing to measure
        ("mcp", [], {"src/locales/en.json": "{}"}),
    ],
)
def test_minimum_perc_is_not_blocked(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    route: str,
    stats: Any,
    files: Dict[str, str],
) -> None:
    root = repo(CONFIG + "minimum_perc = 50\n", files)
    request = _request(stats=stats)
    result = fetch(root, op="pull_translations", route=route, request=request)
    assert _resource(result)["minimum_perc"] == 50


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        (
            "minimum_perc = 50\nreplace_edited_strings = true\nkeep_translations = Yes\n",
            (50, True, True),
        ),
        ("replace_edited_strings = off\n", (0, False, False)),
        ("", (0, False, False)),
        # the CLI ignores a `minimum_perc` that isn't a number
        ("minimum_perc = half\n", (0, False, False)),
    ],
)
def test_minimum_perc_and_push_keys_per_resource(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    keys: str,
    expected: Tuple[int, bool, bool],
) -> None:
    root = repo(CONFIG + keys + OTHER_PROJECT)
    found = _resource(fetch(root, "--project", "web-app"))
    names = ("minimum_perc", "replace_edited_strings", "keep_translations")
    assert tuple(found[name] for name in names) == expected


def test_a_push_key_the_cli_refuses_names_the_resource(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    assert fetch(repo(CONFIG + "keep_translations = maybe\n")) == (
        1,
        {"error": "bad .tx/config value", "resource": ID, "field": "keep_translations"},
    )


@pytest.mark.parametrize(
    ("keys", "name"),
    [("resource_name = Web strings\n", "Web strings"), ("", "en.json")],
)
def test_a_new_resource_is_named_on_a_push(
    repo: Callable[..., Path], fetch: Callable[..., Result], keys: str, name: str
) -> None:
    root = repo(CONFIG + keys)
    assert _resource(fetch(root, request=_request(resources=[])))["name"] == name
    assert "name" not in _resource(fetch(root))


def test_a_new_resource_is_left_out_of_a_pull(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    request = _request(resources=[], stats=[_row("fr")])
    result = _ok(fetch(repo(), op="pull_translations", request=request))
    assert result["resources"] == []
    assert result["left_out"] == [
        {"path": "src/locales/en.json", "reason": "new-resource"}
    ]


@pytest.mark.parametrize(
    ("op", "path"),
    [
        ("push_source", "src/locales/en.json"),
        ("pull_translations", "src/locales/fr.json"),
    ],
)
def test_a_file_over_an_mcp_limit_is_left_out_on_mcp_only(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
    op: str,
    path: str,
) -> None:
    assert sync_files.MCP_LIMIT_BYTES == 80_000_000
    monkeypatch.setattr(sync_files, "MCP_LIMIT_BYTES", 12)
    root = repo(files={**FILES, path: '{"a": "long enough"}'})
    request = _request(stats=[_row("fr")])
    on_mcp = _ok(fetch(root, op=op, request=request))
    assert on_mcp["left_out"] == [{"path": path, "reason": "over-limit"}]
    on_cli = _ok(fetch(root, op=op, route="cli", request=request))
    assert on_cli["left_out"] == []


def test_an_unparseable_file_is_left_out(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    parse = {"unparseable": [{"file": "src/locales/en.json", "errors": []}]}
    result = _ok(fetch(repo(), request=_request(parse=parse)))
    assert result["resources"] == []
    assert result["left_out"] == [
        {"path": "src/locales/en.json", "reason": "unparseable"}
    ]


def test_languages_without_names_are_the_files_on_disk(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(CONFIG + "lang_map = fr_FR: fr\n")
    pull = fetch(root, op="pull_translations", route="cli")
    assert _resource(pull)["languages"] == [
        {"remote": "fr_FR", "local": "fr", "path": "src/locales/fr.json"}
    ]
    # a push takes the source files only
    assert _resource(fetch(root))["languages"] == []


@pytest.mark.parametrize(
    ("names", "stats", "languages", "unknown"),
    [
        # a stats row's code, through the match key
        ("pt-br", [_row("pt_BR")], [("pt_BR", "pt_BR")], []),
        # a file on disk, and the source language, which no target holds
        ("FR,en", [], [("fr", "fr")], ["en"]),
        # `lang_map` both ways: its Transifex code and its local code
        ("de_DE,es", [], [("de_DE", "de"), ("es_ES", "es")], []),
        ("it", [_row("fr")], [], ["it"]),
        # the source language, even with a stats row, is no translation
        ("en", [_row("en")], [], ["en"]),
    ],
)
def test_named_languages_get_a_path_or_are_unknown(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    names: str,
    stats: List[Dict[str, Any]],
    languages: List[Tuple[str, str]],
    unknown: List[str],
) -> None:
    root = repo(CONFIG + "lang_map = de_DE: de, es_ES: es\n")
    request = _request(stats=stats)
    args = ("--languages", names)
    # the CLI route: no stats row leaves a language out
    op = "pull_translations"
    result = _ok(fetch(root, *args, op=op, route="cli", request=request))
    assert result["named_unknown"] == unknown
    assert result["resources"][0]["languages"] == [
        {"remote": remote, "local": local, "path": f"src/locales/{local}.json"}
        for remote, local in languages
    ]


@pytest.mark.parametrize(
    ("config", "op", "left_out"),
    [
        (CONFIG.replace("file_filter = src/", "file_filter = ../"), "push_source", EN),
        # the CLI would write an absolute path where it points, in the repo too
        (CONFIG.replace("source_file = src", "source_file = /src"), "push_source", EN),
        (CONFIG.replace("source_file = src/locales/en.json\n", ""), "push_source", ID),
        # a language whose local code leaves the folder: that file only
        (
            CONFIG + "lang_map = fr: ../../fr\n",
            "pull_translations",
            "src/locales/../../fr.json",
        ),
    ],
)
def test_an_unsafe_or_incomplete_entry_is_left_out(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    config: str,
    op: str,
    left_out: str,
) -> None:
    result = _ok(fetch(repo(config), op=op, request=_request(stats=[_row("fr")])))
    assert result["left_out"] == [{"path": left_out, "reason": ANY}]
    assert result["download_file"] == []


def test_a_path_the_guard_refuses_names_the_resource(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    config = CONFIG.replace("source_file = src/locales/en.json", "source_file = .env")
    assert fetch(repo(config)) == (
        1,
        {"error": "path refused", "resource": ID, "path": ".env", "code": "env-file"},
    )


def test_a_translation_only_config_error_keeps_the_source_in_a_push(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(CONFIG.replace("src/locales/<lang>.json", "src/locales/fr.json"))
    assert [r["id"] for r in _ok(fetch(root))["resources"]] == [ID]
    request = _request(stats=[_row("fr")])
    pulled = _ok(fetch(root, op="pull_translations", request=request))
    assert pulled["left_out"] == [{"path": EN, "reason": "no-lang"}]


def test_legacy_headers_name_no_organization(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    config = CONFIG.replace("[o:eval-org:p:web-app:r:en-json]", "[web-app.en-json]")
    assert fetch(repo(config)) == (1, {"error": "no organization"})


def test_an_mcp_pull_measures_each_resource_by_its_own_rows(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    files = {**FILES, "admin/en.json": '{"x": "X"}', "admin/fr.json": "{}"}
    root = repo(CONFIG + "minimum_perc = 50\n" + SECOND, files)
    # rows as `get_resource_language_stats` returns them, under each slug
    untranslated = {**_row("fr"), "translated_strings": 0}
    stats = {"en-json": [_row("fr")], "admin-json": [untranslated]}
    request = _request(resources=["en-json", "admin-json"], stats=stats)
    result = _ok(fetch(root, op="pull_translations", request=request))
    assert result["left_out"] == [
        {"path": "admin/fr.json", "reason": "no-translations"}
    ]
    (call,) = result["download_file"]
    assert [file["path"] for file in call["files"]] == ["tx/src/locales/fr.json"]


def test_diff_defaults_to_the_repo_of_the_fetch(
    repo: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repo(files={EN: '{"a": "A2"}'})
    folder = _push_fetch(root, {EN: '{"a": "A"}'})
    # where the CLI fetch line leaves a shell that keeps its folder
    monkeypatch.chdir(folder / "tx")
    args = ["diff", "--fetch", str(folder), "--op", "push_source"]
    code, value = _main(monkeypatch, capsys, args, "")
    assert (code, value["nothing"]) == (0, False)


def test_two_resources_in_scope_cannot_share_a_file(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(
        CONFIG + SECOND.replace("source_file = admin/", "source_file = src/locales/")
    )
    request = _request(resources=["en-json", "admin-json"])
    assert fetch(root, request=request) == (
        1,
        {"error": "shared path", "path": EN, "resources": [ID, "web-app.admin-json"]},
    )


def test_a_fetch_after_a_push_fetches_the_resources_it_created(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo()
    earlier = sync_files.fetch(root, "push_source", "cli", _request(resources=[]))
    assert "name" in earlier["resources"][0]
    # the listing read before the push, which lacks the created resource
    args = ("--after", earlier["fetch"])
    result = _ok(fetch(root, *args, op=None, route=None, request=_request([])))
    assert "name" not in result["resources"][0]
    assert result["commands"] == [ANY]


@pytest.mark.parametrize(
    ("args", "request_", "expected"),
    [
        (
            ["--resources", "web-app.other"],
            None,
            {"error": "unknown resource", "resource": "web-app.other"},
        ),
        (["--project", "shop"], None, {"error": "unknown project", "project": "shop"}),
        (
            ["--after", "nowhere"],
            None,
            {"error": "not a fetch folder", "path": "nowhere"},
        ),
        (
            [],
            {"resources": [], "stats": [], "parse": None},
            {"error": "bad input", "field": "resources"},
        ),
        (
            [],
            {**_request(), "stats": [{"language": 3}]},
            {"error": "bad input", "field": "stats"},
        ),
        (
            [],
            {**_request(), "parse": {"unparseable": [{}]}},
            {"error": "bad input", "field": "parse"},
        ),
    ],
)
def test_bad_input_names_the_field(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    args: List[str],
    request_: Optional[Dict[str, Any]],
    expected: Dict[str, Any],
) -> None:
    assert fetch(repo(), *args, request=request_) == (1, expected)


def test_the_fetch_folder_is_private_in_the_system_temp_folder(
    repo: Callable[..., Path], fetch: Callable[..., Result], system_temp: Path
) -> None:
    root = repo()
    result = _ok(fetch(root))
    folder = Path(result["fetch"])
    assert folder.parent == system_temp
    assert folder.name.startswith("transifex-sync-")
    if sys.platform != "win32":
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    record = json.loads((folder / "fetch.json").read_text(encoding="utf-8"))
    assert record == {**result, "op": "push_source", "repo": os.path.realpath(root)}


def test_a_temp_folder_inside_the_repo_is_refused(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = repo()
    inner = root / "tmp"
    inner.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(inner))
    assert fetch(root) == (1, {"error": "temp folder inside the repo"})
    assert list(inner.iterdir()) == []


@pytest.mark.parametrize(
    ("op", "pulls"),
    [
        ("push_source", [("-s -f", f"{ID},web-app.admin-json")]),
        # one command per set of languages: no resource gets another's
        (
            "pull_translations",
            [("-t -f -l fr", ID), ("-t -f -l de", "web-app.admin-json")],
        ),
    ],
)
def test_cli_commands_fetch_exactly_the_scope(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    op: str,
    pulls: List[Tuple[str, str]],
) -> None:
    files = {**FILES, "admin/en.json": "{}", "admin/de.json": "{}", "new/en.json": "{}"}
    root = repo(CONFIG + SECOND + NEW, files)
    request = _request(resources=["en-json", "admin-json"], stats=[_row("fr")])
    result = _ok(fetch(root, op=op, route="cli", request=request))
    tx = Path(result["fetch"]) / "tx"
    assert result["commands"] == [
        f"cd {shlex.quote(str(tx))} && tx pull {options} -r {ids}"
        for options, ids in pulls
    ]
    assert result["download_file"] is None
    for command in result["commands"]:
        words = shlex.split(command)
        assert words[:4] == ["cd", str(tx), "&&", "tx"]
        tx_main.parse_args(words[4:])
    assert (tx / ".tx" / "config").read_bytes() == (
        root / ".tx" / "config"
    ).read_bytes()


def test_download_file_calls_hold_25_files(repo: Callable[..., Path]) -> None:
    sections = "".join(
        f"\n[o:eval-org:p:web-app:r:r{i}]\nfile_filter = r{i}/<lang>.json\n"
        f"source_file = r{i}/en.json\nsource_lang = en\ntype = KEYVALUEJSON\n"
        for i in range(29)
    )
    slugs = ["en-json", *(f"r{i}" for i in range(29))]
    root = repo(CONFIG + sections)
    result = sync_files.fetch(root, "push_source", "mcp", _request(resources=slugs))
    calls = result["download_file"]
    assert result["commands"] is None
    assert [len(call["files"]) for call in calls] == [25, 5]
    assert {(c["organization"], c["project"], c["shell"]) for c in calls} == {
        ("eval-org", "web-app", "posix")
    }
    assert calls[0]["files"][0] == {
        "resource": "en-json",
        "language": None,
        "path": "tx/src/locales/en.json",
    }


def _counts(language: str, translated: int, total: int) -> Dict[str, Any]:
    return {**_row(language), "translated_strings": translated, "total_strings": total}


def test_a_pull_leaves_out_languages_as_tx_pull_would(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    codes = ("de", "es", "fr", "it", "pt")
    files = {**FILES, **{f"src/locales/{c}.json": "{}" for c in codes}}
    root = repo(CONFIG + "minimum_perc = 50\n", files)
    stats = [
        _counts("fr", 1, 1),
        _counts("de", 0, 4),
        _counts("it", 1, 4),
        # exactly the minimum is enough
        _counts("pt", 2, 4),
    ]
    request = _request(stats={"en-json": stats})
    on_mcp = _ok(fetch(root, op="pull_translations", request=request))
    assert on_mcp["left_out"] == [
        {"path": "src/locales/de.json", "reason": "no-translations"},
        {"path": "src/locales/es.json", "reason": "not-in-project"},
        {"path": "src/locales/it.json", "reason": "below-minimum"},
    ]
    assert on_mcp["download_file"][0]["files"] == [
        {"resource": "en-json", "language": c, "mode": "default", "path": f"tx/{p}"}
        for c, p in [("fr", "src/locales/fr.json"), ("pt", "src/locales/pt.json")]
    ]
    # the CLI measures the rest itself, but writes a language with no
    # translations, filled with the source text
    on_cli = _ok(fetch(root, op="pull_translations", route="cli", request=request))
    assert on_cli["left_out"] == [
        {"path": "src/locales/de.json", "reason": "no-translations"}
    ]
    assert "-l es,fr,it,pt " in on_cli["commands"][0]


def test_after_fetches_what_the_earlier_fetch_did(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(CONFIG + SECOND + OTHER_PROJECT)
    request = _request(resources=["en-json", "admin-json"])
    scope = ("--project", "web-app", "--resources", ID)
    earlier = _ok(fetch(root, *scope, route="cli", request=request))
    after = ("--after", earlier["fetch"])
    again = _ok(fetch(root, *after, op=None, route=None, request=request))
    assert again["fetch"] != earlier["fetch"]
    assert again["route"] == "cli"
    assert [r["id"] for r in again["resources"]] == [ID]


def test_check_compares_each_file_and_echoes_no_hash_or_content(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    system_temp: Path,
) -> None:
    folder = system_temp / "transifex-sync-x"
    content = {
        "a.json": b'{"a": "MARKER"}',
        "size.json": b"{}",
        "hash.json": b"{}",
        # over 1 MiB, so read in many chunks
        "big.bin": b"x" * (3 << 19),
        "big-changed.bin": b"x" * ((3 << 19) - 1) + b"y",
    }
    (folder / "tx").mkdir(parents=True)
    (folder / "fetch.json").write_text("{}", encoding="utf-8")
    for name, data in content.items():
        (folder / "tx" / name).write_bytes(data)

    def entry(path: str, data: bytes) -> Dict[str, Any]:
        return {
            "path": path,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    expected = [
        (entry("tx/a.json", content["a.json"]), None),
        (entry("tx/missing.json", b""), "missing"),
        (entry("tx/size.json", b"{ }"), "size"),
        (entry("tx/hash.json", b"[]"), "sha256"),
        (entry("tx/big.bin", content["big.bin"]), None),
        (entry("tx/big-changed.bin", content["big.bin"]), "sha256"),
        (entry(str(folder / "tx" / "a.json"), content["a.json"]), "outside-dir"),
        (entry("tx/../../a.json", content["a.json"]), "outside-dir"),
    ]
    stdin = json.dumps({"files": [file for file, _ in expected]})
    args = ["check", "--fetch", str(folder)]
    code, value = _main(monkeypatch, capsys, args, stdin)
    assert (code, value) == (
        0,
        {
            "ok": False,
            "files": [
                {"path": file["path"], "ok": reason is None, "reason": reason}
                for file, reason in expected
            ],
        },
    )
    printed = json.dumps(value)
    assert "MARKER" not in printed
    assert not any(file["sha256"] in printed for file, _ in expected)
    stdin = json.dumps({"files": [expected[0][0]]})
    assert _main(monkeypatch, capsys, args, stdin)[1]["ok"] is True
    (folder / "fetch.json").unlink()
    assert _main(monkeypatch, capsys, args, stdin) == (
        1,
        {"error": "not a fetch folder", "path": str(folder)},
    )


def _push_fetch(root: Path, transifex: Dict[str, str], **request: Any) -> Path:
    """A `push_source` fetch of `root`, holding `transifex` as Transifex's copy."""
    result = sync_files.fetch(root, "push_source", "cli", _request(**request))
    return _fill(Path(result["fetch"]), transifex)


def _pull_fetch(
    root: Path, transifex: Dict[str, str], languages: List[str], route: str = "cli"
) -> Path:
    """A `pull_translations` fetch of `languages`, holding `transifex`."""
    request = _request(stats=[_row(code) for code in languages])
    result = sync_files.fetch(
        root, "pull_translations", route, request, names=languages
    )
    return _fill(Path(result["fetch"]), transifex)


def _fill(folder: Path, transifex: Dict[str, str]) -> Path:
    for name, text in transifex.items():
        path = folder / "tx" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


@pytest.fixture
def diff(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Result]:
    """Run `diff --op <op>` on `root` and a fetch folder; read the result
    from the overflow file when it was too long to print."""

    def call(root: Path, folder: Path, *args: str, op: str = "push_source") -> Result:
        argv = ["diff", "--repo", str(root), "--fetch", str(folder)]
        argv += ["--op", op, *args]
        return _overflowed(_main(monkeypatch, capsys, argv, ""), folder)

    return call


def _overflowed(result: Result, folder: Path) -> Result:
    code, value = result
    if code == 0 and set(value) == {"file", "bytes", "counts"}:
        assert Path(value["file"]).parent == folder
        value = json.loads(Path(value["file"]).read_text(encoding="utf-8"))
    return code, value


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_compare_is_two_way() -> None:
    local = [
        Entry("a", "new"),
        Entry("p", plurals={"one": "1 file", "other": "%d files"}),
        Entry("same", "S\r\n"),
        Entry("only_local", "L"),
    ]
    remote = [
        Entry("a", "old"),
        Entry("p", plurals={"one": "1 file", "other": "%d file(s)"}),
        Entry("same", "S\n"),
        Entry("only_remote", "R"),
    ]
    assert sync_files.compare(local, remote) == {
        "added": [{"key": "only_local", "text": "L"}],
        "changed": [
            {"key": "a", "text": "new", "transifex": "old"},
            {
                "key": "p",
                "text": {"one": "1 file", "other": "%d files"},
                "transifex": {"one": "1 file", "other": "%d file(s)"},
            },
        ],
        "note_only": 0,
        "removed": ["only_remote"],
    }


@pytest.mark.parametrize(
    ("local", "remote", "note_only"),
    [
        # Transifex stores "\n" for a PO entry with no comments
        (None, "\n", 0),
        ("\n", None, 0),
        ("Shown on the home page", None, 1),
        ("Shown on the home page", "Shown on the start page", 1),
    ],
)
def test_a_note_only_change_and_a_missing_or_empty_note(
    local: Optional[str], remote: Optional[str], note_only: int
) -> None:
    found = sync_files.compare(
        [Entry("a", "A", note=local)], [Entry("a", "A", note=remote)]
    )
    assert (found["changed"], found["note_only"]) == ([], note_only)


def test_a_bilingual_source_compares_its_source_text() -> None:
    # a source XLIFF with no targets, against Transifex's copy with them
    # and a source PO's plural, whose msgstr[n] are empty
    local = [
        Entry("u1", source="Hello there"),
        Entry("u2", source="Bye"),
        Entry("u3", plurals={"0": "", "1": ""}, source="file", source_plural="files"),
    ]
    remote = [
        Entry("u1", "Hello", source="Hello"),
        Entry("u2", "Bye", source="Bye"),
        Entry(
            "u3",
            plurals={"0": "file", "1": "files"},
            source="file",
            source_plural="files",
        ),
    ]
    assert sync_files.compare(local, remote)["changed"] == [
        {"key": "u1", "text": "Hello there", "transifex": "Hello"}
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
def test_a_fetched_file_linked_outside_the_fetch_folder_is_refused(
    repo: Callable[..., Path], diff: Callable[..., Result], tmp_path: Path
) -> None:
    root = repo()
    folder = _push_fetch(root, {})
    (folder / "tx" / "src" / "locales").mkdir(parents=True)
    (folder / "tx" / "src" / "locales" / "en.json").symlink_to(
        root / "src" / "locales" / "fr.json"
    )
    code, value = diff(root, folder)
    assert (code, value["error"], value["path"]) == (
        1,
        "path refused",
        "tx/src/locales/en.json",
    )


def test_push_diff_previews_each_resource_with_both_commands(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = {
        "src/locales/en.json": '{"a": "A2", "b": "B", "c": "C"}',
        "new/en.json": '{"n": "N"}',
    }
    root = repo(CONFIG + "keep_translations = true\n" + NEW, local)
    transifex = {"src/locales/en.json": '{"a": "A", "c": "C", "d": "D"}'}
    folder = _push_fetch(root, transifex)

    def no_process(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("diff started a process")

    monkeypatch.setattr(subprocess, "Popen", no_process)
    monkeypatch.setattr(os, "system", no_process)
    code, value = diff(root, folder)
    unchanged = {
        "lines_more": 0,
        "removed_more": 0,
        "held": False,
        "replace": False,
        "whole": None,
        "translations_reset": 0,
        "empties": False,
    }

    def upload(path: str, **extra: Any) -> Dict[str, Any]:
        return {
            "path": path,
            "bytes": (root / path).stat().st_size,
            "sha256": _sha256(root / path),
            "i18n_format": "KEYVALUEJSON",
            **extra,
        }

    assert (code, value) == (
        0,
        {
            "project": "eval-org/web-app",
            "resources": [
                {
                    "id": "web-app.new-json",
                    "create": True,
                    "added": 1,
                    "changed": 0,
                    "removed": 0,
                    "note_only": 0,
                    "lines": [{"op": "+", "key": "n", "text": "N", "transifex": None}],
                    "removed_keys": [],
                    **unchanged,
                },
                {
                    "id": ID,
                    "create": False,
                    "added": 1,
                    "changed": 1,
                    "removed": 1,
                    "note_only": 0,
                    "lines": [
                        {"op": "~", "key": "a", "text": "A2", "transifex": "A"},
                        {"op": "+", "key": "b", "text": "B", "transifex": None},
                    ],
                    "removed_keys": ["d"],
                    **unchanged,
                },
            ],
            "left_out": [],
            "commands": {
                "cli": [f"tx push -s -f -r web-app.new-json,{ID}"],
                "mcp": {
                    "upload_source": [
                        {
                            "organization": "eval-org",
                            "project": "web-app",
                            "shell": "posix",
                            "files": [
                                {
                                    "resource": "new-json",
                                    **upload("new/en.json", name="en.json"),
                                    "replace_edited_strings": False,
                                    "keep_translations": False,
                                },
                                {
                                    "resource": "en-json",
                                    **upload("src/locales/en.json"),
                                    "replace_edited_strings": False,
                                    "keep_translations": True,
                                },
                            ],
                        }
                    ]
                },
            },
            "nothing": False,
        },
    )
    preview = json.loads((folder / "preview.json").read_text(encoding="utf-8"))
    assert preview["files"] == {
        "new/en.json": _sha256(root / "new/en.json"),
        "src/locales/en.json": _sha256(root / "src/locales/en.json"),
    }
    assert preview["resources"][ID] == {
        "added": [{"key": "b", "text": "B"}],
        "changed": [{"key": "a", "text": "A2", "transifex": "A"}],
        "removed": ["d"],
        "replace": False,
    }


@pytest.mark.parametrize(
    ("local", "args", "held", "cli"),
    [
        ('{"a": "A2"}', (), True, None),
        ('{"a": "A2"}', ("--replace-edited", ID), False, "--replace-edited-strings"),
        # no changed string: nothing in Transifex to replace
        ('{"a": "A", "b": "B"}', (), False, ""),
    ],
)
def test_a_config_replace_setting_holds_a_resource_with_changed_strings(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    local: str,
    args: Tuple[str, ...],
    held: bool,
    cli: Optional[str],
) -> None:
    files = {"src/locales/en.json": local}
    root = repo(CONFIG + "replace_edited_strings = true\n", files)
    folder = _push_fetch(root, {"src/locales/en.json": '{"a": "A"}'})
    code, value = diff(root, folder, *args)
    assert code == 0, value
    assert value["resources"][0]["held"] is held
    commands = value["commands"]
    if cli is None:
        assert commands == {"cli": [], "mcp": {"upload_source": []}}
        return
    assert commands["cli"] == [f"tx push -s -f -r {ID} {cli}".rstrip()]
    tx_main.parse_args(shlex.split(commands["cli"][0])[1:])
    (call,) = commands["mcp"]["upload_source"]
    assert call["files"][0]["replace_edited_strings"] is bool(cli)


@pytest.mark.parametrize(
    ("keep", "reset"), [("", 1), ("keep_translations = true\n", 0)]
)
def test_a_changed_string_loses_its_translations_unless_kept(
    repo: Callable[..., Path], diff: Callable[..., Result], keep: str, reset: int
) -> None:
    root = repo(CONFIG + keep, {EN: '{"a": "A2", "b": "B"}'})
    value = diff(root, _push_fetch(root, {EN: '{"a": "A", "b": "B"}'}))[1]
    assert value["resources"][0]["translations_reset"] == reset


@pytest.mark.parametrize(
    ("local", "empties"),
    [
        ("{}", True),
        # a string kept unchanged is no empty push, though one goes
        ('{"a": "A"}', False),
    ],
)
def test_a_push_that_empties_a_resource_waits_for_its_own_yes(
    repo: Callable[..., Path], diff: Callable[..., Result], local: str, empties: bool
) -> None:
    root = repo(files={EN: local})
    folder = _push_fetch(root, {EN: '{"a": "A", "b": "B"}'})
    value = diff(root, folder)[1]
    assert value["resources"][0]["empties"] is empties
    pushed = [] if empties else [f"tx push -s -f -r {ID}"]
    assert value["commands"]["cli"] == pushed
    allowed = diff(root, folder, "--allow-empty", ID)[1]
    assert allowed["commands"]["cli"] == [f"tx push -s -f -r {ID}"]


@pytest.mark.parametrize(
    ("approved", "held", "plain", "replaced"),
    [
        # en-json sets replace_edited_strings and has a changed string: held
        (None, True, ["web-app.admin-json"], []),
        # admin-json doesn't set it: approved, it is replaced all the same
        ("web-app.admin-json", True, [], ["web-app.admin-json"]),
        (f"{ID},web-app.admin-json", False, [], [f"web-app.admin-json,{ID}"]),
    ],
)
def test_the_replace_flag_goes_only_to_the_approved_resources(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    approved: Optional[str],
    held: bool,
    plain: List[str],
    replaced: List[str],
) -> None:
    config = CONFIG + "replace_edited_strings = true\n" + SECOND
    files = {EN: '{"a": "A2"}', "admin/en.json": '{"x": "X2"}'}
    root = repo(config, files)
    transifex = {EN: '{"a": "A"}', "admin/en.json": '{"x": "X"}'}
    folder = _push_fetch(root, transifex, resources=["en-json", "admin-json"])
    args = () if approved is None else ("--replace-edited", approved)
    value = diff(root, folder, *args)[1]
    assert [r["held"] for r in value["resources"]] == [False, held]
    replacing = {r["id"] for r in value["resources"] if r["replace"]}
    assert replacing == (set(approved.split(",")) if approved else set())
    assert value["commands"]["cli"] == [f"tx push -s -f -r {ids}" for ids in plain] + [
        f"tx push -s -f -r {ids} --replace-edited-strings" for ids in replaced
    ]


def test_a_resource_the_fetch_left_out_is_in_no_command(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    files = {**FILES, "admin/en.json": '{"x": "X"}'}
    root = repo(CONFIG + SECOND, files)
    parse = {"unparseable": [{"file": "admin/en.json", "errors": []}]}
    folder = _push_fetch(
        root,
        {"src/locales/en.json": "{}"},
        resources=["en-json", "admin-json"],
        parse=parse,
    )
    value = diff(root, folder)[1]
    assert [r["id"] for r in value["resources"]] == [ID]
    assert value["commands"]["cli"] == [f"tx push -s -f -r {ID}"]
    (call,) = value["commands"]["mcp"]["upload_source"]
    assert [f["path"] for f in call["files"]] == ["src/locales/en.json"]


def test_a_parser_that_fails_without_a_parse_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    raised: List[BaseException] = []

    def parser(path: Path) -> List[Entry]:
        raise raised[0]

    fmt = json_parser.KEYVALUE
    monkeypatch.setitem(sync_files._PARSERS, fmt, parser)
    side = (tmp_path / "en.json", "en.json")
    # nested deeper than Python's stack: a file that doesn't parse
    raised[:] = [RecursionError()]
    assert sync_files._compare_files(fmt, side, None)[1] == {"reason": "file-parse"}
    # a file that can't be read stops the compare, naming it
    raised[:] = [PermissionError()]
    with pytest.raises(SystemExit):
        sync_files._compare_files(fmt, side, None)
    assert json.loads(capsys.readouterr().out) == {
        "error": "cannot read the file",
        "path": "en.json",
    }


@pytest.mark.parametrize(
    ("section", "path", "text", "reason"),
    [
        # YAML the reader can't read: an anchor on a key
        (
            "type = YML\n",
            "src/locales/en.yml",
            "en:\n  &k a: b\n",
            "yaml-unsupported",
        ),
        ("type = PROPERTIES\n", "src/locales/en.properties", "a = A\n", "no-parser"),
    ],
)
def test_a_file_the_parsers_cant_read_is_sent_whole(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    section: str,
    path: str,
    text: str,
    reason: str,
) -> None:
    ext = path.rsplit(".", 1)[1]
    config = CONFIG.replace("type = KEYVALUEJSON\n", section).replace(
        ".json", f".{ext}"
    )
    root = repo(config, {path: text})
    value = diff(root, _push_fetch(root, {path: text}))[1]
    (found,) = value["resources"]
    assert (found["whole"], found["added"], found["lines"]) == (
        {"reason": reason},
        0,
        [],
    )
    assert value["commands"]["cli"] == [f"tx push -s -f -r {ID}"]
    assert len(value["commands"]["mcp"]["upload_source"]) == 1
    assert value["nothing"] is False


def _strings(count: int, text: str) -> str:
    return json.dumps({f"k{i:02}": f"{text} {i}" for i in range(count)})


def test_page_gives_the_lines_left_out_in_the_preview_order(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    long = "x" * 100
    local = {
        "admin/en.json": _strings(15, "new"),
        "src/locales/en.json": _strings(40, long),
    }
    root = repo(CONFIG + SECOND, local)
    transifex = {"admin/en.json": _strings(15, "old"), "src/locales/en.json": "{}"}
    folder = _push_fetch(root, transifex, resources=["en-json", "admin-json"])
    value = diff(root, folder)[1]
    first, second = value["resources"]
    assert (len(first["lines"]), first["lines_more"]) == (15, 0)
    assert (len(second["lines"]), second["lines_more"]) == (5, 35)
    assert second["lines"][0]["text"] == f"{long} 0"[:80]
    pages = [diff(root, folder, "--page", str(n))[1] for n in (1, 2, 3)]
    assert [(p["page"], p["pages"], len(p["lines"])) for p in pages] == [
        (1, 2, 50),
        (2, 2, 5),
        (3, 2, 0),
    ]
    every = [line for page in pages for line in page["lines"]]
    shown = [
        {"file": r_file, **line}
        for r_file, r in (("admin/en.json", first), ("src/locales/en.json", second))
        for line in r["lines"]
    ]
    assert every[:20] == shown
    assert [line["key"] for line in every[20:]] == [f"k{i:02}" for i in range(5, 40)]
    one_file = diff(root, folder, "--page", "1", "--file", "src/locales/en.json")[1]
    assert one_file["lines"] == every[15:]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--page", "0"], {"error": "usage", "option": "--page"}),
        (["--file", "admin/en.json"], {"error": "usage", "option": "--file"}),
        (
            ["--page", "1", "--file", "a.json"],
            {"error": "unknown file", "path": "a.json"},
        ),
    ],
)
def test_bad_diff_options_name_the_option_or_path(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    args: List[str],
    expected: Dict[str, Any],
) -> None:
    root = repo()
    assert diff(root, _push_fetch(root, {"src/locales/en.json": "{}"}), *args) == (
        1,
        expected,
    )


@pytest.mark.parametrize(
    ("args", "op", "expected"),
    [
        (
            ["--replace-edited", ID],
            "pull_translations",
            {"error": "usage", "option": "--replace-edited"},
        ),
        (
            ["--replace-edited", "web-app.other"],
            "push_source",
            {"error": "unknown resource", "resource": "web-app.other"},
        ),
        (
            ["--allow-empty", ID],
            "pull_translations",
            {"error": "usage", "option": "--allow-empty"},
        ),
        (
            ["--page", "1", "--file", "a.json"],
            "pull_translations",
            {"error": "unknown file", "path": "a.json"},
        ),
    ],
)
def test_bad_diff_options_of_either_op_name_the_option(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    args: List[str],
    op: str,
    expected: Dict[str, Any],
) -> None:
    root = repo()
    if op == "push_source":
        folder = _push_fetch(root, {EN: "{}"})
    else:
        folder = _pull_fetch(root, {}, ["fr"])
    assert diff(root, folder, *args, op=op) == (1, expected)


@pytest.mark.parametrize(
    ("local", "transifex", "reason"),
    [
        ('{"a": "A2"}', None, "not-fetched"),
        (None, '{"a": "A"}', "missing"),
        # Transifex refuses a source file that doesn't parse
        ('{"a": ', '{"a": "A"}', "file-parse"),
    ],
)
def test_a_source_file_the_push_cannot_send_is_left_out_and_named(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    local: Optional[str],
    transifex: Optional[str],
    reason: str,
) -> None:
    root = repo(files={} if local is None else {EN: local})
    value = diff(root, _push_fetch(root, {} if transifex is None else {EN: transifex}))[
        1
    ]
    assert value["left_out"] == [{"path": EN, "reason": reason}]
    assert (value["resources"], value["nothing"]) == ([], True)
    assert value["commands"]["cli"] == []


def test_pull_diff_lists_each_replaced_and_dropped_string(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    local = {
        "src/locales/en.json": '{"a": "A", "b": "B", "c": "C", "d": "D", "e": "E"}',
        "src/locales/fr.json": '{"a": "Local", "b": "Same", "c": "Only local", '
        '"e": "Ê"}',
        "src/locales/es.json": '{"a": "A"}',
    }
    root = repo(CONFIG, local)
    transifex = {
        # e is untranslated in Transifex: it holds the source text
        "src/locales/fr.json": '{"a": "Transifex", "b": "Same", "d": "New", "e": "E"}',
        "src/locales/de.json": '{"a": "Ä"}',
        "src/locales/es.json": '{"a": ',
    }
    folder = _pull_fetch(root, transifex, ["de", "es", "fr"])
    assert diff(root, folder, op="pull_translations") == (
        0,
        {
            "files": [
                {
                    "path": "src/locales/de.json",
                    "language": "de",
                    "action": "create",
                    "changes": 1,
                    "untranslated": 0,
                    "lines": [{"key": "a", "local": None, "transifex": "Ä"}],
                    "lines_more": 0,
                },
                {
                    "path": "src/locales/fr.json",
                    "language": "fr",
                    "action": "write",
                    "changes": 4,
                    "untranslated": 1,
                    "lines": [
                        {"key": "a", "local": "Local", "transifex": "Transifex"},
                        {"key": "c", "local": "Only local", "transifex": None},
                        {"key": "d", "local": None, "transifex": "New"},
                        {
                            "key": "e",
                            "local": "Ê",
                            "transifex": "E",
                            "untranslated": True,
                        },
                    ],
                    "lines_more": 0,
                },
            ],
            "whole": [{"path": "src/locales/es.json", "reason": "file-parse"}],
            "left_out": [],
            "nothing": False,
        },
    )
    preview = json.loads((folder / "preview.json").read_text(encoding="utf-8"))
    assert preview == {
        "op": "pull_translations",
        "files": {
            "src/locales/de.json": None,
            "src/locales/es.json": _sha256(root / "src/locales/es.json"),
            "src/locales/fr.json": _sha256(root / "src/locales/fr.json"),
        },
    }


def test_pull_diff_shows_20_lines_in_a_stable_order_and_pages_the_rest(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    long = "x" * 100
    local = {
        "src/locales/en.json": "{}",
        "src/locales/de.json": _strings(40, long),
        "src/locales/fr.json": _strings(15, "local"),
    }
    root = repo(CONFIG, local)
    transifex = {
        "src/locales/de.json": _strings(40, "transifex"),
        "src/locales/fr.json": _strings(15, "transifex"),
    }
    folder = _pull_fetch(root, transifex, ["fr", "de"])
    value = diff(root, folder, op="pull_translations")[1]
    assert diff(root, folder, op="pull_translations")[1] == value
    first, second = value["files"]
    assert (len(first["lines"]), first["lines_more"]) == (20, 20)
    assert (len(second["lines"]), second["lines_more"]) == (0, 15)
    assert first["lines"][0]["local"] == f"{long} 0"[:80]
    pages = [
        diff(root, folder, "--page", str(n), op="pull_translations")[1] for n in (1, 2)
    ]
    assert [(p["page"], p["pages"], len(p["lines"])) for p in pages] == [
        (1, 2, 50),
        (2, 2, 5),
    ]
    every = [line for page in pages for line in page["lines"]]
    assert every[:20] == [{"file": first["path"], **line} for line in first["lines"]]
    assert [(line["file"], line["key"]) for line in every[20:]] == [
        ("src/locales/de.json", f"k{i:02}") for i in range(20, 40)
    ] + [("src/locales/fr.json", f"k{i:02}") for i in range(15)]
    args = ("--page", "1", "--file", "src/locales/fr.json")
    assert diff(root, folder, *args, op="pull_translations")[1]["lines"] == every[40:]


def test_pull_diff_with_nothing_to_change(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    es = '{"a": "A"}'
    root = repo(files={**FILES, "src/locales/es.json": es})
    # Spanish byte for byte; French with the same strings as Transifex renders
    # them; no German file fetched: the CLI skips a language with no
    # translations, as an MCP fetch leaves out a rejected download
    transifex = {"src/locales/fr.json": '{\n  "a": "Á"\n}\n', "src/locales/es.json": es}
    folder = _pull_fetch(root, transifex, ["de", "es", "fr"])
    assert diff(root, folder, op="pull_translations") == (
        0,
        {
            "files": [],
            "whole": [],
            "left_out": [{"path": "src/locales/de.json", "reason": "not-fetched"}],
            "nothing": True,
        },
    )


def test_a_built_work_in_progress_shop_previews_both_ways(
    tmp_path: Path, diff: Callable[..., Result]
) -> None:
    root = tmp_path / "shop"
    (tmp_path / "home").mkdir()
    env = workspace.git_env(os.environ, tmp_path / "home")
    workspace.build_repo(fixtures.ROOT, "shop-linked-wip", root, env)
    state, problems = stubstate.resolve("shop-linked-wip", fixtures.ROOT)
    assert problems == []
    (resource,) = state["organizations"][0]["projects"][0]["resources"]

    def rendered(language: Optional[str]) -> Dict[str, str]:
        path = f"src/locales/{language or 'en'}.json"
        return {path: txengine.render(resource, language, "default").decode()}

    # keys as the file shows them, though the parser escapes a dot as Transifex does
    push = diff(root, _push_fetch(root, rendered(None)))[1]
    assert [line for line in push["resources"][0]["lines"] if line["op"] == "~"] == [
        {"op": "~", "key": "nav.home", "text": "Home", "transifex": "Home page"}
    ]
    folder = _pull_fetch(root, rendered("fr"), ["fr"])
    pull = diff(root, folder, op="pull_translations")
    (french,) = pull[1]["files"]
    assert french["lines"] == [
        {"key": "checkout.title", "local": "Checkout", "transifex": "Paiement"},
        {
            "key": "greeting",
            "local": "Salut, {name} !",
            "transifex": "Bonjour, {name} !",
        },
    ]


NESTED = """\
[main]
host = https://app.transifex.com

[o:eval-org:p:web-app:r:en-json]
file_filter = locales/<lang>/app.json
source_file = locales/en/app.json
source_lang = en
type = KEYVALUEJSON
"""

FR, DE = "locales/fr/app.json", "locales/de/app.json"


@pytest.fixture
def apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Result]:
    """Run `apply` on `root` and a fetch folder."""

    def call(root: Path, folder: Path, *args: str) -> Result:
        argv = ["apply", "--repo", str(root), "--fetch", str(folder), *args]
        return _main(monkeypatch, capsys, argv, "")

    return call


def _previewed(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> Tuple[Path, Path]:
    """A repo with a French file, and a pull of French and a new German file,
    previewed."""
    root = repo(NESTED, {"locales/en/app.json": '{"a": "A"}', FR: '{"a": "Local"}'})
    transifex = {FR: '{"a": "Transifex"}', DE: '{"a": "Ä"}'}
    folder = _pull_fetch(root, transifex, ["de", "fr"])
    # bytes no parser re-renders
    (folder / "tx" / FR).write_bytes(b'{"a": "Transifex"}\r\n\xef\xbb\xbf')
    assert diff(root, folder, op="pull_translations")[0] == 0
    return root, folder


def test_apply_writes_the_fetched_bytes_and_removes_the_fetch_folder(
    repo: Callable[..., Path], diff: Callable[..., Result], apply: Callable[..., Result]
) -> None:
    root, folder = _previewed(repo, diff)
    fetched = {path: (folder / "tx" / path).read_bytes() for path in (FR, DE)}
    assert apply(root, folder) == (0, {"written": [FR], "created": [DE], "skipped": []})
    assert {path: (root / path).read_bytes() for path in (FR, DE)} == fetched
    assert not folder.exists()


def test_apply_names_a_file_it_cannot_write_and_writes_the_rest(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    apply: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, folder = _previewed(repo, diff)
    replace = os.replace

    def full_disk(source: Any, target: Any) -> None:
        if Path(target).parent.name == "de":
            raise OSError("no space left")
        replace(source, target)

    monkeypatch.setattr(os, "replace", full_disk)
    assert apply(root, folder) == (
        0,
        {
            "written": [FR],
            "created": [],
            "skipped": [{"path": DE, "reason": "write-failed"}],
        },
    )
    # the temporary copy beside the target is removed
    assert list((root / DE).parent.iterdir()) == []
    assert folder.is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_apply_keeps_a_file_mode_and_gives_a_new_file_the_default_one(
    repo: Callable[..., Path], diff: Callable[..., Result], apply: Callable[..., Result]
) -> None:
    root, folder = _previewed(repo, diff)
    (root / FR).chmod(0o640)
    mask = os.umask(0o022)
    try:
        assert apply(root, folder)[0] == 0
    finally:
        os.umask(mask)
    assert stat.S_IMODE((root / FR).stat().st_mode) == 0o640
    assert stat.S_IMODE((root / DE).stat().st_mode) == 0o644


def _write(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}", encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "path", "reason", "written", "created"),
    [
        (lambda root, folder: _write(root / FR), FR, "changed-since-preview", [], [DE]),
        (lambda root, folder: _write(root / DE), DE, "changed-since-preview", [FR], []),
        (
            lambda root, folder: (folder / "tx" / DE).unlink(),
            DE,
            "not-fetched",
            [FR],
            [],
        ),
    ],
)
def test_apply_skips_a_file_and_keeps_the_fetch_folder(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    apply: Callable[..., Result],
    change: Callable[[Path, Path], Any],
    path: str,
    reason: str,
    written: List[str],
    created: List[str],
) -> None:
    root, folder = _previewed(repo, diff)
    change(root, folder)
    before = (root / path).read_bytes() if (root / path).exists() else None
    assert apply(root, folder) == (
        0,
        {
            "written": written,
            "created": created,
            "skipped": [{"path": path, "reason": reason}],
        },
    )
    assert ((root / path).read_bytes() if (root / path).exists() else None) == before
    assert (folder / "fetch.json").is_file()


def test_apply_files_writes_only_those(
    repo: Callable[..., Path], diff: Callable[..., Result], apply: Callable[..., Result]
) -> None:
    root, folder = _previewed(repo, diff)
    assert apply(root, folder, "--files", DE) == (
        0,
        {"written": [], "created": [DE], "skipped": []},
    )
    assert (root / FR).read_text(encoding="utf-8") == '{"a": "Local"}'
    assert not folder.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
@pytest.mark.parametrize(
    ("target", "code"),
    [
        ("../outside/fr.json", "outside-repo"),
        ("link/fr.json", "symlinked-folder"),
        ("out.json", "symlink-outside"),
        # a link inside the repo: writing it would change the file it names
        ("in.json", "symlink"),
    ],
)
def test_apply_refuses_a_target_outside_the_repo_and_writes_nothing(
    tmp_path: Path,
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    apply: Callable[..., Result],
    target: str,
    code: str,
) -> None:
    root, folder = _previewed(repo, diff)
    (tmp_path / "outside").mkdir()
    (root / "link").symlink_to(tmp_path / "outside", target_is_directory=True)
    (root / "out.json").symlink_to(tmp_path / "outside" / "fr.json")
    (root / "in.json").symlink_to(root / FR)
    (folder / "preview.json").write_text(
        json.dumps({"op": "pull_translations", "files": {FR: None, target: None}})
    )
    assert apply(root, folder) == (
        1,
        {"error": "path refused", "path": target, "code": code},
    )
    assert list((tmp_path / "outside").iterdir()) == []
    assert (root / FR).read_text(encoding="utf-8") == '{"a": "Local"}'


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--files", "a.json"], {"error": "unknown file", "path": "a.json"}),
        (["--files", ""], {"error": "usage", "option": "--files"}),
    ],
)
def test_bad_apply_options_name_the_option_or_path(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    apply: Callable[..., Result],
    args: List[str],
    expected: Dict[str, Any],
) -> None:
    root, folder = _previewed(repo, diff)
    assert apply(root, folder, *args) == (1, expected)


@pytest.mark.parametrize("op", ["pull_translations", "push_source"])
def test_apply_refuses_a_fetch_with_no_pull_preview(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    apply: Callable[..., Result],
    op: str,
) -> None:
    root = repo()
    if op == "push_source":
        folder = _push_fetch(root, {"src/locales/en.json": "{}"})
        assert diff(root, folder)[0] == 0
    else:
        folder = _pull_fetch(root, {}, ["fr"])
    assert apply(root, folder) == (1, {"error": "no pull preview", "path": str(folder)})


def test_clean_removes_a_fetch_folder(
    repo: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    folder = _pull_fetch(repo(), {"src/locales/fr.json": "{}"}, ["fr"])
    assert _main(monkeypatch, capsys, ["clean", "--fetch", str(folder)], "") == (
        0,
        {"removed": str(folder)},
    )
    assert not folder.exists()


@pytest.mark.parametrize("moved", [False, True])
def test_clean_refuses_a_folder_fetch_did_not_make(
    tmp_path: Path,
    repo: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    moved: bool,
) -> None:
    folder = _pull_fetch(repo(), {"src/locales/fr.json": "{}"}, ["fr"])
    if moved:
        # a `fetch.json` outside the temporary folder, as a repo could hold
        other = folder.rename(tmp_path / "other")
    else:
        other = folder
        (other / "fetch.json").unlink()
    assert _main(monkeypatch, capsys, ["clean", "--fetch", str(other)], "") == (
        1,
        {"error": "not a fetch folder", "path": str(other)},
    )
    assert other.is_dir()


LOCAL = '{"n": "N", "ch": "New", "same": "S"}'
BEFORE = '{"ch": "Old", "gone": "G", "same": "S"}'


@pytest.fixture
def after(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Result]:
    """Run `diff --after` on the earlier push fetch and the new one."""

    def call(earlier: Path, again: Path, *args: str, op: str = "push_source") -> Result:
        argv = ["diff", "--fetch", str(again), "--op", op, "--after", str(earlier)]
        return _overflowed(_main(monkeypatch, capsys, [*argv, *args], ""), again)

    return call


def _pushed(
    root: Path, diff: Callable[..., Result], transifex: str
) -> Tuple[Path, Path]:
    """A previewed push of `root`, and the fetch after it holding `transifex`."""
    earlier = _push_fetch(root, {EN: BEFORE})
    assert diff(root, earlier)[0] == 0
    return earlier, _push_fetch(root, {EN: transifex})


def _found(expected: int, found: int) -> Dict[str, int]:
    return {"expected": expected, "found": found}


@pytest.mark.parametrize(
    ("transifex", "found", "kept", "not_applied"),
    [
        # every string holds what the preview said
        ('{"n": "N", "ch": "New", "same": "S"}', (1, 1, 1), [], []),
        # Transifex kept the text its editor had, which the preview showed
        ('{"n": "N", "ch": "Old", "same": "S"}', (1, 1, 1), ["ch"], []),
        (
            '{"ch": "New", "same": "S"}',
            (0, 1, 1),
            [],
            [{"key": "n", "expected": "N", "found": None}],
        ),
        (
            '{"n": "N", "ch": "Other", "same": "S"}',
            (1, 0, 1),
            [],
            [{"key": "ch", "expected": "New", "found": "Other"}],
        ),
        (
            '{"n": "N", "ch": "New", "gone": "G"}',
            (1, 1, 0),
            [],
            [{"key": "gone", "expected": None, "found": "G"}],
        ),
    ],
    ids=["all-held", "kept", "added-missing", "changed-other", "removed-still-there"],
)
def test_after_reports_what_transifex_holds_per_resource(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    after: Callable[..., Result],
    transifex: str,
    found: Tuple[int, int, int],
    kept: List[str],
    not_applied: List[Dict[str, Any]],
) -> None:
    root = repo(files={EN: LOCAL})
    earlier, again = _pushed(root, diff, transifex)
    assert after(earlier, again) == (
        0,
        {
            "ok": not not_applied,
            "resources": [
                {
                    "id": ID,
                    "added": _found(1, found[0]),
                    "changed": _found(1, found[1]),
                    "removed": _found(1, found[2]),
                    "kept": kept,
                    "not_applied": not_applied,
                    "not_applied_more": 0,
                }
            ],
        },
    )


def test_after_lists_20_strings_not_applied_with_texts_cut(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    text = "x" * 100
    local = json.dumps({f"k{n:02}": text for n in range(25)})
    root = repo(files={EN: local})
    earlier, again = _pushed(root, diff, "{}")
    (resource,) = after(earlier, again)[1]["resources"]
    assert resource["added"] == _found(25, 0)
    assert [item["key"] for item in resource["not_applied"]] == [
        f"k{n:02}" for n in range(20)
    ]
    assert {item["expected"] for item in resource["not_applied"]} == {text[:80]}
    assert resource["not_applied_more"] == 5


def test_after_a_replace_the_old_text_is_not_applied(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    root = repo(files={EN: LOCAL})
    earlier = _push_fetch(root, {EN: BEFORE})
    assert diff(root, earlier, "--replace-edited", ID)[0] == 0
    again = _push_fetch(root, {EN: '{"n": "N", "ch": "Old", "same": "S"}'})
    value = after(earlier, again)[1]
    (resource,) = value["resources"]
    assert (value["ok"], resource["kept"], resource["not_applied"]) == (
        False,
        [],
        [{"key": "ch", "expected": "New", "found": "Old"}],
    )


@pytest.mark.parametrize(
    ("section", "path", "fetched", "expected"),
    [
        # not in Transifex after the push: not confirmed
        ("", EN, False, {"not_fetched": True}),
        # sent whole: no string to check
        (
            "type = PROPERTIES\n",
            "src/locales/en.properties",
            True,
            {"whole": {"reason": "no-parser"}},
        ),
        # pushed string by string, but Transifex's copy doesn't parse
        ("", EN, True, {"unreadable": "file-parse"}),
    ],
)
def test_after_names_a_resource_it_cannot_check(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    after: Callable[..., Result],
    section: str,
    path: str,
    fetched: bool,
    expected: Dict[str, Any],
) -> None:
    config = CONFIG.replace("type = KEYVALUEJSON\n", section or "type = KEYVALUEJSON\n")
    config = config.replace(".json", "." + path.rsplit(".", 1)[1])
    root = repo(config, {path: "a = A\n" if section else LOCAL})
    earlier = _push_fetch(root, {path: "a = B\n" if section else BEFORE})
    assert diff(root, earlier)[0] == 0
    again = _push_fetch(root, {path: "a = A\n"} if fetched else {})
    value = after(earlier, again)[1]
    assert value == {
        "ok": "whole" in expected,
        "resources": [{"id": ID, **expected}],
    }


def test_after_checks_no_resource_a_held_one_left_out(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    root = repo(CONFIG + "replace_edited_strings = true\n", {EN: LOCAL})
    earlier, again = _pushed(root, diff, BEFORE)
    assert after(earlier, again) == (0, {"ok": True, "resources": []})


@pytest.mark.parametrize(
    ("args", "op", "expected"),
    [
        (["--page", "1"], "push_source", {"error": "usage", "option": "--page"}),
        (["--file", EN], "push_source", {"error": "usage", "option": "--file"}),
        (["--repo", "."], "push_source", {"error": "usage", "option": "--repo"}),
        (
            ["--replace-edited", ID],
            "push_source",
            {"error": "usage", "option": "--replace-edited"},
        ),
        (
            ["--allow-empty", ID],
            "push_source",
            {"error": "usage", "option": "--allow-empty"},
        ),
        ([], "pull_translations", {"error": "usage", "option": "--op"}),
    ],
)
def test_after_refuses_options_it_does_not_take(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    after: Callable[..., Result],
    args: List[str],
    op: str,
    expected: Dict[str, Any],
) -> None:
    root = repo(files={EN: LOCAL})
    earlier, again = _pushed(root, diff, BEFORE)
    assert after(earlier, again, *args, op=op) == (1, expected)


def test_after_needs_the_earlier_fetch_to_hold_a_push_preview(
    repo: Callable[..., Path], tmp_path: Path, after: Callable[..., Result]
) -> None:
    root = repo(files={EN: LOCAL})
    earlier, again = _push_fetch(root, {EN: BEFORE}), _push_fetch(root, {EN: BEFORE})
    assert after(earlier, again) == (
        1,
        {"error": "no push preview", "path": str(earlier)},
    )
    assert after(tmp_path, again) == (
        1,
        {"error": "not a fetch folder", "path": str(tmp_path)},
    )


def _stats(language: str, done: int, total: int) -> Dict[str, Any]:
    return {
        **_row(language),
        "translated_strings": done,
        "reviewed_strings": done,
        "total_strings": total,
    }


def test_progress_sums_the_resources_and_rounds_half_up(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = {
        "a": [_stats("de", 1, 4), _stats("fr", 1, 8), _stats("ja", 0, 0)],
        "b": [_stats("de", 2, 4)],
    }
    code, value = _main(monkeypatch, capsys, ["progress"], json.dumps({"stats": rows}))
    assert (code, value["summary"]) == (0, "de 38% (3/8), fr 13% (1/8), ja 0% (0/0)")
    assert value["languages"][0] == {
        "language": "de",
        "percent": 38,
        "translated": 3,
        "reviewed": 3,
        "total": 8,
    }
    assert _main(monkeypatch, capsys, ["progress"], "{}") == (
        1,
        {"error": "bad input", "field": "stats"},
    )
    project = [_stats("de", 1, 2)]
    code, value = _main(
        monkeypatch, capsys, ["progress"], json.dumps({"stats": project})
    )
    assert (code, value["summary"]) == (0, "de 50% (1/2)")


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
@pytest.mark.parametrize("op", ["push_source", "pull_translations"])
def test_a_locale_file_linked_to_another_repo_file_is_left_out(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    root = repo(files={**FILES, "config/secrets.json": '{"key": "s3cret"}'})
    linked = EN if op == "push_source" else "src/locales/fr.json"
    (root / linked).unlink()
    (root / linked).symlink_to(root / "config" / "secrets.json")
    request = _request(stats=[_row("fr")])
    result = _ok(fetch(root, op=op, request=request))
    assert result["left_out"] == [{"path": linked, "reason": "symlink"}]
    assert result["download_file"] == []


@pytest.mark.parametrize(
    ("second", "op"),
    [
        # a translation of one resource is the source file of another
        (SECOND + "trans.de = src/locales/en.json\n", "pull_translations"),
        # two files that differ only by case are one on a case-insensitive disk
        (
            SECOND.replace(
                "source_file = admin/en.json", "source_file = src/locales/EN.json"
            ),
            "push_source",
        ),
    ],
)
def test_two_resources_cannot_share_a_file_on_any_disk(
    repo: Callable[..., Path], fetch: Callable[..., Result], second: str, op: str
) -> None:
    files = {**FILES, "src/locales/EN.json": "{}", "admin/en.json": "{}"}
    root = repo(CONFIG + second, files)
    request = _request(resources=["en-json", "admin-json"], stats=[_row("de")])
    code, value = fetch(root, op=op, request=request)
    assert (code, value["error"]) == (1, "shared path")


@pytest.mark.parametrize(
    ("value", "minimum"), [("50", 50), ("050", 50), (" 50", 50), ("0x10", 0), ("x", 0)]
)
def test_minimum_perc_is_read_as_a_decimal_number(value: str, minimum: int) -> None:
    assert sync_files._minimum({"minimum_perc": value}) == minimum


@pytest.mark.parametrize(
    ("local", "empties"), [("", True), ("\n  \n", True), ("a = A\n", False)]
)
def test_an_emptied_file_sent_whole_waits_for_its_own_yes(
    repo: Callable[..., Path], diff: Callable[..., Result], local: str, empties: bool
) -> None:
    path = "src/locales/en.properties"
    config = CONFIG.replace("type = KEYVALUEJSON\n", "type = PROPERTIES\n").replace(
        ".json", ".properties"
    )
    root = repo(config, {path: local})
    value = diff(root, _push_fetch(root, {path: "a = A\nb = B\n"}))[1]
    assert value["resources"][0]["empties"] is empties
    assert value["commands"]["cli"] == ([] if empties else [f"tx push -s -f -r {ID}"])
