from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import locale_check
import pytest

SCRIPT = Path(locale_check.__file__)

EN = (
    "{\n"
    '  "greeting": "Hello {name}",\n'
    '  "cart.items": "{count, plural, one {# item} othr {# items}}",\n'
    '  "bye": "Bye"\n'
    "}\n"
)
DE = (
    "{\n"
    '  "greeting": "Hallo {nmae}",\n'
    '  "cart.items": "{count, plural, one {# Artikel} other {# Artikel}}",\n'
    '  "bye": "Tschüss"\n'
    "}\n"
)
FR = (
    "{\n"
    '  "greeting": "Bonjour {name}",\n'
    '  "cart.items": "{count, plural, one {# article} many {# articles} other {# articles}}",\n'
    '  "bye": "Salut"\n'
    "}\n"
)


def _tree(root: Path, files: Dict[str, Any]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
    return root


def _shop(root: Path, **more: Any) -> Path:
    return _tree(
        root,
        {
            "src/locales/en.json": EN,
            "src/locales/de.json": DE,
            "src/locales/fr.json": FR,
            **more,
        },
    )


def _run(
    repo: Path, *args: str, temp: Optional[Path] = None
) -> Tuple[int, Dict[str, Any], str]:
    env = dict(os.environ)
    if temp is not None:
        env.update(TMPDIR=str(temp), TEMP=str(temp), TMP=str(temp))
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "check", "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )
    return done.returncode, json.loads(done.stdout), done.stdout


def _check(repo: Path, *args: str) -> Dict[str, Any]:
    code, result, _ = _run(repo, *args)
    assert code == 0, result
    return result


def _symlink(link: Path, target: Path) -> None:
    try:
        os.symlink(str(target), str(link))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symlinks here: {type(exc).__name__}")


def _snapshot(root: Path) -> Dict[str, Tuple[bytes, float]]:
    return {
        str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# --- the result ------------------------------------------------------------------


def test_the_result_has_every_field(tmp_path: Path) -> None:
    result = _check(_shop(tmp_path), "--source-language", "en")
    assert result["files"] == {
        "listed": 3,
        "checked": 3,
        "with_findings": 2,
        "unparseable": 0,
        "not_checked": 0,
        "not_listed": 0,
    }
    assert result["counts"] == {
        "syntax": 0,
        "plural": 1,
        "variable": 1,
        "placeholder": 0,
        "html_xml": 0,
    }
    assert result["per_file"] == [
        {
            "file": "src/locales/de.json",
            "role": "translation",
            "format": "KEYVALUEJSON",
            "language": "de",
            "source_file": "src/locales/en.json",
            "syntax": "icu",
            "fixable": True,
            "status": "checked",
            "counts": {"variable": 1},
        },
        {
            "file": "src/locales/en.json",
            "role": "source",
            "format": "KEYVALUEJSON",
            "language": "en",
            "source_file": None,
            "syntax": "icu",
            "fixable": True,
            "status": "checked",
            "counts": {"plural": 1},
        },
        {
            "file": "src/locales/fr.json",
            "role": "translation",
            "format": "KEYVALUEJSON",
            "language": "fr",
            "source_file": "src/locales/en.json",
            "syntax": "icu",
            "fixable": True,
            "status": "checked",
            "counts": {},
        },
    ]
    variable, plural = result["findings"]
    assert variable["id"] == "F1"
    assert (variable["file"], variable["line"], variable["type"], variable["key"]) == (
        "src/locales/de.json",
        2,
        "variable",
        "greeting",
    )
    assert variable["rule"] == "variable-not-in-source"
    assert variable["rules"] == ["variable-not-in-source", "variable-missing"]
    assert plural["id"] == "F2"
    # a flat key with a dot takes Transifex's key form
    assert (plural["file"], plural["line"], plural["key"]) == (
        "src/locales/en.json",
        3,
        "cart\\.items",
    )
    assert plural["rules"] == ["plural-category-unknown", "plural-other-missing"]
    assert plural["detail"] == "'othr' is not a plural category; 'other' is missing"
    assert "in_source_text" not in plural
    assert result["unparseable"] == []
    assert result["not_compared"] == {"count": 0, "sample": []}
    assert result["not_checked"] == {"count": 0, "too_large": 0, "sample": []}
    assert result["configs"] == []
    assert result["errors"] == []
    assert result["flags"] == []


def test_a_file_that_does_not_parse_is_unparseable_with_its_error(
    tmp_path: Path,
) -> None:
    repo = _shop(tmp_path, **{"src/locales/de.json": '{\n  "greeting": "Hallo",,\n}\n'})
    result = _check(repo, "--source-language", "en")
    assert result["files"]["unparseable"] == 1
    [broken] = result["unparseable"]
    assert broken["file"] == "src/locales/de.json"
    assert [e["line"] for e in broken["errors"]] == [2]
    status = {f["file"]: f["status"] for f in result["per_file"]}
    assert status["src/locales/de.json"] == "unparseable"
    syntax = [f for f in result["findings"] if f["type"] == "syntax"]
    assert [(f["file"], f["line"], f["rule"]) for f in syntax] == [
        ("src/locales/de.json", 2, "file-parse")
    ]


def test_no_group_argument_runs_the_default_globs_and_a_glob_is_passed_on(
    tmp_path: Path,
) -> None:
    assert (
        _check(_shop(tmp_path / "a"), "--source-language", "en")["files"]["listed"] == 3
    )
    repo = _tree(
        tmp_path / "b",
        {"texts/en.json": '{"a": "A"}\n', "texts/de.json": '{"a": "B"}\n'},
    )
    assert _check(repo, "--source-language", "en")["files"]["listed"] == 0
    found = _check(repo, "--glob", "texts/<lang>.json", "--source-language", "en")
    assert [f["file"] for f in found["per_file"]] == ["texts/de.json", "texts/en.json"]


def test_files_limits_the_check_and_renumbers_the_findings(tmp_path: Path) -> None:
    repo = _shop(tmp_path)
    result = _check(
        repo,
        "--source-language",
        "en",
        "--files",
        "src/locales/en.json",
        "src/locales/xx.json",
    )
    assert [f["file"] for f in result["per_file"]] == ["src/locales/en.json"]
    assert [(f["id"], f["file"]) for f in result["findings"]] == [
        ("F1", "src/locales/en.json")
    ]
    assert result["files"]["not_listed"] == 1
    assert result["not_listed"] == ["src/locales/xx.json"]
    paired = _check(
        repo, "--source-language", "en", "--files", "src/locales/en.json", "--paired"
    )
    assert [f["file"] for f in paired["per_file"]] == [
        "src/locales/de.json",
        "src/locales/en.json",
        "src/locales/fr.json",
    ]
    # a translation is still compared with its source when only it is listed
    de = _check(repo, "--source-language", "en", "--files", "src/locales/de.json")
    assert [(f["id"], f["type"]) for f in de["findings"]] == [("F1", "variable")]


def test_a_malformed_token_in_a_po_msgid_is_in_the_source_text(tmp_path: Path) -> None:
    po = (
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
        '"Language: de\\n"\n\n'
        'msgid "Hello {name"\nmsgstr ""\n'
    )
    repo = _tree(tmp_path, {"locale/de/LC_MESSAGES/messages.po": po})
    result = _check(repo, "--source-language", "en")
    [finding] = result["findings"]
    assert finding["in_source_text"] is True
    assert (finding["type"], finding["rule"], finding["line"]) == (
        "variable",
        "variable-malformed",
        6,
    )


def test_an_unclear_source_language_is_flagged_and_not_compared(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"a": "{x}"}\n',
            "src/locales/de.json": '{"a": "{y}"}\n',
        },
    )
    result = _check(repo)
    assert result["flags"] == ["source-language-unclear"]
    assert result["findings"] == []
    assert result["not_compared"] == {
        "count": 2,
        "sample": [
            {"file": "src/locales/de.json", "key": None, "reason": "no-source-file"},
            {"file": "src/locales/en.json", "key": None, "reason": "no-source-file"},
        ],
    }
    assert {f["role"] for f in result["per_file"]} == {"unknown"}


def test_the_framework_decides_the_syntax(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"a": "Hi {{name}}"}\n',
            "src/locales/de.json": '{"a": "Hallo {{nmae}}"}\n',
        },
    )
    plain = _check(repo, "--source-language", "en")
    assert {f["syntax"] for f in plain["per_file"]} == {"generic"}
    i18n = _check(repo, "--source-language", "en", "--framework", "i18next")
    assert {f["syntax"] for f in i18n["per_file"]} == {"i18next"}
    assert [f["rule"] for f in i18n["findings"]] == ["variable-not-in-source"]
    icu = _check(
        repo, "--source-language", "en", "--framework", "i18next", "--icu-plugin"
    )
    assert {f["syntax"] for f in icu["per_file"]} == {"icu"}
    assert icu["flags"] == ["icu-plugin-assumed"]
    by_group = _check(repo, "--source-language", "en", "--framework", "g1=react-intl")
    assert {f["syntax"] for f in by_group["per_file"]} == {"icu"}


def test_a_file_that_is_not_utf8_is_not_fixable(tmp_path: Path) -> None:
    de = '{"greeting": "Hallo {nmae}"}\n'.encode("utf-16")
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"greeting": "Hello {name}", "b": "B"}\n',
            "src/locales/de.json": de,
        },
    )
    result = _check(repo, "--source-language", "en")
    fixable = {f["file"]: f["fixable"] for f in result["per_file"]}
    assert fixable == {"src/locales/de.json": False, "src/locales/en.json": True}
    assert [f["file"] for f in result["findings"]] == ["src/locales/de.json"]


def test_files_the_check_cannot_read_are_not_checked(tmp_path: Path) -> None:
    import inventory

    repo = _shop(
        tmp_path,
        **{
            "_locales/en/messages.json": '{"a": {"message": "A"}}\n',
            "src/locales/it.json": '{"a": "'
            + "a" * (inventory.MAX_FILE_BYTES + 1)
            + '"}\n',
        },
    )
    result = _check(repo, "--source-language", "en")
    assert result["not_checked"] == {
        "count": 2,
        "too_large": 0,
        "sample": [
            {
                "file": "_locales/en/messages.json",
                "reason": "format",
                "format": "CHROME",
            },
            {"file": "src/locales/it.json", "reason": "too-large", "format": None},
        ],
    }
    assert result["files"]["not_checked"] == 2
    assert result["files"]["listed"] == 5


def test_a_config_outside_the_repo_is_an_error(tmp_path: Path) -> None:
    code, result, _ = _run(_shop(tmp_path / "repo"), "--tx-config", "../config")
    assert code == 1
    assert result["error"] == "config refused"


# --- --parse-only ----------------------------------------------------------------


def test_parse_only_lists_the_files_that_do_not_parse_and_missing_plurals(
    tmp_path: Path,
) -> None:
    po_header = (
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
        '"Plural-Forms: nplurals=3; plural=(n%10==1 ? 0 : 1);\\n"\n\n'
    )
    po = (
        po_header + 'msgid "item"\nmsgid_plural "items"\nmsgstr[0] "a"\nmsgstr[1] "b"\n'
    )
    repo = _tree(
        tmp_path,
        {
            "src/locales/en.json": '{"n": "{count, plural, one {# item} other {# items}}", "a": "A"}\n',
            "src/locales/de.json": '{"n": "{count, plural, one {# x} other {# y}}", "a": "{bad"}\n',
            "src/locales/fr.json": '{"n": "{count, plural, one {# x} other {# y}}"}\n',
            "src/locales/it.json": '{"n": ,}\n',
            "locale/ru/LC_MESSAGES/django.po": po,
        },
    )
    result = _check(repo, "--source-language", "en", "--parse-only")
    assert set(result) == {
        "files",
        "unparseable",
        "not_checked",
        "plural_missing",
        "errors",
        "flags",
    }
    assert [u["file"] for u in result["unparseable"]] == ["src/locales/it.json"]
    assert result["plural_missing"] == [
        {"file": "locale/ru/LC_MESSAGES/django.po", "keys": 1, "sample": ["item"]},
        {"file": "src/locales/fr.json", "keys": 1, "sample": ["n"]},
    ]


def test_parse_only_never_lists_a_source_file_and_names_every_broken_file(
    tmp_path: Path,
) -> None:
    files: Dict[str, Any] = {
        "src/locales/en.json": '{"n": "{c, plural, one {#} othr {#}}"}\n'
    }
    for i in range(40):
        files[f"g/f{i:02d}/en.json"] = '{"a": ,}\n'
    repo = _tree(tmp_path, files)
    result = _check(
        repo, "--source-language", "en", "--glob", "g/*/<lang>.json", "--parse-only"
    )
    assert result["plural_missing"] == []
    assert len(result["unparseable"]) == 40
    assert "parseable" not in result


# --- size, order and side effects ------------------------------------------------


def test_five_thousand_findings_go_to_a_file_in_order(tmp_path: Path) -> None:
    files: Dict[str, Any] = {}
    for d in range(150):
        files[f"p/d{d:03d}/en.json"] = (
            json.dumps({f"k{i:02d}": "Hello {name}" for i in range(34)}) + "\n"
        )
        files[f"p/d{d:03d}/de.json"] = (
            json.dumps({f"k{i:02d}": "Hallo {nmae} " + "x" * 200 for i in range(34)})
            + "\n"
        )
    repo = _tree(tmp_path / "repo", files)
    temp = tmp_path / "tmp"
    temp.mkdir()
    code, line, stdout = _run(
        repo, "--glob", "p/*/<lang>.json", "--source-language", "en", temp=temp
    )
    assert code == 0
    assert len(stdout.encode("utf-8")) <= 4096
    assert Path(line["file"]).parent == temp
    assert line["counts"]["variable"] == 5100
    assert line["counts"]["checked"] == 300
    full = json.loads(Path(line["file"]).read_text(encoding="utf-8"))
    findings: List[Dict[str, Any]] = full["findings"]
    assert len(findings) == 5100
    assert [f["id"] for f in findings] == [f"F{i}" for i in range(1, 5101)]
    assert [(f["file"], f["line"]) for f in findings] == sorted(
        (f["file"], f["line"]) for f in findings
    )
    for f in findings:
        assert (
            len(f["excerpt"]) <= 60 and len(f["detail"]) <= 100 and len(f["key"]) <= 80
        )


def test_two_runs_are_identical_and_nothing_is_written(tmp_path: Path) -> None:
    repo = _shop(tmp_path / "repo")
    before = _snapshot(repo)
    first = _run(repo, "--source-language", "en")[2]
    second = _run(repo, "--source-language", "en")[2]
    assert first == second
    assert _snapshot(repo) == before


def test_a_run_starts_no_process_and_loads_no_network_module(tmp_path: Path) -> None:
    repo = _shop(tmp_path)
    probe = (
        "import runpy, subprocess, sys\n"
        "def refuse(*a, **k):\n"
        "    raise AssertionError('process started')\n"
        "subprocess.Popen = refuse\n"
        "sys.argv = [sys.argv[1], 'check', '--repo', sys.argv[2], '--source-language', 'en']\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "finally:\n"
        "    bad = {'socket', 'ssl', 'http.client', 'urllib.request'} & set(sys.modules)\n"
        "    sys.stderr.write('MODULES ' + ','.join(sorted(bad)))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(SCRIPT), str(repo)],
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["findings"]
    assert done.stderr.decode().endswith("MODULES ")


@pytest.mark.parametrize("args", [["--bogus"], ["--files"]])
def test_bad_arguments_are_an_error(tmp_path: Path, args: List[str]) -> None:
    code, result, _ = _run(_shop(tmp_path), *args)
    assert code != 0
    assert isinstance(result["error"], str)


def test_the_configs_the_inventory_read_name_the_setup_type(tmp_path: Path) -> None:
    assert _check(_shop(tmp_path / "a"), "--source-language", "en")["configs"] == []
    tx = "[main]\nhost = https://www.transifex.com\n\n[o:o:p:p:r:r]\nfile_filter = src/locales/<lang>.json\nsource_file = src/locales/en.json\nsource_lang = en\ntype = KEYVALUEJSON\n"
    repo = _shop(tmp_path / "b", **{".tx/config": tx})
    assert _check(repo)["configs"] == [{"path": ".tx/config", "type": "file-based"}]


# --- the inventory's configs, errors and skips ------------------------------------

TX_JSON = (
    "[main]\nhost = https://www.transifex.com\n\n[o:o:p:p:r:{name}]\n"
    "file_filter = src/locales/<lang>.json\nsource_file = src/locales/en.json\n"
    "source_lang = en\ntype = {fmt}\n"
)
GITAPP_JSON = (
    "git:\n  filters:\n    - filter_type: file\n      file_format: KEYVALUEJSON\n"
    "      source_language: en\n      source_file: src/locales/en.json\n"
    "      translation_files_expression: 'src/locales/<lang>.json'\n"
)


def test_a_file_two_configs_declare_is_checked_once(tmp_path: Path) -> None:
    tx = TX_JSON.format(name="a", fmt="KEYVALUEJSON")
    repo = _shop(tmp_path, **{".tx/config": tx, "transifex.yml": GITAPP_JSON})
    result = _check(repo)
    assert result["files"]["listed"] == 3
    assert [f["file"] for f in result["per_file"]] == [
        "src/locales/de.json",
        "src/locales/en.json",
        "src/locales/fr.json",
    ]
    assert [(f["id"], f["file"]) for f in result["findings"]] == [
        ("F1", "src/locales/de.json"),
        ("F2", "src/locales/en.json"),
    ]
    assert result["configs"] == [
        {"path": ".tx/config", "type": "file-based"},
        {"path": "transifex.yml", "type": "gitapp"},
    ]


def test_a_file_two_groups_read_in_two_formats_takes_the_first(tmp_path: Path) -> None:
    tx = (
        TX_JSON.format(name="a", fmt="KEYVALUEJSON")
        + "\n"
        + TX_JSON.format(name="b", fmt="STRUCTURED_JSON").replace(
            "[main]\nhost = https://www.transifex.com\n\n", ""
        )
    )
    repo = _shop(tmp_path, **{".tx/config": tx})
    result = _check(repo)
    assert {f["format"] for f in result["per_file"]} == {"KEYVALUEJSON"}
    # the translation is compared with its source read in the same format
    assert [f["rule"] for f in result["findings"] if f["type"] == "variable"] == [
        "variable-not-in-source"
    ]


def test_a_config_that_does_not_parse_is_an_error_in_the_result(
    tmp_path: Path,
) -> None:
    broken = TX_JSON.format(name="a", fmt="KEYVALUEJSON").replace(":a]", ":a")
    repo = _shop(tmp_path, **{".tx/config": broken})
    errors = [{"file": ".tx/config", "error": "parse-error"}]
    result = _check(repo, "--source-language", "en")
    assert result["errors"] == errors
    assert result["configs"] == [{"path": ".tx/config", "type": "file-based"}]
    parse_only = _check(repo, "--source-language", "en", "--parse-only")
    assert parse_only["errors"] == errors


def test_a_config_with_no_group_is_still_named(tmp_path: Path) -> None:
    gitapp = GITAPP_JSON.replace("src/locales/en.json", "locale/src/en.json")
    repo = _shop(tmp_path, **{"transifex.yml": gitapp})
    result = _check(repo, "--source-language", "en")
    assert result["configs"] == [{"path": "transifex.yml", "type": "gitapp"}]


def test_files_the_inventory_refuses_are_not_checked(tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text('{"greeting": "Ciao"}\n', encoding="utf-8")
    repo = _shop(tmp_path / "repo", **{".env": "A=1\n"})
    _symlink(repo / "src/locales/it.json", outside)
    _symlink(repo / "src/locales/es.json", Path("../../.env"))
    result = _check(repo, "--source-language", "en")
    assert result["not_checked"] == {
        "count": 2,
        "too_large": 0,
        "sample": [
            {"file": "src/locales/es.json", "reason": "secret", "format": None},
            {"file": "src/locales/it.json", "reason": "unsafe-path", "format": None},
        ],
    }
    assert result["files"]["listed"] == 5


def test_refused_files_past_the_inventory_sample_are_counted(tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text('{"greeting": "Ciao"}\n', encoding="utf-8")
    repo = _shop(tmp_path / "repo")
    names = ("es", "it", "ja", "ko", "nl", "pl", "pt")
    for name in names:
        _symlink(repo / f"src/locales/{name}.json", outside)
    result = _check(repo, "--source-language", "en")
    # the inventory names five of them; the other two are only counted
    assert result["not_checked"]["count"] == 7
    assert [n["file"] for n in result["not_checked"]["sample"]] == [
        f"src/locales/{name}.json" for name in names[:5]
    ]
    assert result["files"]["listed"] == 10
    listed = _check(repo, "--source-language", "en", "--files", "src/locales/de.json")
    assert listed["not_checked"]["count"] == 0
    assert listed["files"]["listed"] == 1


def test_an_unknown_source_language_is_an_error(tmp_path: Path) -> None:
    code, result, _ = _run(_shop(tmp_path), "--source-language", "xx-nope")
    assert code == 1
    assert result["error"] == "unknown source language"
    assert result["code"] == "unknown-language"


def test_long_paths_are_never_cut(tmp_path: Path) -> None:
    base = (
        "packages/web-dashboard/src/features/billing-and-invoices/components/"
        "invoice-list-table/i18n/translations/locales/app"
    )
    repo = _tree(
        tmp_path,
        {
            f"{base}/en.json": EN,
            f"{base}/de.json": DE,
            f"{base}/de-AT.json": DE,
            f"{base}/it.json": '{"greeting": ,}\n',
        },
    )
    glob = f"{base}/<lang>.json"
    result = _check(repo, "--glob", glob, "--source-language", "en")
    files = [p["file"] for p in result["per_file"]]
    assert files == [f"{base}/{n}.json" for n in ("de-AT", "de", "en", "it")]
    assert {p["source_file"] for p in result["per_file"]} - {None} == {
        f"{base}/en.json"
    }
    assert {f["file"] for f in result["findings"]} == {
        f"{base}/{n}.json" for n in ("de-AT", "de", "en", "it")
    }
    assert result["unparseable"][0]["file"] == f"{base}/it.json"
    listed = _check(
        repo, "--glob", glob, "--source-language", "en", "--files", f"{base}/xx.json"
    )
    assert listed["not_listed"] == [f"{base}/xx.json"]


# --- --files ----------------------------------------------------------------------


def test_files_takes_each_path_as_its_own_argument(tmp_path: Path) -> None:
    repo = _tree(
        tmp_path, {"src/locales/a,b/en.json": EN, "src/locales/a,b/de.json": DE}
    )
    args = ("--glob", "src/locales/a,b/<lang>.json", "--source-language", "en")
    result = _check(repo, *args, "--files", "src/locales/a,b/de.json")
    assert result["not_listed"] == []
    assert result["counts"]["variable"] == 1
    two = _check(
        repo, *args, "--files", "src/locales/a,b/de.json", "src/locales/a,b/en.json"
    )
    assert two["files"]["checked"] == 2


def test_files_are_matched_in_their_repo_form(tmp_path: Path) -> None:
    repo = _shop(tmp_path)
    given = [
        "./src/locales/de.json",
        "src\\locales\\fr.json",
        str(repo / "src" / "locales" / "en.json"),
        "./src/locales/xx.json",
    ]
    result = _check(repo, "--source-language", "en", "--files", *given)
    assert [f["file"] for f in result["per_file"]] == [
        "src/locales/de.json",
        "src/locales/en.json",
        "src/locales/fr.json",
    ]
    # an unlisted path keeps the spelling it was given
    assert result["not_listed"] == ["./src/locales/xx.json"]


def test_files_leave_out_what_they_do_not_name(tmp_path: Path) -> None:
    import inventory

    repo = _shop(
        tmp_path,
        **{
            "_locales/en/messages.json": '{"a": {"message": "A"}}\n',
            "src/locales/it.json": '{"a": "'
            + "a" * (inventory.MAX_FILE_BYTES + 1)
            + '"}\n',
        },
    )
    result = _check(repo, "--source-language", "en", "--files", "src/locales/de.json")
    assert result["not_checked"] == {"count": 0, "too_large": 0, "sample": []}
    assert result["files"]["listed"] == 1
    chrome = _check(
        repo, "--source-language", "en", "--files", "_locales/en/messages.json"
    )
    assert chrome["not_checked"]["count"] == 1
    assert chrome["files"]["checked"] == 0


def test_parse_only_names_the_paths_it_did_not_list(tmp_path: Path) -> None:
    repo = _shop(tmp_path)
    result = _check(
        repo,
        "--source-language",
        "en",
        "--parse-only",
        "--files",
        "src/locales/de.json",
        "src/locales/xx.json",
    )
    assert result["not_listed"] == ["src/locales/xx.json"]
    assert result["files"]["not_listed"] == 1
    assert "not_listed" not in _check(repo, "--source-language", "en", "--parse-only")


def test_parse_only_samples_at_most_five_files_and_keys(tmp_path: Path) -> None:
    files: Dict[str, Any] = {
        "src/locales/en.json": json.dumps(
            {f"n{i}": "{c, plural, one {# x} other {# y}}" for i in range(7)}
        ),
        "src/locales/ru.json": json.dumps(
            {f"n{i}": "{c, plural, one {# x} other {# y}}" for i in range(7)}
        ),
    }
    for i in range(7):
        files[f"_locales/l{i}/messages.json"] = '{"a": {"message": "A"}}\n'
    repo = _tree(tmp_path, files)
    result = _check(repo, "--source-language", "en", "--parse-only")
    assert result["not_checked"]["count"] == 7
    assert len(result["not_checked"]["sample"]) == 5
    assert result["plural_missing"] == [
        {
            "file": "src/locales/ru.json",
            "keys": 7,
            "sample": [f"n{i}" for i in range(5)],
        }
    ]


# --- fixable and the parse ----------------------------------------------------------


PO_HEADER = (
    'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset={charset}\\n"\n'
    '"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
)


def test_an_ascii_po_file_is_fixable(tmp_path: Path) -> None:
    hdr = PO_HEADER.format(charset="ASCII")
    repo = _tree(
        tmp_path,
        {
            "locale/en/LC_MESSAGES/django.po": hdr + 'msgid "Hi %(name)s"\nmsgstr ""\n',
            "locale/de/LC_MESSAGES/django.po": hdr
            + '#, python-format\nmsgid "Hi %(name)s"\nmsgstr "Hallo %(nmae)s"\n',
        },
    )
    result = _check(repo, "--source-language", "en")
    assert [p["fixable"] for p in result["per_file"]] == [True, True]


@pytest.mark.parametrize(
    "data",
    [
        b'{\r\n  "greeting": "Hallo {nmae}",\n  "bye": "B"\r\n}\r\n',
        '{"greeting": "Hallo {nmae}"}\n'.encode("utf-16-le"),
        '{"greeting": "Hallo {nmae}", "bye": "Tschüss"}\n'.encode("latin-1"),
    ],
    ids=["mixed-line-endings", "utf16-no-bom", "latin1"],
)
def test_a_file_an_edit_cannot_verify_is_not_fixable(
    tmp_path: Path, data: bytes
) -> None:
    repo = _shop(tmp_path, **{"src/locales/de.json": data})
    result = _check(repo, "--source-language", "en", "--files", "src/locales/de.json")
    assert [p["fixable"] for p in result["per_file"]] == [False]


def test_an_android_translation_skips_strings_that_are_not_translatable(
    tmp_path: Path,
) -> None:
    res = "app/src/main/res"
    source = '<resources>\n  <string name="a">Hi</string>\n</resources>\n'
    de = (
        "<resources>\n"
        '  <string name="a">Hallo</string>\n'
        '  <string name="b" translatable="false">Don\'t {x}</string>\n'
        "</resources>\n"
    )
    repo = _tree(
        tmp_path,
        {f"{res}/values/strings.xml": source, f"{res}/values-de/strings.xml": de},
    )
    result = _check(repo, "--source-language", "en")
    assert result["findings"] == []
    assert result["not_compared"] == {"count": 0, "sample": []}
    # in the source file it is a string like any other
    marked = source.replace(
        "</resources>",
        '  <string name="b" translatable="false">Don\'t</string>\n</resources>',
    )
    _tree(tmp_path, {f"{res}/values/strings.xml": marked})
    in_source = _check(repo, "--source-language", "en")
    assert [f["file"] for f in in_source["findings"]] == [f"{res}/values/strings.xml"]


def test_a_source_form_with_no_language_is_unknown(tmp_path: Path) -> None:
    res = "app/src/main/res"
    text = '<resources>\n  <string name="a">Hi</string>\n</resources>\n'
    repo = _tree(
        tmp_path,
        {f"{res}/values/strings.xml": text, f"{res}/values-de/strings.xml": text},
    )
    result = _check(repo)
    assert result["flags"] == ["source-language-unclear"]
    assert {f["role"] for f in result["per_file"]} == {"unknown"}
