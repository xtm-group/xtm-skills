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
import itertools
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import ANY

import json_parser
import locale_check
import pytest
import sync_files
from evals.fakes import tx_main, txengine
from evals.stubs import transifex_transfers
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
# the operations that fetch translation files
TRANSLATION_OPS = ("pull_translations", "push_translations")


def _request(
    resources: Optional[List[str]] = None,
    stats: Any = None,
    parse: Optional[Dict[str, Any]] = None,
    languages: Optional[List[str]] = None,
) -> Dict[str, Any]:
    slugs = ["en-json"] if resources is None else resources
    return {
        "resources": {"total_resources": len(slugs), "resources": slugs},
        # the project's target languages, which a translation push reads
        "languages": ["fr"] if languages is None else languages,
        "stats": stats or [],
        # a parse check that found nothing: a translation push needs one
        "parse": {"unparseable": []} if parse is None else parse,
    }


def _row(language: str, **counts: int) -> Dict[str, Any]:
    """A stats row: one string, translated and not reviewed, unless `counts` say."""
    # as the stats tools return it: no row names its resource
    return {
        "language": language,
        "translated_strings": 1,
        "reviewed_strings": 0,
        "total_strings": 1,
        **counts,
    }


def _read(request: Dict[str, Any]) -> Dict[str, Any]:
    """`request` as `fetch` gets it from stdin: each stats row tagged with its
    resource, None for the project's."""
    return {**request, "stats": sync_files._rows(request["stats"])}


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
        # no row tells whether the push overwrites reviewed strings
        (
            CONFIG,
            "push_translations",
            [],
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
    ("config", "where"),
    [
        # a line with no key, in a resource's section
        (CONFIG + "not a key line\n", {"line": 9, "resource": ID}),
        (CONFIG.replace("host =", "host\nhost ="), {"line": 2}),
        ("type = x\n" + CONFIG, {"line": 1, "field": "type"}),
        ("[DEFAULT]\ntrans.fr = x\n" + CONFIG, {"line": 2, "field": "trans.fr"}),
        # text that isn't a known key may be a secret: only its line
        ("stray = x\n" + CONFIG, {"line": 1}),
        ("c2VjcmV0LXRva2VuLXZhbHVlLTEyMzQ1Njc4OQ==\n" + CONFIG, {"line": 1}),
        ("ghp_abc123:\n" + CONFIG, {"line": 1}),
        # a section name that isn't a resource id: never its text
        (CONFIG + "[web-strings]\n", {"line": 9}),
    ],
)
def test_a_config_the_cli_cant_read_names_where(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    config: str,
    where: Dict[str, Any],
) -> None:
    assert fetch(repo(config)) == (1, {"error": "bad .tx/config", **where})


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


@pytest.mark.parametrize("route", ["cli", "mcp"])
def test_an_empty_resource_is_not_downloaded_on_a_source_push(
    repo: Callable[..., Path], fetch: Callable[..., Result], route: str
) -> None:
    # Transifex can't export a resource with no strings
    request = {**_request(), "no_strings": ["en-json"]}
    result = _ok(fetch(repo(), route=route, request=request))
    (resource,) = result["resources"]
    assert resource["no_strings"] is True and "name" not in resource
    assert not result["commands"] and not result["download_file"]


def test_an_empty_resource_is_downloaded_after_the_push(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    # the push filled it, and the check after it reads Transifex's copy
    root = repo()
    request = {**_request(), "no_strings": ["en-json"]}
    earlier = _ok(fetch(root, request=request))["fetch"]
    result = _ok(fetch(root, "--after", earlier, request=request))
    assert "no_strings" not in _resource((0, result))
    assert EN in json.dumps(result["download_file"])


def test_a_source_push_to_an_empty_resource_adds_every_string(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    root = repo(CONFIG, {EN: '{"a": "A", "b": "B"}'})
    request = {**_request(), "no_strings": ["en-json"]}
    folder = Path(sync_files.fetch(root, "push_source", "cli", request)["fetch"])
    code, value = diff(root, folder, op="push_source")
    assert code == 0 and value["nothing"] is False and value["left_out"] == []
    (resource,) = value["resources"]
    assert (resource["added"], resource["changed"], resource["removed"]) == (2, 0, 0)
    assert resource["no_strings"] is True


@pytest.mark.parametrize("op", ["pull_translations", "push_source"])
def test_a_request_without_a_parse_check_is_fetched(
    repo: Callable[..., Path], op: str
) -> None:
    # only a translation push needs the parse check
    request = {k: v for k, v in _request().items() if k != "parse"}
    result = sync_files.fetch(repo(), op, "cli", request)
    assert result["resources"]


def test_a_request_with_a_bad_empty_list_is_refused(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    code, value = fetch(repo(), request={**_request(), "no_strings": "en-json"})
    assert code != 0 and "no_strings" in json.dumps(value)


@pytest.mark.parametrize("op", ["pull_translations", "pull_source"])
def test_a_new_resource_is_left_out_of_a_pull(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    request = _request(resources=[], stats=[_row("fr")])
    result = _ok(fetch(repo(), op=op, request=request))
    assert result["resources"] == []
    assert result["left_out"] == [
        {"path": "src/locales/en.json", "reason": "new-resource"}
    ]


@pytest.mark.parametrize(
    ("op", "path", "language"),
    [
        ("push_source", "src/locales/en.json", {}),
        ("pull_translations", "src/locales/fr.json", {}),
        # a translation push names the language of the file
        ("push_translations", "src/locales/fr.json", {"language": "fr"}),
    ],
)
def test_a_file_over_an_mcp_limit_is_left_out_on_mcp_only(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
    op: str,
    path: str,
    language: Dict[str, str],
) -> None:
    assert sync_files.MCP_LIMIT_BYTES == 80_000_000
    monkeypatch.setattr(sync_files, "MCP_LIMIT_BYTES", 12)
    root = repo(files={**FILES, path: '{"a": "long enough"}'})
    request = _request(stats=[_row("fr")])
    on_mcp = _ok(fetch(root, op=op, request=request))
    assert on_mcp["left_out"] == [{"path": path, **language, "reason": "over-limit"}]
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


def _not_checked(*files: str, count: Optional[int] = None) -> Dict[str, Any]:
    """The parse check's result with `files` not checked, as too large."""
    return {
        "unparseable": [],
        "plural_missing": [],
        "not_checked": {
            "count": len(files) if count is None else count,
            "too_large": 0,
            "sample": [
                {"file": path, "reason": "too-large", "format": None} for path in files
            ],
        },
    }


@pytest.mark.parametrize(
    ("op", "left"),
    [
        ("push_source", True),
        ("push_translations", True),
        ("pull_source", True),
        # a translation pull writes Transifex's files, not the local source
        ("pull_translations", False),
    ],
)
def test_a_source_file_the_check_didnt_check_is_left_out_as_unparseable_is(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str, left: bool
) -> None:
    request = _request(stats=[_row("fr")], parse=_not_checked(EN))
    result = _ok(fetch(repo(), op=op, request=request))
    if left:
        assert result["resources"] == []
        assert result["left_out"] == [
            {"path": EN, "reason": "not-checked", "check_reason": "too-large"}
        ]
    else:
        assert [r["id"] for r in result["resources"]] == [ID]


def test_a_translation_the_check_didnt_check_is_left_out_of_a_push(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    parse = _not_checked("src/locales/de.json")
    request = _request(stats=[_row("fr")], parse=parse, languages=["fr", "de"])
    root = repo(files=_local("de"))
    result = _ok(fetch(root, op="push_translations", request=request))
    (resource,) = result["resources"]
    assert [lang["remote"] for lang in resource["languages"]] == ["fr"]
    assert result["left_out"] == [
        {
            "path": "src/locales/de.json",
            "language": "de",
            "reason": "not-checked",
            "check_reason": "too-large",
        }
    ]


def test_files_the_check_didnt_check_but_doesnt_name_stop_the_fetch(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    parse = _not_checked("src/locales/de.json", count=6)
    request = _request(stats=[_row("fr")], parse=parse, languages=["fr", "de"])
    result = fetch(repo(files=_local("de")), op="push_translations", request=request)
    assert result == (1, {"error": "parse check incomplete", "count": 6, "named": 1})


def test_the_check_and_fetch_read_the_same_types() -> None:
    # fetch takes a file the check skipped for its format as one of a type it
    # doesn't read either: a type only one of them reads would go unchecked
    assert set(locale_check.CHECKED_FORMATS) == set(sync_files.CHECKED_TYPES)


@pytest.mark.parametrize("op", ["push_source", "push_translations", "pull_source"])
def test_files_the_check_skipped_for_their_format_but_doesnt_name_dont_stop_it(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    # the check names the files skipped for their format last: when its sample
    # ends with one, the files it leaves out are all of that kind
    sample = [
        {"file": f"Base{i}.lproj/Localizable.strings", "reason": "format"}
        for i in range(5)
    ]
    parse = {"unparseable": [], "not_checked": {"count": 6, "sample": sample}}
    request = _request(stats=[_row("fr")], parse=parse)
    assert _resource(fetch(repo(), op=op, request=request))["id"] == ID


@pytest.mark.parametrize(
    ("kind", "sent"), [("STRINGS", True), ("RESX", True), ("KEYVALUEJSON", False)]
)
def test_a_source_push_sends_a_file_the_check_doesnt_read_whole(
    repo: Callable[..., Path], fetch: Callable[..., Result], kind: str, sent: bool
) -> None:
    root = repo(CONFIG.replace("KEYVALUEJSON", kind))
    parse = {
        "unparseable": [],
        "not_checked": {
            "count": 1,
            "sample": [{"file": EN, "reason": "format", "format": kind}],
        },
    }
    result = _ok(fetch(root, op="push_source", request=_request(parse=parse)))
    if sent:
        assert [r["id"] for r in result["resources"]] == [ID]
        assert result["left_out"] == []
    else:
        # a type the check reads, yet it didn't: nothing says the file parses
        assert result["resources"] == []
        assert result["left_out"] == [
            {"path": EN, "reason": "not-checked", "check_reason": "format"}
        ]


def _not_listed(*files: str) -> Dict[str, Any]:
    """The parse check's result naming `files` as not in its inventory."""
    return {**_not_checked(), "not_listed": list(files)}


@pytest.mark.parametrize(
    ("op", "left"),
    [
        ("push_source", True),
        ("push_translations", True),
        ("pull_source", True),
        ("pull_translations", False),
    ],
)
def test_a_source_file_the_check_didnt_list_is_left_out_as_one_not_checked(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str, left: bool
) -> None:
    request = _request(stats=[_row("fr")], parse=_not_listed(EN))
    result = _ok(fetch(repo(), op=op, request=request))
    if left:
        assert result["resources"] == []
        assert result["left_out"] == [
            {"path": EN, "reason": "not-checked", "check_reason": "not-listed"}
        ]
    else:
        assert [r["id"] for r in result["resources"]] == [ID]


@pytest.mark.parametrize("spelling", ["plain", "dotted", "absolute"])
def test_a_translation_the_check_didnt_list_is_left_out_of_a_push(
    repo: Callable[..., Path], fetch: Callable[..., Result], spelling: str
) -> None:
    root = repo(files=_local("de", "el", "es", "it", "ja", "nl"))
    # as with 6 files too large: the check names 5, and the 6th it doesn't list
    too_large = [f"src/locales/{code}.json" for code in ("de", "es", "it", "ja", "nl")]
    given = {
        "plain": "src/locales/el.json",
        "dotted": "./src/locales//el.json",
        "absolute": str(root / "src" / "locales" / "el.json"),
    }[spelling]
    parse = {**_not_checked(*too_large), "not_listed": [given]}
    languages = ["fr", "de", "el", "es", "it", "ja", "nl"]
    request = _request(stats=[_row("fr")], parse=parse, languages=languages)
    result = _ok(fetch(root, op="push_translations", request=request))
    (resource,) = result["resources"]
    assert [lang["remote"] for lang in resource["languages"]] == ["fr"]
    assert {
        entry["path"]: (entry["reason"], entry["check_reason"])
        for entry in result["left_out"]
    } == {
        **{path: ("not-checked", "too-large") for path in too_large},
        "src/locales/el.json": ("not-checked", "not-listed"),
    }


def _counted(checked: int, **parse: Any) -> Dict[str, Any]:
    """A parse check's result that counts `checked` files it parsed."""
    return {
        "unparseable": [],
        "plural_missing": [],
        **parse,
        "files": {"listed": checked, "checked": checked, "unparseable": 0},
    }


DE_PLURAL = [{"file": "src/locales/de.json", "keys": 1, "sample": ["n"]}]


@pytest.mark.parametrize(
    ("parse", "error"),
    [
        # fr and de are pushed, with the source file in scope, but the check
        # passed one file only
        (_counted(1), {"in_scope": 3, "passed": 1}),
        # the source file and fr: the source's count doesn't stand in for de
        (_counted(2), {"in_scope": 3, "passed": 2}),
        (_counted(3), None),
        # the source file and both translations, one of them unparseable
        (
            _counted(3, unparseable=[{"file": "src/locales/de.json", "errors": []}]),
            None,
        ),
        (_counted(3, plural_missing=DE_PLURAL), None),
        (_counted(2, plural_missing=DE_PLURAL), {"in_scope": 2, "passed": 1}),
        (_counted(3, plural_source_plain=DE_PLURAL), None),
        # a file in both lists is one file the check didn't pass
        (
            _counted(2, plural_missing=DE_PLURAL, plural_source_plain=DE_PLURAL),
            {"in_scope": 2, "passed": 1},
        ),
    ],
)
def test_a_push_stops_when_the_check_passed_fewer_files_than_it_pushes(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    parse: Dict[str, Any],
    error: Optional[Dict[str, Any]],
) -> None:
    request = _request(stats=[_row("fr")], parse=parse, languages=["fr", "de"])
    result = fetch(repo(files=_local("de")), op="push_translations", request=request)
    if error is None:
        assert result[0] == 0, result
    else:
        assert result == (1, {"error": "parse check incomplete", **error})


def test_a_resource_the_push_sends_nothing_for_needs_no_checked_source(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    # admin has no French file: the check covers en-json's source and French
    root = repo(CONFIG + SECOND, {**FILES, "admin/en.json": "{}"})
    stats = {"en-json": [_row("fr")], "admin-json": [_row("fr")]}
    request = _request(
        resources=["en-json", "admin-json"], stats=stats, parse=_counted(2)
    )
    result = _ok(fetch(root, op="push_translations", request=request))
    assert [r["id"] for r in result["resources"] if r["languages"]] == [ID]


@pytest.mark.parametrize(
    "parse",
    [
        {"unparseable": [], "not_listed": "src/locales/fr.json"},
        {"unparseable": [], "not_listed": [3]},
        {"unparseable": [], "files": []},
        {"unparseable": [], "files": {"checked": True}},
        {"unparseable": [], "files": {"listed": 1}},
    ],
)
def test_a_bad_not_listed_or_count_is_bad_input(
    repo: Callable[..., Path], fetch: Callable[..., Result], parse: Dict[str, Any]
) -> None:
    request = _request(stats=[_row("fr")], parse=parse)
    assert fetch(repo(), op="push_translations", request=request) == (
        1,
        {"error": "bad input", "field": "parse"},
    )


CHECKED_OPS = ("push_translations", "pull_source")


@pytest.mark.parametrize(
    "kind",
    [
        "KEYVALUEJSON",
        "STRUCTURED_JSON",
        "YML",
        "YAML_GENERIC",
        "PO",
        "ANDROID",
        "XLIFF",
        "xliff",
    ],
)
@pytest.mark.parametrize("op", CHECKED_OPS)
def test_the_checked_formats_are_in_scope_of_the_new_operations(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str, kind: str
) -> None:
    root = repo(CONFIG.replace("KEYVALUEJSON", kind))
    result = _ok(fetch(root, op=op, request=_request(stats=[_row("fr")])))
    assert [(r["id"], r["type"]) for r in result["resources"]] == [(ID, kind.upper())]
    assert result["left_out"] == []


@pytest.mark.parametrize("kind", ["STRINGS", "RESX", None])
@pytest.mark.parametrize("op", CHECKED_OPS)
def test_other_formats_are_left_out_of_the_new_operations_only(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    op: str,
    kind: Optional[str],
) -> None:
    config = CONFIG.replace("type = KEYVALUEJSON\n", f"type = {kind}\n" if kind else "")
    root = repo(config)
    request = _request(stats=[_row("fr")])
    result = _ok(fetch(root, op=op, request=request))
    assert result["resources"] == []
    assert result["left_out"] == [{"path": EN, "reason": "unsupported-format"}]
    # push_source and pull_translations still accept these formats
    for earlier in ("push_source", "pull_translations"):
        assert _resource(fetch(root, op=earlier, request=request))["id"] == ID


def test_the_reviewed_folder_gets_the_config_as_the_tx_folder_does(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo()
    config = (root / ".tx" / "config").read_bytes()
    # a planted credential in any section stays out of every copy
    planted = config.replace(b"host =", b"token = 1/planted\nhost =")
    (root / ".tx" / "config").write_bytes(planted + b"Password: planted\n")
    request = _request(stats=[_row("fr")])
    pushed = _ok(fetch(root, op="push_translations", route="cli", request=request))
    folder = Path(pushed["fetch"])
    assert (folder / "tx" / ".tx" / "config").read_bytes() == config
    assert (folder / "reviewed" / ".tx" / "config").read_bytes() == config
    pulled = _ok(fetch(root, op="pull_source", route="cli"))
    assert not (Path(pulled["fetch"]) / "reviewed").exists()


def _local(*codes: str) -> Dict[str, str]:
    return {**FILES, **{f"src/locales/{code}.json": "{}" for code in codes}}


def test_a_translation_push_leaves_files_out_with_their_reasons(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(CONFIG + NEW, {**_local("de", "it", "pt"), "new/fr.json": "{}"})
    parse = {
        "unparseable": [{"file": "src/locales/pt.json", "errors": []}],
        "plural_missing": [
            {"file": "src/locales/de.json", "keys": 2, "sample": ["cart.items", "n"]}
        ],
    }
    languages = ["fr", "de", "es", "pt"]
    request = _request(stats=[_row("fr")], parse=parse, languages=languages)
    args = ("--languages", "fr,de,it,es,pt")
    result = _ok(fetch(root, *args, op="push_translations", request=request))
    (resource,) = result["resources"]
    assert [lang["remote"] for lang in resource["languages"]] == ["fr"]
    assert result["left_out"] == [
        {
            "path": "src/locales/de.json",
            "language": "de",
            "reason": "plural-missing",
            "keys": 2,
            "sample": ["cart.items", "n"],
        },
        # on disk, but `-l` would add it to the project
        {"path": "src/locales/it.json", "language": "it", "reason": "not-in-project"},
        {"path": "src/locales/es.json", "language": "es", "reason": "missing"},
        {"path": "src/locales/pt.json", "language": "pt", "reason": "unparseable"},
        {"path": "new/en.json", "reason": "new-resource"},
    ]


@pytest.mark.parametrize("route", ["cli", "mcp"])
def test_a_language_two_local_files_map_to_is_left_out_of_a_push(
    repo: Callable[..., Path], fetch: Callable[..., Result], route: str
) -> None:
    # `tx push -t -l fr` maps both files to `fr` and sends either one
    files = {**FILES, "src/locales/fr_FR.json": "{}"}
    root = repo(CONFIG + "lang_map = fr: fr_FR\n", files)
    request = _request(stats=[_row("fr")])
    result = _ok(fetch(root, op="push_translations", route=route, request=request))
    assert _resource((0, result))["languages"] == []
    assert result["left_out"] == [
        {
            "path": "src/locales/fr_FR.json",
            "language": "fr",
            "reason": "ambiguous-language",
            "files": ["src/locales/fr.json", "src/locales/fr_FR.json"],
        }
    ]
    # without the leftover file, the mapped one is pushed
    (root / "src/locales/fr.json").unlink()
    result = _ok(fetch(root, op="push_translations", route=route, request=request))
    (language,) = _resource((0, result))["languages"]
    assert language["path"] == "src/locales/fr_FR.json"


@pytest.mark.parametrize("route", ["cli", "mcp"])
def test_a_language_another_file_has_as_its_local_code_is_left_out_of_a_push(
    repo: Callable[..., Path], fetch: Callable[..., Result], route: str
) -> None:
    # `tx push -t -l fr` also sends `fr.json`, whose local code is `fr`, to
    # `fr_CA`, adding `fr_CA` to the project when it lacks it
    files = {**FILES, "src/locales/fr_FR.json": "{}"}
    root = repo(CONFIG + "lang_map = fr: fr_FR, fr_CA: fr\n", files)
    request = _request(stats=[_row("fr")])
    result = _ok(
        fetch(
            root,
            "--languages",
            "fr",
            op="push_translations",
            route=route,
            request=request,
        )
    )
    assert _resource((0, result))["languages"] == []
    assert result["left_out"] == [
        {
            "path": "src/locales/fr_FR.json",
            "language": "fr",
            "reason": "ambiguous-language",
            "files": ["src/locales/fr.json", "src/locales/fr_FR.json"],
        }
    ]
    # without the other file, the mapped one is pushed
    (root / "src/locales/fr.json").unlink()
    result = _ok(
        fetch(
            root,
            "--languages",
            "fr",
            op="push_translations",
            route=route,
            request=request,
        )
    )
    (language,) = _resource((0, result))["languages"]
    assert language["path"] == "src/locales/fr_FR.json"


@pytest.mark.parametrize("op", TRANSLATION_OPS)
@pytest.mark.parametrize(
    ("config", "args", "paths"),
    [
        # one file on a case-insensitive disk
        (
            "trans.de = src/locales/all.json\ntrans.fr = src/locales/ALL.json\n",
            ("--languages", "de,fr"),
            ["src/locales/all.json", "src/locales/ALL.json"],
        ),
        # two Transifex codes for one local file, with no languages named
        ("lang_map = de: fr, fr: fr\n", (), ["src/locales/fr.json"] * 2),
    ],
    ids=["trans-paths", "lang-map"],
)
def test_languages_mapped_to_one_file_are_left_out_before_any_call(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    op: str,
    config: str,
    args: Tuple[str, ...],
    paths: List[str],
) -> None:
    # `tx pull` would write one language over the other, and the hub refuses
    # the whole call
    root = repo(CONFIG + config)
    request = _request(stats=[_row("de"), _row("fr")], languages=["de", "fr"])
    result = _ok(fetch(root, *args, op=op, request=request))
    assert _resource((0, result))["languages"] == []
    assert result["download_file"] == []
    both = {"reason": "shared-file", "languages": ["de", "fr"]}
    assert result["left_out"] == [
        {"path": paths[0], "language": "de", **both},
        {"path": paths[1], "language": "fr", **both},
    ]


LOCALE_CHECK = Path(sync_files.__file__).parents[3] / "scripts" / "locale_check.py"


def _parse_check(root: Path, *files: str) -> Dict[str, Any]:
    """The locale check's parse-only result, run as the sync steps run it:
    from the repo, on the files in scope."""
    checked = subprocess.run(
        [sys.executable, "-I", "-B", str(LOCALE_CHECK), "check", "--parse-only"]
        + ["--tx-config", ".tx/config", "--files", *files],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    result = json.loads(checked.stdout)
    assert isinstance(result, dict)
    return result


def test_a_source_push_takes_the_locale_checks_own_result(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(files={**FILES, EN: '{"a": '})
    request = _request(parse=_parse_check(root, EN))
    result = _ok(fetch(root, op="push_source", request=request))
    assert result["resources"] == []
    assert result["left_out"] == [{"path": EN, "reason": "unparseable"}]


def test_a_translation_push_leaves_out_a_resource_whose_source_plural_is_refused(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    # the source is fixed first, though the push sends only French
    refused = '{"a": "{n, plural, one {# file} other {# files}} · {size}"}'
    root = repo(files={**FILES, EN: refused})
    parse = _parse_check(root, EN, "src/locales/fr.json")
    request = _request(stats=[_row("fr")], parse=parse)
    result = _ok(fetch(root, op="push_translations", request=request))
    assert result["resources"] == []
    assert result["left_out"] == [{"path": EN, "reason": "unparseable"}]


def test_a_source_push_sends_a_file_the_locale_check_doesnt_read(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(CONFIG.replace("KEYVALUEJSON", "STRINGS"))
    request = _request(parse=_parse_check(root, EN))
    result = _ok(fetch(root, op="push_source", request=request))
    assert [r["id"] for r in result["resources"]] == [ID]
    assert result["left_out"] == []


def test_a_translation_push_takes_the_locale_checks_own_result(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    files = {
        EN: '{"n": "{count, plural, one {# file} other {# files}}", "m": "{count} more"}',
        "src/locales/fr.json": (
            '{"n": "{count, plural, one {# fichier} many {# fichiers}'
            ' other {# fichiers}}"}'
        ),
        # German needs `one`
        "src/locales/de.json": '{"n": "{count, plural, other {# Dateien}}"}',
        # a plural for a plain source string, missing `many` too, and a plural
        # missing a form: the file is in both lists, named once, as plain-source
        "src/locales/it.json": (
            '{"m": "{count, plural, one {# altro} other {# altri}}",'
            ' "n": "{count, plural, other {# file}}"}'
        ),
        "src/locales/pt.json": '{"n": ',
    }
    root = repo(files=files)
    parse = _parse_check(root, *files)
    languages = ["fr", "de", "it", "pt"]
    request = _request(stats=[_row("fr")], parse=parse, languages=languages)
    result = _ok(fetch(root, op="push_translations", request=request))
    (resource,) = result["resources"]
    assert [lang["remote"] for lang in resource["languages"]] == ["fr"]
    assert result["left_out"] == [
        {
            "path": "src/locales/de.json",
            "language": "de",
            "reason": "plural-missing",
            "keys": 1,
            "sample": ["n"],
        },
        {
            "path": "src/locales/it.json",
            "language": "it",
            "reason": "plural-source-plain",
            "keys": 1,
            "sample": ["m"],
        },
        {"path": "src/locales/pt.json", "language": "pt", "reason": "unparseable"},
    ]


def test_only_the_first_five_files_needing_a_translator_carry_sample_keys(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    codes = ["de", "es", "fr", "it", "nl", "pt"]
    missing = [
        {"file": f"src/locales/{code}.json", "keys": 1, "sample": ["n"]}
        for code in codes
    ]
    request = _request(
        parse={"unparseable": [], "plural_missing": missing}, languages=codes
    )
    root = repo(files=_local(*codes))
    result = _ok(fetch(root, op="push_translations", request=request))
    assert [entry.get("sample") for entry in result["left_out"]] == [["n"]] * 5 + [None]


def test_the_reviewed_fetch_covers_only_the_pairs_with_reviewed_strings(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    files = {**_local("de"), "admin/en.json": "{}", "admin/fr.json": "{}"}
    root = repo(CONFIG + SECOND, files)
    stats = {
        "en-json": [_row("fr", reviewed_strings=2), _row("de")],
        "admin-json": [_row("fr")],
    }
    request = _request(
        resources=["en-json", "admin-json"], stats=stats, languages=["de", "fr"]
    )
    on_cli = _ok(fetch(root, op="push_translations", route="cli", request=request))
    folder = Path(on_cli["fetch"])
    tx, back = shlex.quote(str(folder / "tx")), shlex.quote(str(folder / "reviewed"))
    # one command per set of languages, so no resource gets another's
    assert on_cli["commands"] == [
        f"cd {tx} && tx pull -s -t -f --minimum-perc 0 -l de,fr -r {ID}",
        f"cd {back} && tx pull -t -f -m reviewed --minimum-perc 0 -l fr -r {ID}",
        f"cd {tx} && tx pull -s -t -f --minimum-perc 0 -l fr -r web-app.admin-json",
    ]
    for command in on_cli["commands"]:
        tx_main.parse_args(shlex.split(command)[4:])
    on_mcp = _ok(fetch(root, op="push_translations", request=request))
    (call,) = on_mcp["download_file"]
    assert [
        (f["resource"], f["language"], f.get("mode"), f["path"]) for f in call["files"]
    ] == [
        # a mode is for a translation only
        ("en-json", None, None, f"tx/{EN}"),
        ("en-json", "de", "default", "tx/src/locales/de.json"),
        ("en-json", "fr", "default", "tx/src/locales/fr.json"),
        ("en-json", "fr", "reviewed", "reviewed/src/locales/fr.json"),
        ("admin-json", None, None, "tx/admin/en.json"),
        ("admin-json", "fr", "default", "tx/admin/fr.json"),
    ]


@pytest.mark.parametrize(
    ("stats", "reviewed"),
    [
        # German has no row of its own: it may hold reviewed strings
        ({"en-json": [_row("fr")]}, [("de", True), ("fr", False)]),
        # nor a project row
        ([_row("fr")], [("de", True), ("fr", False)]),
        # the project's rows of a language: the most reviewed strings, in any order
        (
            [
                _row("de", reviewed_strings=3),
                _row("de"),
                _row("fr"),
                _row("fr", reviewed_strings=1),
            ],
            [("de", True), ("fr", True)],
        ),
    ],
)
def test_a_language_with_no_row_is_fetched_reviewed_too(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    stats: Any,
    reviewed: List[Tuple[str, bool]],
) -> None:
    request = _request(stats=stats, languages=["de", "fr"])
    result = fetch(repo(files=_local("de")), op="push_translations", request=request)
    languages = _resource(result)["languages"]
    assert [(lang["remote"], lang["reviewed"]) for lang in languages] == reviewed


def test_a_language_only_a_new_resource_maps_is_no_unknown_one_on_a_pull(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo(CONFIG + NEW, {**FILES, "new/en.json": "{}", "new/de.json": "{}"})
    args = ("--languages", "de")
    result = _ok(fetch(root, *args, op="pull_translations", route="cli"))
    assert result["named_unknown"] == []
    assert result["left_out"] == [{"path": "new/en.json", "reason": "new-resource"}]


@pytest.mark.parametrize(
    ("request_", "field"),
    [
        ({"languages": ["fr", 3]}, "languages"),
        (
            {"parse": {"unparseable": [], "plural_missing": [{"file": "a.json"}]}},
            "parse",
        ),
        (
            {"parse": {"unparseable": [], "plural_source_plain": [{"file": "a.json"}]}},
            "parse",
        ),
        # no parse check: a file whose plurals miss a form would be pushed
        ({"parse": None}, "parse"),
    ],
)
def test_a_translation_push_checks_its_languages_and_plurals(
    repo: Callable[..., Path],
    fetch: Callable[..., Result],
    request_: Dict[str, Any],
    field: str,
) -> None:
    request = {**_request(stats=[_row("fr")]), **request_}
    result = fetch(repo(), op="push_translations", request=request)
    assert result == (1, {"error": "bad input", "field": field})


@pytest.mark.parametrize("op", ["push_source", "pull_translations", "pull_source"])
def test_the_other_operations_dont_require_the_parse_check(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    request = {**_request(stats=[_row("fr")]), "parse": None}
    assert _resource(fetch(repo(), op=op, request=request))["id"] == ID
    # nor its languages, whatever they hold
    request["languages"] = [{"code": "fr"}]
    assert _resource(fetch(repo(), op=op, request=request))["id"] == ID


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
    # a source pull writes no translation; a translation push sends them
    source = _ok(fetch(root, op="pull_source", request=request))
    assert [r["id"] for r in source["resources"]] == [ID]
    pushed = _ok(fetch(root, op="push_translations", request=request))
    assert pushed["left_out"] == [{"path": EN, "reason": "no-lang"}]


@pytest.mark.parametrize("op", sync_files.OPS)
def test_legacy_headers_name_no_organization(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    config = CONFIG.replace("[o:eval-org:p:web-app:r:en-json]", "[web-app.en-json]")
    request = _request(stats=[_row("fr")])
    result = fetch(repo(config), op=op, request=request)
    assert result == (1, {"error": "no organization"})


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


def test_a_source_pull_and_a_translation_push_default_to_the_repo_of_the_fetch(
    repo: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repo(files={EN: '{"a": "A"}', "src/locales/fr.json": '{"a": "Local"}'})
    pulled = _source_fetch(root, {EN: '{"a": "A2"}'})
    pushed = _translation_fetch(root, {EN: '{"a": "A"}', FR_JSON: '{"a": "T"}'})
    # where the CLI fetch line leaves a shell that keeps its folder
    monkeypatch.chdir(pulled / "tx")
    for folder, op in ((pulled, "pull_source"), (pushed, "push_translations")):
        args = ["diff", "--fetch", str(folder), "--op", op]
        code, value = _main(monkeypatch, capsys, args, "")
        assert (code, value["nothing"]) == (0, False)
    args = ["apply", "--fetch", str(pulled)]
    code, value = _main(monkeypatch, capsys, args, "")
    assert (code, value["written"]) == (0, [EN])
    assert (root / EN).read_text(encoding="utf-8") == '{"a": "A2"}'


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


def test_a_fetch_after_a_translation_push_leaves_the_reviewed_files_out(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    root = repo()
    request = _request(stats={"en-json": [_row("fr", reviewed_strings=2)]})
    fetched = sync_files.fetch(root, "push_translations", "cli", _read(request))
    earlier = fetched["fetch"]
    result = _ok(fetch(root, "--after", earlier, op=None, route=None, request=request))
    tx = shlex.quote(str(Path(result["fetch"]) / "tx"))
    pull = f"tx pull -s -t -f --minimum-perc 0 -l fr -r {ID}"
    assert result["commands"] == [f"cd {tx} && {pull}"]


# each `sync_files.py` command line the skill's references write
SPANS = sorted(
    {
        span
        for path in (Path(sync_files.__file__).parents[1] / "references").glob("*.md")
        for span in re.findall(r"`sync_files\.py ([^`]+)`", path.read_text("utf-8"))
    }
)


@pytest.mark.parametrize("span", SPANS)
def test_each_command_line_the_references_write_passes_the_usage_checks(
    repo: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    span: str,
) -> None:
    root = repo()
    request = _request(stats=[_row("fr")])
    words = re.sub(r"[][]", "", span.replace("<new folder>", "<again>")).split()
    # one line per choice of `<a|b>`
    choices = [w[1:-1].split("|") if "|" in w else [w] for w in words]
    for line in itertools.product(*choices):
        op = dict(zip(line, line[1:])).get("--op", "push_source")
        values = {"<n>": "1"}
        for word in {"<folder>", "<again>"} & set(line):
            values[word] = sync_files.fetch(root, op, "cli", request)["fetch"]
        args = [values.get(word, word) for word in line]
        value = _main(monkeypatch, capsys, args, json.dumps(request))[1]
        assert value.get("error") != "usage", (line, value)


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
        (
            [],
            {**_request(), "parse": {"unparseable": [], "not_checked": []}},
            {"error": "bad input", "field": "parse"},
        ),
        (
            [],
            {
                **_request(),
                "parse": {
                    "unparseable": [],
                    "not_checked": {"count": 1, "sample": [{"file": EN}]},
                },
            },
            {"error": "bad input", "field": "parse"},
        ),
        (
            [],
            {
                **_request(),
                "parse": {
                    "unparseable": [],
                    "not_checked": {"count": True, "sample": []},
                },
            },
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
        # the source alone, never the translations
        ("pull_source", [("-s -f", f"{ID},web-app.admin-json")]),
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


def test_a_source_pull_downloads_the_source_file_with_no_mode(
    repo: Callable[..., Path],
) -> None:
    result = sync_files.fetch(repo(), "pull_source", "mcp", _request())
    (call,) = result["download_file"]
    assert call["files"] == [
        {"resource": "en-json", "language": None, "path": f"tx/{EN}"}
    ]


@pytest.mark.parametrize("op", sync_files.OPS)
def test_each_download_file_call_passes_the_transfer_tools_checks(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    root = repo(CONFIG + SECOND, {**_local("de"), "admin/en.json": "{}"})
    stats = {"en-json": [_row("fr", reviewed_strings=1), _row("de")]}
    request = _request(
        resources=["en-json", "admin-json"], stats=stats, languages=["de", "fr"]
    )
    earlier = _ok(fetch(root, op=op, request=request))
    again = _ok(
        fetch(root, "--after", earlier["fetch"], op=None, route=None, request=request)
    )
    for result in (earlier, again):
        assert result["download_file"]
        for call in result["download_file"]:
            transifex_transfers._check_args("download_file", "download", call)


def test_a_pull_leaves_out_languages_as_tx_pull_would(
    repo: Callable[..., Path], fetch: Callable[..., Result]
) -> None:
    codes = ("de", "es", "fr", "it", "pt")
    files = _local(*codes)
    root = repo(CONFIG + "minimum_perc = 50\n", files)
    stats = [
        _row("fr"),
        _row("de", translated_strings=0, total_strings=4),
        _row("it", translated_strings=1, total_strings=4),
        # exactly the minimum is enough
        _row("pt", translated_strings=2, total_strings=4),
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


def _fill(folder: Path, transifex: Dict[str, str], sub: str = "tx") -> Path:
    for name, text in transifex.items():
        path = folder / sub / name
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
        "limit_only": 0,
        "meta_only": 0,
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


@pytest.mark.parametrize(
    ("local", "remote", "limit_only"),
    [(None, None, 0), (25, 25, 0), (25, None, 1), (25, 30, 1), (None, 30, 1)],
)
def test_a_limit_only_change_is_a_change(
    local: Optional[int], remote: Optional[int], limit_only: int
) -> None:
    found = sync_files.compare(
        [Entry("a", "A", limit=local)], [Entry("a", "A", limit=remote)]
    )
    assert (found["changed"], found["note_only"], found["limit_only"]) == (
        [],
        0,
        limit_only,
    )


def test_a_note_and_a_limit_on_one_string_count_as_one_change() -> None:
    found = sync_files.compare(
        [Entry("a", "A", note="n", limit=25)], [Entry("a", "A", limit=30)]
    )
    assert (found["note_only"], found["limit_only"], found["meta_only"]) == (1, 1, 1)


# with replace_edited_strings, only a text change can replace an editor's edit
@pytest.mark.parametrize("replace", ["", "replace_edited_strings = true\n"])
def test_a_source_push_sends_a_resource_whose_only_change_is_a_limit(
    repo: Callable[..., Path], diff: Callable[..., Result], replace: str
) -> None:
    local = {"a": {"string": "A", "character_limit": 25}, "b": {"string": "B"}}
    remote = {"a": {"string": "A"}, "b": {"string": "B"}}
    config = CONFIG.replace("KEYVALUEJSON", "STRUCTURED_JSON") + replace
    root = repo(config, {EN: json.dumps(local)})
    folder = _push_fetch(root, {EN: json.dumps(remote)})
    code, value = diff(root, folder, op="push_source")
    assert code == 0 and value["nothing"] is False
    (resource,) = value["resources"]
    assert (resource["changed"], resource["limit_only"]) == (1, 1)
    assert resource["held"] is False
    assert value["commands"]["cli"]


def test_a_source_push_preview_lists_changed_strings_before_added_ones(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    local = {**{f"a{n:02}": "New" for n in range(25)}, "z": "Z2"}
    root = repo(CONFIG, {EN: json.dumps(local)})
    folder = _push_fetch(root, {EN: '{"z": "Z"}'})
    (resource,) = diff(root, folder, op="push_source")[1]["resources"]
    assert resource["lines"][0]["key"] == "z" and resource["lines"][0]["op"] == "~"
    assert len(resource["lines"]) + resource["lines_more"] == 26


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
                    "no_strings": False,
                    "added": 1,
                    "changed": 0,
                    "removed": 0,
                    "note_only": 0,
                    "limit_only": 0,
                    "lines": [{"op": "+", "key": "n", "text": "N", "transifex": None}],
                    "removed_keys": [],
                    **unchanged,
                },
                {
                    "id": ID,
                    "create": False,
                    "no_strings": False,
                    "added": 1,
                    "changed": 1,
                    "removed": 1,
                    "note_only": 0,
                    "limit_only": 0,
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


@pytest.mark.parametrize("folder", ["~home", "$HOME"])
def test_an_upload_path_the_command_would_expand_starts_with_dot_slash(
    repo: Callable[..., Path], diff: Callable[..., Result], folder: str
) -> None:
    source = f"{folder}/en.json"
    root = repo(CONFIG.replace("src/locales/", f"{folder}/"), {source: LOCAL})
    pushed = diff(root, _push_fetch(root, {source: BEFORE}))[1]
    (call,) = pushed["commands"]["mcp"]["upload_source"]
    assert [file["path"] for file in call["files"]] == [f"./{source}"]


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
        (
            ["--languages", "fr"],
            "push_source",
            {"error": "usage", "option": "--languages"},
        ),
        (
            ["--resources", "web-app.other"],
            "push_translations",
            {"error": "unknown resource", "resource": "web-app.other"},
        ),
        (["--warning"], "push_translations", {"error": "usage", "option": "--warning"}),
        (["--failed", EN], "push_source", {"error": "usage", "option": "--failed"}),
        (
            ["--page", "1", "--warning"],
            "push_source",
            {"error": "usage", "option": "--warning"},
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
    elif op == "push_translations":
        folder = _translation_fetch(root, {EN: "{}"})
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
                    "replaced": 0,
                    "added": 1,
                    "dropped": 0,
                    "untranslated": 0,
                    "lines": [],
                    "lines_more": 0,
                },
                {
                    "path": "src/locales/fr.json",
                    "language": "fr",
                    "action": "write",
                    "changes": 4,
                    "replaced": 2,
                    "added": 1,
                    "dropped": 1,
                    "untranslated": 1,
                    # only what replaces or drops local text: added keys are
                    # counted, never listed
                    "lines": [
                        {"key": "a", "local": "Local", "transifex": "Transifex"},
                        {"key": "c", "local": "Only local", "transifex": None},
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


def _source_fetch(root: Path, transifex: Dict[str, str], route: str = "cli") -> Path:
    """A `pull_source` fetch of `root`, holding `transifex`."""
    result = sync_files.fetch(root, "pull_source", route, _request())
    return _fill(Path(result["fetch"]), transifex)


def test_source_pull_diff_lists_added_changed_and_removed_keys(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    root = repo(files={EN: '{"a": "A", "b": "B", "c": "Only local"}'})
    folder = _source_fetch(root, {EN: '{"a": "A2", "b": "B", "e": "New"}'})
    assert diff(root, folder, op="pull_source") == (
        0,
        {
            "files": [
                {
                    "path": EN,
                    "id": ID,
                    "changes": 3,
                    "lines": [
                        {
                            "key": "a",
                            "op": "changed",
                            "local": "A",
                            "transifex": "A2",
                        },
                        {
                            "key": "c",
                            "op": "removed",
                            "local": "Only local",
                            "transifex": None,
                        },
                        {"key": "e", "op": "added", "local": None, "transifex": "New"},
                    ],
                    "lines_more": 0,
                    "added": 1,
                    "replaced": ["a"],
                    "dropped": ["c"],
                }
            ],
            "warning": {"files": [EN], "count": 2},
            "left_out": [],
            "nothing": False,
        },
    )
    preview = json.loads((folder / "preview.json").read_text(encoding="utf-8"))
    assert preview == {"op": "pull_source", "files": {EN: _sha256(root / EN)}}


def test_source_pull_cuts_the_lines_but_never_the_warning(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    long = "x" * 100
    root = repo(files={EN: _strings(40, long)})
    # the 40 local strings: 25 changed in Transifex, 15 gone from it; one added
    transifex = {**json.loads(_strings(25, "transifex")), "zz": "Added"}
    folder = _source_fetch(root, {EN: json.dumps(transifex)})
    value = diff(root, folder, op="pull_source")[1]
    (file,) = value["files"]
    assert (file["changes"], len(file["lines"]), file["lines_more"]) == (41, 20, 21)
    assert file["lines"][0]["local"] == f"{long} 0"[:80]
    assert file["replaced"] == [f"k{i:02}" for i in range(25)]
    assert file["dropped"] == [f"k{i:02}" for i in range(25, 40)]
    assert value["warning"] == {"files": [EN], "count": 40}
    page = diff(root, folder, "--page", "1", op="pull_source")[1]
    keys = [f"k{i:02}" for i in range(40)]
    assert [line["key"] for line in page["lines"]] == keys + ["zz"]
    warned = diff(root, folder, "--page", "1", "--warning", op="pull_source")[1]
    assert warned["lines"] == [
        {
            "file": EN,
            "key": key,
            "op": "changed" if i < 25 else "removed",
            "local": f"{long} {i}"[:80],
            "transifex": f"transifex {i}" if i < 25 else None,
        }
        for i, key in enumerate(keys)
    ]


def test_source_pull_with_nothing_to_change_writes_nothing(
    repo: Callable[..., Path], diff: Callable[..., Result], apply: Callable[..., Result]
) -> None:
    root = repo(files={EN: '{"a": "A", "b": "B"}'})
    # the same strings as Transifex renders them: another layout, order and ends
    folder = _source_fetch(root, {EN: '﻿{\r\n  "b": "B",\r\n  "a": "A"\r\n}\r\n'})
    assert diff(root, folder, op="pull_source") == (
        0,
        {
            "files": [],
            "warning": {"files": [], "count": 0},
            "left_out": [],
            "nothing": True,
        },
    )
    assert apply(root, folder) == (0, {"written": [], "created": [], "skipped": []})
    assert (root / EN).read_text(encoding="utf-8") == '{"a": "A", "b": "B"}'


@pytest.mark.parametrize(
    ("local", "transifex", "part"),
    [
        (None, '{"a": "A"}', {"left_out": []}),
        # a local file that doesn't parse would lose its strings unlisted
        (
            '{"a": ',
            '{"a": "A"}',
            {"left_out": [{"path": EN, "reason": "unparseable"}]},
        ),
        # nor Transifex's copy that doesn't parse, written over it
        (
            '{"a": "A"}',
            '{"a": ',
            {"left_out": [{"path": EN, "reason": "fetched-unparseable"}]},
        ),
        ('{"a": "A"}', None, {"left_out": [{"path": EN, "reason": "not-fetched"}]}),
    ],
)
def test_source_pull_diff_of_a_missing_or_unreadable_file(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    local: Optional[str],
    transifex: Optional[str],
    part: Dict[str, Any],
) -> None:
    root = repo(files={} if local is None else {EN: local})
    folder = _source_fetch(root, {} if transifex is None else {EN: transifex})
    value = diff(root, folder, op="pull_source")[1]
    assert {name: value[name] for name in part} == part
    # a missing local file is all added keys; the others have nothing to list
    assert [line["op"] for f in value["files"] for line in f["lines"]] == (
        ["added"] if local is None else []
    )


def test_source_pull_apply_writes_exactly_the_fetched_file(
    repo: Callable[..., Path], diff: Callable[..., Result], apply: Callable[..., Result]
) -> None:
    root = repo(files={EN: '{"a": "A"}'})
    folder = _source_fetch(root, {EN: '{"a": "A2"}'})
    # bytes no parser would write back
    (folder / "tx" / EN).write_bytes(b'{"a": "A2"}\r\n\r\n')
    assert diff(root, folder, op="pull_source")[0] == 0
    assert apply(root, folder) == (0, {"written": [EN], "created": [], "skipped": []})
    assert (root / EN).read_bytes() == b'{"a": "A2"}\r\n\r\n'
    assert folder.exists()


def test_source_pull_of_a_byte_identical_file_lists_nothing(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    root = repo(files={EN: '{"a": "A"}'})
    folder = _source_fetch(root, {EN: '{"a": "A"}'})
    value = diff(root, folder, op="pull_source")[1]
    assert (value["files"], value["left_out"], value["nothing"]) == ([], [], True)


def _x_source(ext: str, fmt: str) -> Tuple[str, str]:
    """`.tx/config` of a source file `x/en.<ext>` in `fmt`, and its path."""
    config = CONFIG.replace("src/locales", "x").replace(".json", f".{ext}")
    return config.replace("KEYVALUEJSON", fmt), f"x/en.{ext}"


@pytest.mark.parametrize(
    ("ext", "fmt", "local", "kept", "lost"),
    [
        # a number, a boolean and a null no line lists
        (
            "json",
            "KEYVALUEJSON",
            '{"title": "T", "max": 5, "flag": true, "none": null}',
            '{"title": "T2", "max": 5, "flag": true, "none": null}',
            '{"title": "T2", "max": 5}',
        ),
        (
            "json",
            "STRUCTURED_JSON",
            '{"title": {"string": "T", "character_limit": 20}}',
            '{"title": {"string": "T2", "character_limit": 20}}',
            '{"title": {"string": "T2"}}',
        ),
        (
            "arb",
            "ARB",
            '{"title": "T", "@title": {"x-max": 5}}',
            '{"title": "T2", "@title": {"x-max": 5}}',
            '{"title": "T2", "@title": {}}',
        ),
        # a placeholder's type, and the path of an image, no line lists
        (
            "arb",
            "ARB",
            '{"title": "T {n}", "@title": {"placeholders": {"n": {"type": "String"}}}}',
            '{"title": "T2 {n}", "@title": {"placeholders": {"n": {"type": "String"}}}}',
            '{"title": "T2 {n}", "@title": {"placeholders": {"n": {"type": "int"}}}}',
        ),
        (
            "arb",
            "ARB",
            '{"title": "T", "logo": "new.png", "@logo": {"type": "image"}}',
            '{"title": "T2", "logo": "new.png", "@logo": {"type": "image"}}',
            '{"title": "T2", "logo": "old.png", "@logo": {"type": "image"}}',
        ),
        (
            "yml",
            "YML",
            "en:\n  title: T\n  max: 5\n  on: yes\n",
            "en:\n  title: T2\n  max: 5\n  on: yes\n",
            "en:\n  title: T2\n  on: yes\n",
        ),
    ],
)
def test_a_source_pull_that_would_lose_values_no_line_lists_leaves_the_file_out(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    ext: str,
    fmt: str,
    local: str,
    kept: str,
    lost: str,
) -> None:
    config, source = _x_source(ext, fmt)
    root = repo(config, {source: local})
    # Transifex's copy holds them too: the pull loses only what it lists
    folder = _source_fetch(root, {source: kept})
    value = diff(root, folder, op="pull_source")[1]
    assert [(f["path"], f["replaced"]) for f in value["files"]] == [(source, ["title"])]
    folder = _source_fetch(root, {source: lost})
    value = diff(root, folder, op="pull_source")[1]
    assert (value["files"], value["nothing"]) == ([], True)
    assert value["left_out"] == [{"path": source, "reason": "unlisted-content"}]


@pytest.mark.parametrize("meta", ['{"description": "d"}', "{}"])
def test_a_source_pull_of_an_arb_file_whose_metadata_holds_only_a_note(
    repo: Callable[..., Path], diff: Callable[..., Result], meta: str
) -> None:
    config, source = _x_source("arb", "ARB")
    root = repo(config, {source: '{"title": "T", "@title": %s}' % meta})
    folder = _source_fetch(root, {source: '{"title": "T2"}'})
    value = diff(root, folder, op="pull_source")[1]
    assert [(f["path"], f["replaced"]) for f in value["files"]] == [(source, ["title"])]


def test_a_source_pull_lists_the_android_strings_not_to_translate_it_drops(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    config, source = _x_source("xml", "ANDROID")
    fixed = '<string name="api_key_name" translatable="false">key</string>'
    local = f'<resources><string name="app_name">App</string>{fixed}</resources>'
    root = repo(config, {source: local})
    transifex = '<resources><string name="app_name">App 2</string></resources>'
    folder = _source_fetch(root, {source: transifex})
    (file,) = diff(root, folder, op="pull_source")[1]["files"]
    assert (file["replaced"], file["dropped"]) == (["app_name"], ["api_key_name"])
    # Transifex's copy that keeps it drops nothing
    folder = _source_fetch(
        root, {source: transifex.replace("</resources>", fixed + "</resources>")}
    )
    (file,) = diff(root, folder, op="pull_source")[1]["files"]
    assert (file["replaced"], file["dropped"]) == (["app_name"], [])


PO_SOURCE = "x/en.po"
PO_CONFIG = (
    CONFIG.replace("src/locales", "x")
    .replace(".json", ".po")
    .replace("KEYVALUEJSON", "PO")
)


def _po(*entries: Tuple[Optional[str], str, str]) -> str:
    """A PO file of (developer note or None, msgid, msgstr) entries."""
    return "\n".join(
        (f"#. {note}\n" if note else "") + f'msgid "{key}"\nmsgstr "{text}"\n'
        for note, key, text in entries
    )


def test_source_pull_counts_the_developer_notes_it_replaces(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    local = _po(("Greeting", "a", "Hi"), ("Old", "b", "B"), ("Same", "c", "C"))
    root = repo(PO_CONFIG, {PO_SOURCE: local})
    # `a` changed with its note, `b` lost its note
    transifex = _po(("Welcome", "a", "Hello"), (None, "b", "B"), ("Same", "c", "C"))
    folder = _source_fetch(root, {PO_SOURCE: transifex})
    (file,) = diff(root, folder, op="pull_source")[1]["files"]
    assert (file["changes"], file["notes"]) == (1, 2)
    # notes alone: nothing is written
    only = _po(("Greeting", "a", "Hi"), (None, "b", "B"), ("Same", "c", "C"))
    folder = _source_fetch(root, {PO_SOURCE: only})
    value = diff(root, folder, op="pull_source")[1]
    assert (value["files"], value["nothing"]) == ([], True)
    # a file with no note replaced names none
    folder = _source_fetch(root, {PO_SOURCE: local.replace("Hi", "Hey")})
    (file,) = diff(root, folder, op="pull_source")[1]["files"]
    assert "notes" not in file


def test_source_pull_names_the_rule_of_a_local_file_it_cannot_read(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    config = CONFIG.replace(".json", ".yml").replace("KEYVALUEJSON", "YML")
    source = "src/locales/en.yml"
    root = repo(config, {source: "%YAML 1.1\n---\nen:\n  a: Hello\n"})
    folder = _source_fetch(root, {source: "en:\n  a: Hello there\n"})
    value = diff(root, folder, op="pull_source")[1]
    assert value["left_out"] == [{"path": source, "reason": "yaml-unsupported"}]


def test_a_source_pull_has_no_check_after(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    root = repo(files={EN: '{"a": "A"}'})
    earlier = _source_fetch(root, {EN: '{"a": "B"}'})
    assert diff(root, earlier, op="pull_source")[0] == 0
    again = _source_fetch(root, {EN: '{"a": "B"}'})
    assert after(earlier, again, op="pull_source") == (
        1,
        {"error": "usage", "option": "--op"},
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


def _translation_fetch(
    root: Path,
    transifex: Dict[str, str],
    reviewed: Optional[Dict[str, str]] = None,
    languages: Tuple[str, ...] = ("fr",),
    resource: str = "en-json",
) -> Path:
    """A `push_translations` fetch of `languages`, holding `transifex` and the
    reviewed-mode files `reviewed`; each language has reviewed strings when
    `reviewed` is given."""
    stats = {
        resource: [
            _row(code, reviewed_strings=1 if reviewed else 0) for code in languages
        ]
    }
    request = _request(resources=[resource], stats=stats, languages=list(languages))
    result = sync_files.fetch(root, "push_translations", "cli", _read(request))
    return _fill(_fill(Path(result["fetch"]), transifex), reviewed or {}, "reviewed")


FR_JSON = "src/locales/fr.json"


def _utf8(strings: Dict[str, str]) -> str:
    # as written, not escaped: the parser keeps escapes as Transifex stores them
    return json.dumps(strings, ensure_ascii=False)


def test_translation_push_diff_lists_changes_and_the_reviewed_ones_it_overwrites(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    local = {
        "changed": "Changé 2",
        "edited": "Édité 2",
        "new": "Nouveau",
        "plain": "Simple",
        "kept": "Gardé",
        "empty": "",
        "extra": "En plus",
    }
    root = repo(files={EN: "{}", FR_JSON: _utf8(local)})
    source = {k: k.title() for k in ("changed", "edited", "new", "plain", "kept")}
    default = {
        "changed": "Changé",
        "edited": "Édité",
        "plain": "Plain",
        "kept": "Gardé",
        "empty": "Vide",
    }
    # Transifex fills an unreviewed string with the source text
    reviewed = {**default, "changed": "Changed"}
    transifex = {
        EN: json.dumps({**source, "empty": "Empty"}),
        FR_JSON: _utf8(default),
    }
    folder = _translation_fetch(root, transifex, {FR_JSON: _utf8(reviewed)})
    code, value = diff(root, folder, op="push_translations")
    assert (code, value) == (
        0,
        {
            "project": "eval-org/web-app",
            "files": [
                {
                    "path": FR_JSON,
                    "id": ID,
                    "resource": "en-json",
                    "language": "fr",
                    "changes": 4,
                    # untranslated in Transifex, and replacing a translation
                    "new": 2,
                    "changed": 2,
                    "lines": [
                        {
                            "key": "changed",
                            "op": "~",
                            "transifex": "Changé",
                            "local": "Changé 2",
                        },
                        {
                            "key": "edited",
                            "op": "~",
                            "transifex": "Édité",
                            "local": "Édité 2",
                        },
                        # the two untranslated ones are counted in `new`, not listed
                    ],
                    "lines_more": 0,
                    "reviewed_overwritten": ["edited"],
                    # `plain` is the source text: reviewed, or untranslated
                    "unclear_untranslated": 1,
                    "ignored_keys": 1,
                }
            ],
            "warning": {"files": [FR_JSON], "count": 1},
            "named_unknown": [],
            "left_out": [],
            "commands": {
                "cli": [f"tx push -t -f -l fr -r {ID}"],
                "mcp": {
                    "upload_translation": [
                        {
                            "organization": "eval-org",
                            "project": "web-app",
                            "shell": "posix",
                            "files": [
                                {
                                    "resource": "en-json",
                                    "language": "fr",
                                    "path": FR_JSON,
                                    "bytes": len((root / FR_JSON).read_bytes()),
                                    "sha256": _sha256(root / FR_JSON),
                                    "i18n_format": "KEYVALUEJSON",
                                }
                            ],
                        }
                    ]
                },
            },
            "nothing": False,
        },
    )
    tx_main.parse_args(shlex.split(value["commands"]["cli"][0])[1:])
    preview = json.loads((folder / "preview.json").read_text(encoding="utf-8"))
    sent = {k: local[k] for k in ("changed", "edited", "new", "plain")}
    # with Transifex's texts of the reviewed ones the check after reads; not
    # `plain`'s source text, which may be no translation at all
    reviewed = {"edited": "Édité"}
    assert preview == {
        "op": "push_translations",
        "resources": {ID: {"fr": sent}},
        "reviewed": {ID: {"fr": reviewed}},
    }


TEMPLATES = {
    "PO": ("po", 'msgid "a"\nmsgstr "{a}"\n\nmsgid "b"\nmsgstr "{b}"\n'),
    "YML": ("yml", '{lang}:\n  a: "{a}"\n  b: "{b}"\n'),
    "ANDROID": (
        "xml",
        '<resources>\n  <string name="a">{a}</string>\n'
        '  <string name="b">{b}</string>\n</resources>\n',
    ),
    "XLIFF": (
        "xlf",
        '<xliff version="1.2"><file source-language="en" target-language="{lang}"'
        ' datatype="plaintext" original="x"><body>'
        '<trans-unit id="a"><source>A</source><target>{a}</target></trans-unit>'
        '<trans-unit id="b"><source>B</source><target>{b}</target></trans-unit>'
        "</body></file></xliff>",
    ),
    "STRUCTURED_JSON": (
        "json",
        '{{"a": {{"string": "{a}"}}, "b": {{"string": "{b}"}}}}',
    ),
    "ARB": ("arb", '{{"@@locale": "{lang}", "a": "{a}", "b": "{b}"}}'),
}


@pytest.mark.parametrize(
    ("fmt", "reviewed_b", "unclear"),
    [
        # an unreviewed string holds the source text: one equal to it is unclear
        ("STRUCTURED_JSON", "B", 1),
        ("ARB", "B", 1),
        # an unreviewed string is empty or left out
        ("PO", "", None),
        ("YML", "", None),
        ("ANDROID", "", None),
        ("XLIFF", "", None),
    ],
)
def test_the_reviewed_rule_per_format(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    fmt: str,
    reviewed_b: str,
    unclear: Optional[int],
) -> None:
    ext, template = TEMPLATES[fmt]
    source, french = f"x/en.{ext}", f"x/fr.{ext}"
    config = CONFIG.replace("r:en-json", "r:x").replace("src/locales", "x")
    config = config.replace(".json", f".{ext}").replace("KEYVALUEJSON", fmt)

    def text(lang: str, a: str, b: str) -> str:
        return template.format(lang=lang, a=a, b=b)

    root = repo(config, {source: text("en", "A", "B"), french: text("fr", "A2", "B2")})
    # `b`'s translation is the source text
    transifex = {source: text("en", "A", "B"), french: text("fr", "A1", "B")}
    reviewed = {french: text("fr", "A1", reviewed_b)}
    folder = _translation_fetch(root, transifex, reviewed, resource="x")
    (file,) = diff(root, folder, op="push_translations")[1]["files"]
    # only the replaced translation is listed; the new one is counted
    assert [line["op"] for line in file["lines"]] == ["~"]
    assert (file["new"], file["changed"]) == (1, 1)
    assert file["reviewed_overwritten"] == ["a"]
    assert file.get("unclear_untranslated") == unclear


LANGUAGES = (
    "af ar bg ca cs da de el es et fi fr he hi hr hu id it ja ko lt lv nl no pl pt"
)


def test_translation_push_diff_shows_20_lines_and_25_files_a_call(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    codes = tuple(LANGUAGES.split())
    paths = [f"src/locales/{code}.json" for code in codes]
    long = "x" * 100
    root = repo(files={EN: "{}", **{p: json.dumps({"k": long}) for p in paths}})
    transifex = {EN: '{"k": "K"}', **{p: '{"k": "Old"}' for p in paths}}
    folder = _translation_fetch(root, transifex, languages=codes)
    value = diff(root, folder, op="push_translations")[1]
    files = value["files"]
    assert [f["path"] for f in files] == sorted(paths)
    assert [(len(f["lines"]), f["lines_more"]) for f in files] == [(1, 0)] * 20 + [
        (0, 1)
    ] * 6
    assert files[0]["lines"][0]["local"] == long[:80]
    calls = value["commands"]["mcp"]["upload_translation"]
    uploads = [f for call in calls for f in call["files"]]
    assert [len(call["files"]) for call in calls] == [25, 1]
    assert [(f["path"], f["sha256"]) for f in uploads] == [
        (p, _sha256(root / p)) for p in sorted(paths)
    ]
    assert value["commands"]["cli"] == [
        f"tx push -t -f -l {','.join(sorted(codes))} -r {ID}"
    ]


def test_a_source_push_preview_lists_another_files_replaced_text_first(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    # the second resource's file sorts after the first, whose added keys
    # alone would fill the window
    other = "zz/en.json"
    added = json.dumps({f"a{n:02}": "New" for n in range(25)})
    root = repo(
        CONFIG + SECOND.replace("admin/", "zz/"), {EN: added, other: '{"z": "Z2"}'}
    )
    folder = _push_fetch(
        root, {EN: "{}", other: '{"z": "Z"}'}, resources=["en-json", "admin-json"]
    )
    resources = diff(root, folder, op="push_source")[1]["resources"]
    by_file = {r["id"].split(".", 1)[1]: r for r in resources}
    assert [line["op"] for line in by_file["admin-json"]["lines"]] == ["~"]
    assert sum(len(r["lines"]) for r in resources) == 20


def test_translation_push_diff_lists_only_the_translations_it_replaces(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    keys = [f"a{n:02}" for n in range(25)] + ["z1", "z2", "z3"]
    root = repo(files={EN: "{}", FR_JSON: json.dumps({k: "Fr " + k for k in keys})})
    source = json.dumps({k: k.upper() for k in keys})
    # the a.. keys have no French yet; the z.. keys hold another translation
    french = json.dumps({k: "Old" for k in keys if k.startswith("z")})
    folder = _translation_fetch(root, {EN: source, FR_JSON: french})
    (file,) = diff(root, folder, op="push_translations")[1]["files"]
    assert (file["new"], file["changed"]) == (25, 3)
    assert [(line["key"], line["op"]) for line in file["lines"]] == [
        ("z1", "~"),
        ("z2", "~"),
        ("z3", "~"),
    ]
    assert file["lines_more"] == 0


def test_the_warning_page_gives_both_texts_of_each_reviewed_key(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    long = "x" * 100
    de, fr = "src/locales/de.json", FR_JSON
    root = repo(files={EN: "{}", de: _strings(30, long), fr: _strings(30, long)})
    old = json.loads(_strings(30, "old"))
    # French `k00` is the source text: unclear, so only counted
    french = {**old, "k00": "src 0"}
    transifex = {EN: _strings(30, "src"), de: json.dumps(old), fr: json.dumps(french)}
    # German `k29` is unreviewed: its reviewed-mode text is the source text
    reviewed = {de: json.dumps({**old, "k29": "src 29"}), fr: json.dumps(french)}
    folder = _translation_fetch(root, transifex, reviewed, languages=("de", "fr"))
    value = diff(root, folder, op="push_translations")[1]
    assert value["warning"] == {"files": [de, fr], "count": 58}
    assert [f.get("unclear_untranslated") for f in value["files"]] == [None, 1]
    pages = [
        diff(root, folder, "--page", str(n), "--warning", op="push_translations")[1]
        for n in (1, 2)
    ]
    assert [(p["page"], p["pages"], len(p["lines"])) for p in pages] == [
        (1, 2, 50),
        (2, 2, 8),
    ]
    every = [line for page in pages for line in page["lines"]]
    assert [(line["file"], line["key"]) for line in every] == [
        (de, f"k{i:02}") for i in range(29)
    ] + [(fr, f"k{i:02}") for i in range(1, 30)]
    assert every[0] == {
        "file": de,
        "key": "k00",
        "op": "~",
        "transifex": "old 0",
        "local": long[:80],
    }
    assert every[29] == {**every[0], "file": fr, "key": "k01", "transifex": "old 1"}
    assert long not in json.dumps(pages)
    args = ("--page", "1", "--warning", "--file", fr)
    assert diff(root, folder, *args, op="push_translations")[1]["lines"] == every[29:]


def test_a_file_left_out_keeps_the_other_files_changes(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    codes = ("de", "fr", "it", "pt")
    paths = {code: f"src/locales/{code}.json" for code in codes}
    root = repo(files={EN: "{}", **{p: '{"a": "Local"}' for p in paths.values()}})
    transifex = {EN: '{"a": "A"}', **{p: '{"a": "Á"}' for p in paths.values()}}
    reviewed = {p: '{"a": "A"}' for p in paths.values()}
    folder = _translation_fetch(root, transifex, reviewed, languages=codes)
    # a failed fetch of German, of Italian's reviewed file, and a local file gone
    (folder / "tx" / paths["de"]).unlink()
    (folder / "reviewed" / paths["it"]).unlink()
    (root / paths["pt"]).unlink()
    value = diff(root, folder, op="push_translations")[1]
    assert [f["path"] for f in value["files"]] == [paths["fr"]]
    assert value["left_out"] == [
        {"path": paths["de"], "language": "de", "reason": "not-fetched"},
        {"path": paths["it"], "language": "it", "reason": "not-fetched"},
        {"path": paths["pt"], "language": "pt", "reason": "missing"},
    ]
    assert value["commands"]["cli"] == [f"tx push -t -f -l fr -r {ID}"]
    # the developer leaves French out
    narrowed = diff(root, folder, "--languages", "DE,it", op="push_translations")[1]
    assert (narrowed["files"], narrowed["nothing"]) == ([], True)
    assert narrowed["commands"] == {"cli": [], "mcp": {"upload_translation": []}}
    assert [entry["language"] for entry in narrowed["left_out"]] == ["de", "it"]


def test_a_local_language_code_picks_each_resources_own_language(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    # `pt` is Transifex's `pt_BR` for one resource and `pt` for the other
    config = CONFIG + "lang_map = pt_BR: pt\n" + SECOND
    files = {EN: "{}", "admin/en.json": "{}"}
    files.update({"src/locales/pt.json": '{"a": "L"}', "admin/pt.json": '{"a": "L"}'})
    root = repo(config, files)
    request = _request(
        resources=["en-json", "admin-json"],
        stats=[_row("pt"), _row("pt_BR")],
        languages=["pt", "pt_BR"],
    )
    result = sync_files.fetch(root, "push_translations", "cli", request)
    transifex = {EN: '{"a": "A"}', "src/locales/pt.json": '{"a": "T"}'}
    transifex.update({"admin/en.json": '{"a": "A"}', "admin/pt.json": '{"a": "T"}'})
    folder = _fill(Path(result["fetch"]), transifex)
    value = diff(root, folder, "--languages", "pt", op="push_translations")[1]
    assert [(f["path"], f["language"]) for f in value["files"]] == [
        ("admin/pt.json", "pt"),
        ("src/locales/pt.json", "pt_BR"),
    ]


def test_a_language_the_fetch_left_out_is_named_and_the_rest_previewed(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    root = repo(files={EN: "{}", FR_JSON: '{"a": "Local"}'})
    folder = _translation_fetch(root, {EN: '{"a": "A"}', FR_JSON: '{"a": "Á"}'})
    value = diff(root, folder, "--languages", "fr,es", op="push_translations")[1]
    assert value["named_unknown"] == ["es"]
    assert [f["path"] for f in value["files"]] == [FR_JSON]
    alone = diff(root, folder, "--languages", "es", op="push_translations")[1]
    assert (alone["named_unknown"], alone["files"], alone["nothing"]) == (
        ["es"],
        [],
        True,
    )


def test_a_local_file_as_transifex_holds_it_is_no_change(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    source = '{"a": "A", "b": "B"}'
    # another layout, order and line ends
    local = '{\r\n  "b": "Bé",\r\n  "a": "Á"\r\n}\r\n'
    root = repo(files={EN: source, FR_JSON: local})
    transifex = {EN: source, FR_JSON: '{"a": "Á", "b": "Bé"}'}
    folder = _translation_fetch(root, transifex)
    nothing = {"files": [], "left_out": [], "nothing": True}
    value = diff(root, folder, op="push_translations")[1]
    assert {name: value[name] for name in nothing} == nothing
    (root / FR_JSON).write_bytes((folder / "tx" / FR_JSON).read_bytes())
    value = diff(root, folder, op="push_translations")[1]
    assert {name: value[name] for name in nothing} == nothing
    # a local file that stops parsing is left out with the rule it breaks
    (root / FR_JSON).write_text('{"a": ', encoding="utf-8")
    value = diff(root, folder, op="push_translations")[1]
    assert value["left_out"] == [
        {"path": FR_JSON, "language": "fr", "reason": "unparseable"}
    ]
    (root / FR_JSON).write_text('{"a": "A", "a": "B"}', encoding="utf-8")
    value = diff(root, folder, op="push_translations")[1]
    assert value["left_out"] == [
        {"path": FR_JSON, "language": "fr", "reason": "duplicate-key"}
    ]


@pytest.mark.parametrize("broken", ["translation", "source"])
def test_transifexs_copy_that_doesnt_parse_is_not_blamed_on_the_local_file(
    repo: Callable[..., Path], diff: Callable[..., Result], broken: str
) -> None:
    root = repo(files={EN: '{"a": "A"}', FR_JSON: '{"a": "Local"}'})
    transifex = {EN: '{"a": "A"}', FR_JSON: '{"a": "Á"}'}
    transifex[FR_JSON if broken == "translation" else EN] = '{"a": '
    folder = _translation_fetch(root, transifex)
    value = diff(root, folder, op="push_translations")[1]
    assert value["left_out"] == [
        {"path": FR_JSON, "language": "fr", "reason": "fetched-unparseable"}
    ]


def _x_config(fmt: str) -> Tuple[str, str, str]:
    """`.tx/config` of a resource `x` in `fmt`, a `TEMPLATES` key, with its
    source and French files."""
    ext = TEMPLATES[fmt][0]
    source, french = f"x/en.{ext}", f"x/fr.{ext}"
    config = CONFIG.replace("r:en-json", "r:x").replace("src/locales", "x")
    config = config.replace(".json", f".{ext}").replace("KEYVALUEJSON", fmt)
    return config, source, french


@pytest.mark.parametrize(
    ("fmt", "old", "new", "keys"),
    [
        # Transifex skips a fuzzy PO translation
        ("PO", 'msgid "a"', '#, fuzzy\nmsgid "a"', ["b"]),
        # but imports one that needs translation in XLIFF
        ("XLIFF", "<target>A2", '<target state="needs-translation">A2', ["a", "b"]),
    ],
)
def test_a_flagged_local_translation_is_pushed_as_transifex_imports_it(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    fmt: str,
    old: str,
    new: str,
    keys: List[str],
) -> None:
    config, source, french = _x_config(fmt)
    template = TEMPLATES[fmt][1]
    local = template.format(lang="fr", a="A2", b="B2").replace(old, new)
    assert new in local
    root = repo(
        config, {source: template.format(lang="en", a="A", b="B"), french: local}
    )
    transifex = {
        source: template.format(lang="en", a="A", b="B"),
        french: template.format(lang="fr", a="A1", b="B1"),
    }
    folder = _translation_fetch(root, transifex, resource="x")
    (file,) = diff(root, folder, op="push_translations")[1]["files"]
    assert [line["key"] for line in file["lines"]] == keys


def test_an_icu_plural_whose_forms_only_change_layout_is_no_change(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    source = _utf8(
        {
            "n": "{count, plural, one {# file} other {# files}}",
            "m": "{c, plural, one {# one} other {# two}}",
        }
    )
    local = {
        # one line per form, in another order
        "n": "{count, plural,\n  other {# fichiers}\n  one {# fichier}\n}",
        "m": "{c, plural, one {# un}  other {# deux}}",
    }
    root = repo(files={EN: source, FR_JSON: _utf8(local)})
    before = {
        "n": "{count, plural, one {# fichier} other {# fichiers}}",
        "m": "{c, plural, one {# uno} other {# dos}}",
    }
    reviewed = {FR_JSON: _utf8(before)}
    earlier = _translation_fetch(root, {EN: source, FR_JSON: _utf8(before)}, reviewed)
    (file,) = diff(root, earlier, op="push_translations")[1]["files"]
    assert [(line["key"], line["op"]) for line in file["lines"]] == [("m", "~")]
    assert file["reviewed_overwritten"] == ["m"]
    # Transifex writes the forms back with single spaces
    held = {**before, "m": "{c, plural, one {# un} other {# deux}}"}
    again = _translation_fetch(root, {EN: source, FR_JSON: _utf8(held)})
    (checked,) = after(earlier, again, op="push_translations")[1]["files"]
    assert (checked["found"], checked["not_applied"]) == (1, [])


def test_a_structured_json_icu_plural_whose_forms_only_change_layout_is_no_change(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    def structured(n: str, m: str) -> str:
        strings = {"n": {"string": n}, "m": {"string": m}}
        return json.dumps(strings, ensure_ascii=False)

    source = structured("{n, plural, one {# item} other {# items}}", "M")
    local = structured("{n, plural,\n  one {# élément}\n  other {# éléments}\n}", "Ml")
    before = structured("{n, plural, one {# élément} other {# éléments}}", "Mt")
    config = CONFIG.replace("KEYVALUEJSON", "STRUCTURED_JSON")
    root = repo(config, {EN: source, FR_JSON: local})
    earlier = _translation_fetch(root, {EN: source, FR_JSON: before})
    (file,) = diff(root, earlier, op="push_translations")[1]["files"]
    assert [(line["key"], line["op"]) for line in file["lines"]] == [("m", "~")]
    # Transifex holds the plural on one line after the push
    held = structured("{n, plural, one {# élément} other {# éléments}}", "Ml")
    again = _translation_fetch(root, {EN: source, FR_JSON: held})
    (checked,) = after(earlier, again, op="push_translations")[1]["files"]
    assert (checked["found"], checked["not_applied"]) == (1, [])


def test_after_a_translation_push_an_unclear_key_still_as_the_source_is_not_confirmed(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    source = '{"a": "A"}'
    root = repo(files={EN: source, FR_JSON: '{"a": "La"}'})
    # Transifex's text is the source text: reviewed so, or untranslated
    transifex = {EN: source, FR_JSON: source}
    earlier = _translation_fetch(root, transifex, {FR_JSON: source})
    (file,) = diff(root, earlier, op="push_translations")[1]["files"]
    assert (file["reviewed_overwritten"], file["unclear_untranslated"]) == ([], 1)
    # a push that applied nothing: never told kept
    again = _translation_fetch(root, transifex)
    assert after(earlier, again, op="push_translations") == (
        0,
        {
            "ok": False,
            "files": [
                {
                    "path": FR_JSON,
                    "id": ID,
                    "language": "fr",
                    "expected": 1,
                    "found": 0,
                    "kept": [],
                    "not_applied": [{"key": "a", "expected": "La", "found": "A"}],
                    "not_applied_more": 0,
                }
            ],
        },
    )


def test_a_translation_push_diff_of_the_resources_named(
    repo: Callable[..., Path], diff: Callable[..., Result]
) -> None:
    files = {EN: '{"a": "A"}', FR_JSON: '{"a": "La"}'}
    files.update({"admin/en.json": '{"b": "B"}', "admin/fr.json": '{"b": "Lb"}'})
    root = repo(CONFIG + SECOND, files)
    stats = {"en-json": [_row("fr")], "admin-json": [_row("fr")]}
    request = _request(resources=["en-json", "admin-json"], stats=stats)
    result = sync_files.fetch(root, "push_translations", "cli", _read(request))
    transifex = {EN: '{"a": "A"}', FR_JSON: '{"a": "Ta"}'}
    transifex.update({"admin/en.json": '{"b": "B"}', "admin/fr.json": '{"b": "Tb"}'})
    folder = _fill(Path(result["fetch"]), transifex)
    both = diff(root, folder, op="push_translations")[1]
    assert [f["path"] for f in both["files"]] == ["admin/fr.json", FR_JSON]
    admin = "web-app.admin-json"
    value = diff(root, folder, "--resources", admin, op="push_translations")[1]
    assert [f["path"] for f in value["files"]] == ["admin/fr.json"]
    assert value["commands"]["cli"] == [f"tx push -t -f -l fr -r {admin}"]
    (call,) = value["commands"]["mcp"]["upload_translation"]
    assert [f["path"] for f in call["files"]] == ["admin/fr.json"]


def test_after_a_translation_push_a_kept_structured_key_shows_as_the_file_does(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    def structured(text: str) -> str:
        return json.dumps({"a.b": {"string": text}})

    config = CONFIG.replace("KEYVALUEJSON", "STRUCTURED_JSON")
    root = repo(config, {EN: structured("A"), FR_JSON: structured("La")})
    # reviewed in Transifex, which keeps it for a push by a non-reviewer
    transifex = {EN: structured("A"), FR_JSON: structured("Ta")}
    earlier = _translation_fetch(root, transifex, {FR_JSON: structured("Ta")})
    (file,) = diff(root, earlier, op="push_translations")[1]["files"]
    assert file["reviewed_overwritten"] == ["a.b"]
    again = _translation_fetch(root, transifex)
    (checked,) = after(earlier, again, op="push_translations")[1]["files"]
    assert (checked["kept"], checked["not_applied"]) == (["a.b"], [])


def test_after_a_translation_push_shows_a_key_once_as_the_file_does(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    # a key holding a backslash before a dot, which Transifex escapes too
    source = '{"a\\\\.b": "A"}'
    root = repo(files={EN: source, FR_JSON: '{"a\\\\.b": "La"}'})
    transifex = {EN: source, FR_JSON: '{"a\\\\.b": "Ta"}'}
    earlier = _translation_fetch(root, transifex)
    assert diff(root, earlier, op="push_translations")[0] == 0
    again = _translation_fetch(root, transifex)
    (file,) = after(earlier, again, op="push_translations")[1]["files"]
    shown = "a" + "\\" * 4 + ".b"
    assert file["not_applied"] == [{"key": shown, "expected": "La", "found": "Ta"}]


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


def test_apply_writes_the_fetched_bytes_and_leaves_the_folder_to_clean(
    repo: Callable[..., Path], diff: Callable[..., Result], apply: Callable[..., Result]
) -> None:
    root, folder = _previewed(repo, diff)
    fetched = {path: (folder / "tx" / path).read_bytes() for path in (FR, DE)}
    assert apply(root, folder) == (0, {"written": [FR], "created": [DE], "skipped": []})
    assert {path: (root / path).read_bytes() for path in (FR, DE)} == fetched
    assert folder.exists()


@pytest.mark.parametrize(
    ("local", "fetched", "written"),
    [
        (
            b'\xef\xbb\xbf{\r\n"a": "L"\r\n}\r\n',
            b'{\n"a": "T"\n}\n',
            b'\xef\xbb\xbf{\r\n"a": "T"\r\n}\r\n',
        ),
        (
            b'{\n"a": "L"\n}\n',
            b'\xef\xbb\xbf{\r\n"a": "T"\r\n}\r\n',
            b'{\n"a": "T"\n}\n',
        ),
    ],
    ids=["bom-crlf", "lf"],
)
def test_apply_keeps_the_local_byte_order_mark_and_line_endings(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    apply: Callable[..., Result],
    local: bytes,
    fetched: bytes,
    written: bytes,
) -> None:
    root = repo(NESTED, {"locales/en/app.json": '{"a": "A"}', FR: ""})
    (root / FR).write_bytes(local)
    folder = _pull_fetch(root, {FR: ""}, ["fr"])
    (folder / "tx" / FR).write_bytes(fetched)
    assert diff(root, folder, op="pull_translations")[1]["files"][0]["path"] == FR
    assert apply(root, folder)[1]["written"] == [FR]
    assert (root / FR).read_bytes() == written


def test_a_download_the_check_did_not_confirm_is_never_written(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    apply: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repo(NESTED, {"locales/en/app.json": '{"a": "A"}', FR: '{"a": "Local"}'})
    transifex = {FR: '{"a": "Transifex"}', DE: '{"a": "Ä"}'}
    folder = _pull_fetch(root, transifex, ["de", "fr"], route="mcp")
    # the error body a download cut off leaves at the file's path; its
    # transfer isn't `done`, so the check gets only the other file
    (folder / "tx" / FR).write_bytes(b'{"status": "failed", "error": {"code": "x"}}')
    de = folder / "tx" / DE
    done = [{"path": f"tx/{DE}", "bytes": de.stat().st_size, "sha256": _sha256(de)}]
    args = ["check", "--fetch", str(folder)]
    assert _main(monkeypatch, capsys, args, json.dumps({"files": done}))[1]["ok"]
    value = diff(root, folder, op="pull_translations")[1]
    assert value["left_out"] == [{"path": FR, "reason": "not-fetched"}]
    assert apply(root, folder)[1]["created"] == [DE]
    assert (root / FR).read_text(encoding="utf-8") == '{"a": "Local"}'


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
    assert folder.exists()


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


@pytest.mark.parametrize("where", ["elsewhere", "other name", "fetch name"])
def test_clean_refuses_a_missing_folder(
    where: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # a fetch folder's name outside the temp folder, another name inside it,
    # or a fetch folder's name and place with no folder (a mistyped path)
    temp = Path(tempfile.gettempdir())
    missing = {
        "elsewhere": tmp_path / "transifex-sync-gone",
        "other name": temp / "other-gone",
        "fetch name": temp / "transifex-sync-gone",
    }[where]
    assert _main(monkeypatch, capsys, ["clean", "--fetch", str(missing)], "") == (
        1,
        {"error": "not a fetch folder", "path": str(missing)},
    )


def test_a_fetch_folder_holding_the_working_directory_is_removed(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = repo(files={"src/locales/fr.json": '{"a": "Old"}'})
    folder = _pull_fetch(root, {"src/locales/fr.json": '{"a": "New"}'}, ["fr"])
    assert diff(root, folder, op="pull_translations")[0] == 0
    removing = shutil.rmtree

    def windows_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        # Windows can't remove the working directory or a folder holding it
        here = os.path.normcase(os.path.realpath(os.getcwd()))
        gone = os.path.normcase(os.path.realpath(path))
        if os.path.commonpath([here, gone]) == gone:
            raise PermissionError(32, "in use by another process", str(path))
        removing(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", windows_rmtree)
    # where the CLI fetch line leaves a shell that keeps its folder
    monkeypatch.chdir(folder / "tx")
    code, value = _main(monkeypatch, capsys, ["clean", "--fetch", str(folder)], "")
    assert code == 0, value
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


def test_after_a_failed_upload_reports_only_the_failure(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    # Transifex holds what it had: its unchanged strings aren't kept ones
    root = repo(files={EN: LOCAL, FR_JSON: '{"ch": "Local"}'})
    earlier, again = _pushed(root, diff, BEFORE)
    assert after(earlier, again, "--failed", EN) == (
        0,
        {"ok": False, "resources": [{"id": ID, "failed": True}]},
    )
    assert after(earlier, again, "--failed", FR_JSON) == (
        1,
        {"error": "unknown file", "path": FR_JSON},
    )
    transifex = {EN: LOCAL, FR_JSON: '{"ch": "Reviewed"}'}
    earlier = _translation_fetch(root, transifex, {FR_JSON: '{"ch": "Reviewed"}'})
    assert diff(root, earlier, op="push_translations")[0] == 0
    again = _translation_fetch(root, transifex)
    where = {"path": FR_JSON, "id": ID, "language": "fr"}
    assert after(earlier, again, "--failed", FR_JSON, op="push_translations") == (
        0,
        {"ok": False, "files": [{**where, "failed": True}]},
    )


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


# Transifex's `fr_FR` is the developer's `fr`
YML_CONFIG = """\
[o:eval-org:p:web-app:r:x]
file_filter = x/<lang>.yml
source_file = x/en.yml
source_lang = en
type = YML
lang_map = fr_FR: fr
"""
FR_YML = "x/fr.yml"


def _yml(lang: str, greeting: str, other: str) -> str:
    return (
        f'{lang}:\n  greeting: "{greeting}"\n'
        f'  cart:\n    items:\n      one: "1 item"\n      other: "{other}"\n'
    )


def _translations_pushed(
    root: Path, diff: Callable[..., Result], transifex: Optional[str]
) -> Tuple[Path, Path]:
    """A previewed translation push of `root`, and the fetch after it holding
    `transifex` as the French file, or none."""
    source = {"x/en.yml": _yml("en", "Hello", "%{count} items")}
    before = {**source, FR_YML: _yml("fr", "Bonjour", "%{count} objets")}
    earlier = _translation_fetch(root, before, languages=("fr_FR",), resource="x")
    assert diff(root, earlier, op="push_translations")[0] == 0
    again = {**source, **({} if transifex is None else {FR_YML: transifex})}
    return earlier, _translation_fetch(root, again, languages=("fr_FR",), resource="x")


@pytest.mark.parametrize(
    ("transifex", "expected"),
    [
        (
            _yml("fr", "Salut", "%{count} articles"),
            {
                "expected": 2,
                "found": 2,
                "kept": [],
                "not_applied": [],
                "not_applied_more": 0,
            },
        ),
        (
            _yml("fr", "Bonjour", "%{count} articles"),
            {
                "expected": 2,
                "found": 1,
                "kept": [],
                "not_applied": [
                    {"key": "greeting", "expected": "Salut", "found": "Bonjour"}
                ],
                "not_applied_more": 0,
            },
        ),
        # one plural form not as pushed
        (
            _yml("fr", "Salut", "%{count} objets"),
            {
                "expected": 2,
                "found": 1,
                "kept": [],
                "not_applied": [
                    {
                        "key": "cart.items",
                        "expected": {"one": "1 item", "other": "%{count} articles"},
                        "found": {"one": "1 item", "other": "%{count} objets"},
                    }
                ],
                "not_applied_more": 0,
            },
        ),
        # not in Transifex after the push: not confirmed
        (None, {"not_fetched": True}),
        ("fr: [", {"unreadable": "file-parse"}),
    ],
    ids=["all-held", "one-mismatch", "plural-mismatch", "not-fetched", "unreadable"],
)
def test_after_a_translation_push_reports_each_file_and_language(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    after: Callable[..., Result],
    transifex: Optional[str],
    expected: Dict[str, Any],
) -> None:
    local = _yml("fr", "Salut", "%{count} articles")
    root = repo(YML_CONFIG, {"x/en.yml": "en: {}\n", FR_YML: local})
    earlier, again = _translations_pushed(root, diff, transifex)
    where = {"path": FR_YML, "id": "web-app.x", "language": "fr_FR"}
    assert after(earlier, again, op="push_translations") == (
        0,
        {"ok": expected.get("found") == 2, "files": [{**where, **expected}]},
    )


def test_after_a_translation_push_a_reviewed_translation_transifex_kept_is_no_failure(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    source = '{"a": "A", "b": "B"}'
    root = repo(files={EN: source, FR_JSON: '{"a": "La", "b": "Lb"}'})
    transifex = {EN: source, FR_JSON: '{"a": "Ra", "b": "Tb"}'}
    reviewed = {FR_JSON: '{"a": "Ra", "b": "B"}'}
    earlier = _translation_fetch(root, transifex, reviewed)
    assert diff(root, earlier, op="push_translations")[0] == 0
    # only a reviewer of the language overwrites a reviewed translation
    again = _translation_fetch(root, {EN: source, FR_JSON: '{"a": "Ra", "b": "Lb"}'})
    where = {"path": FR_JSON, "id": ID, "language": "fr"}
    assert after(earlier, again, op="push_translations") == (
        0,
        {
            "ok": True,
            "files": [
                {
                    **where,
                    "expected": 2,
                    "found": 1,
                    "kept": ["a"],
                    "not_applied": [],
                    "not_applied_more": 0,
                }
            ],
        },
    )


@pytest.mark.parametrize(
    "args",
    [
        ["--languages", "fr"],
        ["--languages", "de"],
        ["--resources", ID],
        ["--resources", ID, "--languages", "fr,de"],
    ],
)
def test_after_a_translation_push_ignores_the_preview_narrowing(
    repo: Callable[..., Path],
    diff: Callable[..., Result],
    after: Callable[..., Result],
    args: List[str],
) -> None:
    source = '{"a": "A"}'
    root = repo(files={EN: source, FR_JSON: '{"a": "La"}'})
    transifex = {EN: source, FR_JSON: '{"a": "Ta"}'}
    earlier = _translation_fetch(root, transifex)
    assert diff(root, earlier, op="push_translations")[0] == 0
    again = _translation_fetch(root, {EN: source, FR_JSON: '{"a": "La"}'})
    # the earlier preview holds only the files it narrowed to
    unnarrowed = after(earlier, again, op="push_translations")
    assert unnarrowed[0] == 0
    assert after(earlier, again, *args, op="push_translations") == unnarrowed


def test_after_a_source_push_refuses_a_translation_narrowing(
    repo: Callable[..., Path], diff: Callable[..., Result], after: Callable[..., Result]
) -> None:
    root = repo(files={EN: LOCAL})
    earlier, again = _pushed(root, diff, LOCAL)
    assert after(earlier, again, "--languages", "fr") == (
        1,
        {"error": "usage", "option": "--languages"},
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
    # as the MCP stats tool returns them
    wrapped = {"stats": {"result": project}}
    code, value = _main(monkeypatch, capsys, ["progress"], json.dumps(wrapped))
    assert (code, value["summary"]) == (0, "de 50% (1/2)")


def test_rows_unwrap_the_mcp_result() -> None:
    row = _row("fr")
    assert sync_files._rows({"result": [row]}) == [{**row, "resource": None}]
    assert sync_files._rows({"en-json": {"result": [row]}}) == [
        {**row, "resource": "en-json"}
    ]
    # a resource whose slug is `result`
    assert sync_files._rows({"result": [row]}, slugs=["result"]) == [
        {**row, "resource": "result"}
    ]


@pytest.mark.parametrize("op", sync_files.OPS)
def test_fetch_takes_the_languages_and_stats_as_the_mcp_tools_return_them(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    root = repo()
    bare = _request(stats={"en-json": [_row("fr")]})
    wrapped = {
        **bare,
        "languages": {"result": ["fr"]},
        "stats": {"en-json": {"result": [_row("fr")]}},
    }
    expected = _ok(fetch(root, op=op, request=bare))
    found = _ok(fetch(root, op=op, request=wrapped))
    assert {**found, "fetch": None} == {**expected, "fetch": None}
    project = {**bare, "stats": {"result": [_row("fr")]}}
    assert _ok(fetch(root, op=op, request=project))["resources"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("languages", {"result": "fr"}),
        ("languages", {"result": ["fr"], "more": []}),
        ("stats", {"result": "fr"}),
        ("stats", {"en-json": {"result": None}}),
    ],
)
def test_a_bad_wrapper_is_bad_input(
    repo: Callable[..., Path], fetch: Callable[..., Result], field: str, value: Any
) -> None:
    request = {**_request(stats=[_row("fr")]), field: value}
    assert fetch(repo(), op="push_translations", request=request) == (
        1,
        {"error": "bad input", "field": field},
    )


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
@pytest.mark.parametrize("op", sync_files.OPS)
def test_a_locale_file_linked_to_another_repo_file_is_left_out(
    repo: Callable[..., Path], fetch: Callable[..., Result], op: str
) -> None:
    root = repo(files={**FILES, "config/secrets.json": '{"key": "s3cret"}'})
    linked = "src/locales/fr.json" if op in TRANSLATION_OPS else EN
    (root / linked).unlink()
    (root / linked).symlink_to(root / "config" / "secrets.json")
    request = _request(stats=[_row("fr")])
    result = _ok(fetch(root, op=op, request=request))
    assert result["left_out"] == [{"path": linked, "reason": "symlink"}]
    # a translation push of no file fetches no source file either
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
