from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import inventory
import pytest

SCRIPT = Path(inventory.__file__)


def _tree(root: Path, files: Dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _files(group: Dict[str, Any]) -> Dict[str, Any]:
    """`{path: language}` of one group's source and translations."""
    found = {t["path"]: t["language"] for t in group["translations"]}
    if group["source"] is not None:
        found[group["source"]["path"]] = group["source"]["language"]
    return found


PO = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\nmsgid "Hi"\nmsgstr ""\n'
ANDROID = '<resources>\n  <string name="hi">Hi</string>\n</resources>\n'
XLIFF = (
    '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
    '  <file source-language="en"{target} datatype="plaintext" original="x">\n'
    '    <body><trans-unit id="hi"><source>Hi</source></trans-unit></body>\n'
    "  </file>\n</xliff>\n"
)


def _xliff(target: str = "") -> str:
    return XLIFF.replace("{target}", f' target-language="{target}"' if target else "")


def _patterns(result: Dict[str, Any]) -> List[str]:
    return [group["pattern"] for group in result["groups"]]


def _named(item: Dict[str, Any]) -> Dict[str, Any]:
    """A translation without its counts."""
    return {k: v for k, v in item.items() if k not in ("strings", "words")}


# groups from declared configs

TX_CONFIG = """\
[main]
host = https://www.transifex.com

[o:eval-org:p:web-app:r:messages]
file_filter = src/lang/<lang>.json
source_file = src/lang/en.json
source_lang = en
type = KEYVALUEJSON
trans.de = src/lang/german.json

[o:eval-org:p:web-app:r:emails]
file_filter = emails/<lang>.json
source_file = emails/en.json
source_lang = en
"""


def test_a_tx_config_gives_one_group_per_section(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            ".tx/config": TX_CONFIG,
            "src/lang/en.json": "{}",
            "src/lang/fr.json": "{}",
            "src/lang/german.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    messages, emails = result["groups"]
    assert messages["declared_by"] == ".tx/config"
    assert messages["pattern"] == "src/lang/<lang>.json"
    assert messages["source"]["path"] == "src/lang/en.json"
    # german.json matches <lang> too, but its trans.de override names it
    assert _files(messages) == {
        "src/lang/en.json": "en",
        "src/lang/fr.json": "fr",
        "src/lang/german.json": "de",
    }
    assert emails["source"] is None and emails["translations"] == []
    assert emails["missing"] == ["emails/en.json"]
    assert result["errors"] == []


def test_a_tx_config_in_a_subfolder_maps_paths_from_that_folder(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "web/.tx/config": "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n",
            "web/l/en.json": "{}",
            "web/l/fr.json": "{}",
        },
    )
    (group,) = inventory.collect(tmp_path, tx_configs=["web/.tx/config"])["groups"]
    assert group["pattern"] == "web/l/<lang>.json"
    assert group["source"]["path"] == "web/l/en.json"
    assert _files(group) == {"web/l/en.json": "en", "web/l/fr.json": "fr"}


def test_an_absolute_config_path_is_read_relative_to_the_repo(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "web/.tx/config": "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n",
            "web/l/en.json": "{}",
            "web/l/fr.json": "{}",
        },
    )
    config = str(tmp_path / "web" / ".tx" / "config")
    result = inventory.collect(
        tmp_path, tx_configs=[config], globs=["web/l/<lang>.json"]
    )
    (group,) = result["groups"]
    assert group["declared_by"] == "web/.tx/config"
    assert group["pattern"] == "web/l/<lang>.json"
    assert _files(group) == {"web/l/en.json": "en", "web/l/fr.json": "fr"}


def test_an_unparsable_tx_config_gives_an_error_and_no_groups(tmp_path: Path) -> None:
    _tree(tmp_path, {".tx/config": "[o:eval-org:p:w:r:a\nfile_filter = x\n"})
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    assert result["groups"] == []
    assert result["errors"] == [{"file": ".tx/config", "error": "parse-error"}]


def test_a_bad_lang_map_is_an_error_for_its_section_only(tmp_path: Path) -> None:
    config = "[o:eval-org:p:w:r:a]\nfile_filter = a/<lang>.json\nsource_file = a/en.json\nlang_map = pt_BR pt-br\n"
    _tree(tmp_path, {".tx/config": config, "a/en.json": "{}"})
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    assert result["errors"] == [
        {"file": ".tx/config", "error": "lang-map", "section": "o:eval-org:p:w:r:a"}
    ]
    assert len(result["groups"]) == 1


def test_a_gitapp_config_gives_one_group_per_source_file(tmp_path: Path) -> None:
    config = (
        "git:\n  filters:\n"
        "    - filter_type: dir\n      file_format: KEYVALUEJSON\n"
        "      source_language: en\n      source_file_extension: json\n"
        "      source_file_dir: locale/src\n"
        "      translation_files_expression: 'locale/<lang>'\n"
    )
    _tree(
        tmp_path,
        {
            "transifex.yml": config,
            "locale/src/a.json": "{}",
            "locale/src/b.json": "{}",
            "locale/fr/a.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, gitapp_configs=["transifex.yml"])
    first, second = result["groups"]
    assert first["declared_by"] == "transifex.yml"
    assert first["source"]["path"] == "locale/src/a.json"
    assert first["pattern"] == "locale/<lang>/a.json"
    # a declared source language names the source file
    assert _files(first) == {"locale/src/a.json": "en", "locale/fr/a.json": "fr"}
    assert second["source"]["path"] == "locale/src/b.json"


def test_a_missing_tx_config_is_unreadable(tmp_path: Path) -> None:
    result = inventory.collect(tmp_path, tx_configs=[".tx/config"])
    assert result["groups"] == []
    assert result["errors"] == [{"file": ".tx/config", "error": "unreadable"}]


def test_a_yaml_file_that_is_no_gitapp_config_is_an_error(tmp_path: Path) -> None:
    _tree(tmp_path, {"transifex.yml": "name: other\n"})
    result = inventory.collect(tmp_path, gitapp_configs=["transifex.yml"])
    assert result["errors"] == [{"file": "transifex.yml", "error": "not-gitapp"}]


# groups from globs


def test_a_glob_with_a_wildcard_gives_one_group_per_namespace(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "public/locales/en/common.json": "{}",
            "public/locales/en/home.json": "{}",
            "public/locales/fr/common.json": "{}",
            "public/locales/fr/home.json": "{}",
        },
    )
    result = inventory.collect(tmp_path, globs=["public/locales/<lang>/*.json"])
    assert _patterns(result) == [
        "public/locales/<lang>/common.json",
        "public/locales/<lang>/home.json",
    ]
    assert result["groups"][0]["declared_by"] == "glob"
    assert _files(result["groups"][0]) == {
        "public/locales/en/common.json": "en",
        "public/locales/fr/common.json": "fr",
    }


def _content(path: str, target: str = "") -> str:
    """A small valid file for the format `path`'s extension names."""
    if path.endswith(".xlf"):
        return _xliff(target)
    if path.endswith(".xml"):
        return ANDROID
    if path.endswith(".strings"):
        return '"a" = "A";\n'
    return PO


@pytest.mark.parametrize(
    ("glob", "source", "translation"),
    [
        (
            "src/locale/messages.<lang>.xlf",
            "src/locale/messages.xlf",
            "src/locale/messages.fr.xlf",
        ),
        (
            "res/values-<lang>/strings.xml",
            "res/values/strings.xml",
            "res/values-fr/strings.xml",
        ),
        (
            "App/<lang>.lproj/Localizable.strings",
            "App/Base.lproj/Localizable.strings",
            "App/fr.lproj/Localizable.strings",
        ),
        ("languages/*-<lang>.po", "languages/alpha.pot", "languages/alpha-fr_FR.po"),
    ],
    ids=["xliff", "android", "apple", "pot"],
)
def test_a_source_written_with_no_language_joins_its_group(
    tmp_path: Path, glob: str, source: str, translation: str
) -> None:
    _tree(
        tmp_path, {source: _content(source), translation: _content(translation, "fr")}
    )
    (group,) = inventory.collect(tmp_path, globs=[glob])["groups"]
    files = _files(group)
    assert files[source] is None
    assert files[translation] not in (None, "")


def test_a_whole_folder_lang_has_no_source_form(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en/a.json": "{}", "locales/a.json": "{}"})
    result = inventory.collect(tmp_path, globs=["locales/<lang>/a.json"])
    (group,) = [g for g in result["groups"] if g["pattern"] == "locales/<lang>/a.json"]
    assert _files(group) == {"locales/en/a.json": "en"}


def test_a_lang_repeated_in_a_glob_takes_one_value(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en/en.json": "{}", "l/fr/fr.json": "{}", "l/fr/de.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>/<lang>.json"])["groups"]
    assert sorted(_files(group)) == ["l/en/en.json", "l/fr/fr.json"]


def test_a_star_before_lang_leaves_a_regional_code_whole(tmp_path: Path) -> None:
    names = ["app_en.arb", "app_pt_BR.arb", "app_zh_Hant.arb"]
    _tree(tmp_path, {f"lib/l10n/{name}": "{}" for name in names})
    (group,) = inventory.collect(tmp_path, globs=["lib/l10n/*_<lang>.arb"])["groups"]
    assert group["pattern"] == "lib/l10n/app_<lang>.arb"
    assert _files(group) == {
        "lib/l10n/app_en.arb": "en",
        "lib/l10n/app_pt_BR.arb": "pt_BR",
        "lib/l10n/app_zh_Hant.arb": "zh_Hant",
    }


def test_a_star_before_lang_keeps_a_name_with_dashes(tmp_path: Path) -> None:
    _tree(tmp_path, {"languages/my-theme-fr_FR.po": PO})
    (group,) = inventory.collect(tmp_path, globs=["languages/*-<lang>.po"])["groups"]
    assert _files(group) == {"languages/my-theme-fr_FR.po": "fr_FR"}


@pytest.mark.parametrize(
    "glob", ["./l/<lang>.json", "/l/<lang>.json", "l\\<lang>.json", "l/<lang>.json "]
)
def test_a_glob_is_read_as_a_file_filter_is(tmp_path: Path, glob: str) -> None:
    _tree(tmp_path, {"l/en.json": "{}"})
    assert _patterns(inventory.collect(tmp_path, globs=[glob])) == ["l/<lang>.json"]


def test_double_star_groups_each_folder_apart(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "themes/alpha/languages/alpha.pot": PO,
            "themes/alpha/languages/alpha-fr_FR.po": PO,
            "themes/beta/languages/beta.pot": PO,
        },
    )
    result = inventory.collect(tmp_path, globs=["**/languages/*-<lang>.po"])
    assert _patterns(result) == [
        "themes/alpha/languages/alpha-<lang>.po",
        "themes/beta/languages/beta-<lang>.po",
    ]


def test_files_a_config_declares_never_join_a_glob_group(tmp_path: Path) -> None:
    config = "[o:eval-org:p:w:r:a]\nfile_filter = src/lang/<lang>.json\nsource_file = src/lang/en.json\n"
    _tree(
        tmp_path,
        {".tx/config": config, "src/lang/en.json": "{}", "src/lang/fr.json": "{}"},
    )
    result = inventory.collect(
        tmp_path, tx_configs=[".tx/config"], globs=["src/lang/<lang>.json"]
    )
    assert [g["declared_by"] for g in result["groups"]] == [".tx/config"]


# scope and safety


def test_double_star_never_enters_a_skip_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(
        tmp_path, {"app/locales/en.json": "{}", "node_modules/x/locales/en.json": "{}"}
    )
    entered: List[str] = []
    real = os.scandir

    def spy(path: Any = ".") -> Any:
        entered.append(os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", spy)
    result = inventory.collect(tmp_path, globs=["**/locales/<lang>.json"])
    assert _patterns(result) == ["app/locales/<lang>.json"]
    assert not [p for p in entered if "node_modules" in p]


def test_gitattributes_vendored_and_generated_paths_are_never_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered: List[str] = []
    real = os.scandir

    def spy(path: Any = ".") -> Any:
        entered.append(os.fspath(path))
        return real(path)

    _tree(
        tmp_path,
        {
            ".gitattributes": "third_party/** linguist-vendored\n/gen/*.json linguist-generated=true\n*.md -text\n",
            "app/locales/en.json": "{}",
            "third_party/lib/locales/en.json": "{}",
            "gen/en.json": "{}",
        },
    )
    monkeypatch.setattr(os, "scandir", spy)
    result = inventory.collect(
        tmp_path, globs=["**/locales/<lang>.json", "gen/<lang>.json"]
    )
    assert _patterns(result) == ["app/locales/<lang>.json"]
    assert result["skipped"]["count"] == 0
    assert not [p for p in entered if "third_party" in p]


def test_secret_symlinked_and_large_files_are_skipped_never_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, {"locales/en.json": "{}", ".env": "TOKEN=x\n"})
    (tmp_path / "locales" / ".env.json").write_text("{}")
    (tmp_path / "locales" / "de.json").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    try:
        os.symlink(tmp_path / ".env", tmp_path / "locales" / "fr.json")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    opened: List[str] = []
    real_open = open

    def spy(file: Any, *args: Any, **kwargs: Any) -> Any:
        opened.append(os.fspath(file))
        return real_open(file, *args, **kwargs)

    real_read = Path.read_bytes

    def read_spy(self: Path) -> bytes:
        opened.append(str(self))
        return real_read(self)

    monkeypatch.setattr("builtins.open", spy)
    monkeypatch.setattr(Path, "read_bytes", read_spy)
    result = inventory.collect(tmp_path, globs=["locales/<lang>.json"])
    assert _files(result["groups"][0]) == {"locales/en.json": "en"}
    assert result["skipped"]["reasons"] == {"secret": 2, "too-large": 1}
    assert not [p for p in opened if p.endswith((".env.json", "fr.json", "de.json"))]


@pytest.mark.parametrize(
    "name",
    [
        ".eslintrc.json",
        "manifest.json",
        "tsconfig.json",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "composer.lock",
    ],
)
def test_tooling_files_are_never_locale_files(tmp_path: Path, name: str) -> None:
    _tree(tmp_path, {"en.json": "{}", name: "{}"})
    result = inventory.collect(tmp_path, globs=["<lang>.*"])
    assert _files(result["groups"][0]) == {"en.json": "en"}
    assert result["skipped"]["reasons"] == {"tooling": 1}


def test_a_file_in_no_locale_format_is_skipped(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en/a.json": "{}", "locales/en/flag.png": "x"})
    result = inventory.collect(tmp_path, globs=["locales/<lang>/*"])
    assert _patterns(result) == ["locales/<lang>/a.json"]
    assert result["skipped"]["reasons"] == {"not-locale": 1}


def test_a_run_starts_no_process_and_loads_no_network_module(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en.json": "{}"})
    probe = (
        "import runpy, subprocess, sys\n"
        "def refuse(*a, **k):\n"
        "    raise AssertionError('process started')\n"
        "subprocess.Popen = refuse\n"
        "sys.argv = [sys.argv[1], '--repo', sys.argv[2], '--glob', 'locales/<lang>.json']\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "finally:\n"
        "    bad = {'socket', 'ssl', 'http.client', 'urllib.request'} & set(sys.modules)\n"
        "    sys.stderr.write('MODULES ' + ','.join(sorted(bad)))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(SCRIPT), str(tmp_path)],
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["groups"]
    assert done.stderr.decode().endswith("MODULES ")


# the command line


def _cli(cwd: Path, *args: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_command_prints_the_groups(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en.json": "{}", "locales/fr.json": "{}"})
    done = _cli(tmp_path, "--repo", ".", "--glob", "locales/<lang>.json")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["groups"][0]["pattern"] == "locales/<lang>.json"


@pytest.mark.parametrize(
    "args",
    [
        ["--repo", "missing"],
        ["--repo", ".", "--tx-config", "../outside/.tx/config"],
        ["--repo", ".", "--gitapp", "../outside/transifex.yml"],
        ["--bogus"],
    ],
)
def test_the_command_fails_on_bad_input(tmp_path: Path, args: List[str]) -> None:
    done = _cli(tmp_path, *args)
    assert done.returncode == 1
    assert "error" in json.loads(done.stdout)


def test_a_glob_without_double_star_lists_only_its_own_levels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, {"en.json": "{}", "deep/down/fr.json": "{}"})
    entered: List[str] = []
    real = os.scandir

    def spy(path: Any = ".") -> Any:
        entered.append(os.fspath(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", spy)
    # the glob alone: the default globs walk the repo on their own
    groups = inventory._glob_groups(tmp_path, "<lang>.json", {}, set(), lambda p: False)
    assert groups == [("<lang>.json", [("en.json", "en")])]
    assert not [p for p in entered if p.endswith(("deep", "down"))]


def test_a_locale_file_whose_name_holds_lock_is_kept(tmp_path: Path) -> None:
    _tree(tmp_path, {"locales/en/blocks.json": "{}", "locales/en/clock.json": "{}"})
    result = inventory.collect(tmp_path, globs=["locales/<lang>/*.json"])
    assert _patterns(result) == [
        "locales/<lang>/blocks.json",
        "locales/<lang>/clock.json",
    ]
    assert result["skipped"]["count"] == 0


# language, role and format


def test_the_language_is_read_as_written_and_flagged_when_spelled_otherwise(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, {"l/fr.json": "{}", "l/pt-br.json": "{}", "l/notes.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    by_path = {t["path"]: t for t in group["translations"]}
    assert _named(by_path["l/fr.json"]) == {
        "path": "l/fr.json",
        "language": "fr",
        "flags": [],
    }
    assert _named(by_path["l/pt-br.json"]) == {
        "path": "l/pt-br.json",
        "language": "pt-br",
        "flags": ["needs-lang-map"],
        "transifex_code": "pt_BR",
    }
    assert group["unmatched"] == [{"path": "l/notes.json", "reason": "no-language"}]


def test_a_lang_map_value_is_a_language_with_no_flag(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "lang_map = pt_BR: brazil\n"
    )
    _tree(tmp_path, {".tx/config": config, "l/en.json": "{}", "l/brazil.json": "{}"})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert [_named(t) for t in group["translations"]] == [
        {"path": "l/brazil.json", "language": "brazil", "flags": []}
    ]


def test_android_language_forms(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "res/values/strings.xml": ANDROID,
            "res/values-fr-rCA/strings.xml": ANDROID,
            "res/values-b+sr+Latn/strings.xml": ANDROID,
        },
    )
    (group,) = inventory.collect(tmp_path, globs=["res/values-<lang>/strings.xml"])[
        "groups"
    ]
    assert group["format"] == "ANDROID"
    assert group["source"]["path"] == "res/values/strings.xml"
    assert group["source"]["language"] is None
    by_path = {t["path"]: t for t in group["translations"]}
    assert by_path["res/values-fr-rCA/strings.xml"]["transifex_code"] == "fr_CA"
    serbian = by_path["res/values-b+sr+Latn/strings.xml"]
    assert serbian["language"] == "b+sr+Latn"
    assert serbian["flags"] == ["needs-lang-map"]
    assert "transifex_code" not in serbian


def test_apple_strings_are_named_and_not_parsed(tmp_path: Path) -> None:
    files = {
        "App/Base.lproj/L.strings": '"a" = "A";\n',
        "App/fr.lproj/L.strings": "not parsed",
    }
    _tree(tmp_path, files)
    (group,) = inventory.collect(tmp_path, globs=["App/<lang>.lproj/L.strings"])[
        "groups"
    ]
    assert group["format"] == "STRINGS"
    assert group["source"]["path"] == "App/Base.lproj/L.strings"
    assert group["translations"] == [
        {
            "path": "App/fr.lproj/L.strings",
            "language": "fr",
            "strings": None,
            "words": None,
            "flags": ["unparsed"],
        }
    ]


def test_a_po_header_or_an_xliff_target_names_the_language(tmp_path: Path) -> None:
    po = PO.replace('charset=UTF-8\\n"', 'charset=UTF-8\\n"\n"Language: de\\n"')
    _tree(tmp_path, {"po/main.po": po, "xliff/custom.xlf": _xliff("fr")})
    result = inventory.collect(tmp_path, globs=["po/<lang>.po", "xliff/<lang>.xlf"])
    po_group, xliff_group = result["groups"]
    assert _files(po_group) == {"po/main.po": "de"}
    assert _files(xliff_group) == {"xliff/custom.xlf": "fr"}


@pytest.mark.parametrize(
    ("glob", "source", "content"),
    [
        ("languages/a-<lang>.po", "languages/a.pot", PO),
        ("src/messages.<lang>.xlf", "src/messages.xlf", _xliff()),
    ],
    ids=["pot", "xliff"],
)
def test_a_pot_and_an_xliff_with_no_target_are_sources(
    tmp_path: Path, glob: str, source: str, content: str
) -> None:
    _tree(tmp_path, {source: content})
    (group,) = inventory.collect(tmp_path, globs=[glob])["groups"]
    assert group["source"]["path"] == source


@pytest.mark.parametrize(
    ("path", "content", "fmt"),
    [
        ("_locales/en/messages.json", '{"a": {"message": "A"}}', "CHROME"),
        (
            "l/en.json",
            '{"a": {"string": "A"}, "b": {"c": {"string": "C"}}}',
            "STRUCTURED_JSON",
        ),
        ("l/en.json", '{"a": "A", "b": {"c": "C"}}', "KEYVALUEJSON"),
        ("l/en.yml", "en:\n  a: A\n", "YML"),
        ("l/en.yml", "menu:\n  a: A\n", "YAML_GENERIC"),
    ],
    ids=["chrome", "structured", "keyvalue", "rails", "generic"],
)
def test_the_format_is_told_apart(
    tmp_path: Path, path: str, content: str, fmt: str
) -> None:
    _tree(tmp_path, {path: content})
    glob = path.replace("/en/", "/<lang>/").replace("/en.", "/<lang>.")
    (group,) = inventory.collect(tmp_path, globs=[glob])["groups"]
    assert group["format"] == fmt
    if fmt == "CHROME":
        assert group["translations"][0]["flags"] == ["unparsed"]


def test_a_declared_type_is_parsed_whatever_the_path(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = translations/<lang>.xml\n"
        "source_file = translations/en.xml\nsource_lang = en\ntype = ANDROID\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": config,
            "translations/en.xml": ANDROID,
            "translations/fr.xml": ANDROID,
        },
    )
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert group["format"] == "ANDROID"
    assert group["unmatched"] == []
    assert group["source"]["strings"] == 1
    assert [t["path"] for t in group["translations"]] == ["translations/fr.xml"]


def test_a_declared_type_no_parser_reads_is_named_not_parsed(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\n"
        "source_lang = en\ntype = HTML\n"
    )
    _tree(tmp_path, {".tx/config": config, "l/en.json": "{}", "l/fr.json": "{}"})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert group["format"] == "HTML"
    assert group["source"]["strings"] is None
    assert group["translations"][0]["flags"] == ["unparsed"]


def test_the_declared_type_wins(tmp_path: Path) -> None:
    config = "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/en.json\ntype = STRUCTURED_JSON\n"
    _tree(tmp_path, {".tx/config": config, "l/en.json": '{"a": {"string": "A"}}'})
    (group,) = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert group["format"] == "STRUCTURED_JSON"


@pytest.mark.parametrize("content", ["[1, 2]", '{"a": '], ids=["list", "broken"])
def test_a_file_no_parser_accepts_is_unmatched(tmp_path: Path, content: str) -> None:
    _tree(tmp_path, {"l/en.json": "{}", "l/fr.json": content})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["unmatched"] == [{"path": "l/fr.json", "reason": "not-locale"}]


def test_a_json_list_of_strings_is_key_value(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {"l/en.json": '{"a": "A", "steps": ["x", "y"]}', "l/fr.json": '{"a": "A"}'},
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["format"] == "KEYVALUEJSON"
    assert group["unmatched"] == []
    assert group["source"]["path"] == "l/en.json"


def test_a_po_or_xml_in_its_declared_encoding_is_read(tmp_path: Path) -> None:
    header = PO.replace("UTF-8", "ISO-8859-1")
    po = header[: header.rindex('msgstr ""')] + 'msgstr "Caf\u00e9"\n'
    xml = '<?xml version="1.0" encoding="ISO-8859-1"?>\n' + ANDROID.replace(
        "Hi<", "Caf\u00e9<"
    )
    files = {
        "languages/a.pot": PO,
        "languages/a-fr_FR.po": po,
        "res/values/strings.xml": ANDROID,
        "res/values-fr/strings.xml": xml,
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("latin-1"))
    globs = ["languages/a-<lang>.po", "res/values-<lang>/strings.xml"]
    groups = inventory.collect(tmp_path, globs=globs)["groups"]
    assert [g["unmatched"] for g in groups] == [[], []]
    assert [t["language"] for g in groups for t in g["translations"]] == ["fr_FR", "fr"]


def test_two_files_with_one_language_are_flagged(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/pt-br.json": "{}", "l/pt_BR.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert all("language-duplicate" in t["flags"] for t in group["translations"])


def test_an_xliff_2_trglang_names_the_language(tmp_path: Path) -> None:
    xliff2 = (
        '<xliff version="2.0" xmlns="urn:oasis:names:tc:xliff:document:2.0"'
        ' srcLang="en" trgLang="fr"><file id="f"><unit id="hi"><segment>'
        "<source>Hi</source><target>Salut</target></segment></unit></file></xliff>\n"
    )
    _tree(tmp_path, {"x/custom.xlf": xliff2})
    (group,) = inventory.collect(tmp_path, globs=["x/<lang>.xlf"])["groups"]
    assert group["translations"][0]["language"] == "fr"


def test_sr_latn_is_flagged_and_never_read_as_sr(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": '{"a": "A"}', "l/sr-Latn.json": "{}"})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert [_named(t) for t in group["translations"]] == [
        {"path": "l/sr-Latn.json", "language": "sr-Latn", "flags": ["needs-lang-map"]}
    ]


# source language


def _json(**values: str) -> str:
    return json.dumps(values)


def test_a_declared_source_language_wins(tmp_path: Path) -> None:
    config = (
        "[o:eval-org:p:w:r:a]\nfile_filter = l/<lang>.json\nsource_file = l/fr.json\n"
        "source_lang = fr\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": config,
            "l/en.json": _json(a="A", b="B"),
            "l/fr.json": _json(a="A"),
        },
    )
    (group,) = inventory.collect(
        tmp_path, tx_configs=[".tx/config"], source_language="en"
    )["groups"]
    assert group["source"]["path"] == "l/fr.json"
    assert group["source_language"] == {
        "code": "fr",
        "status": "declared",
        "candidates": ["fr"],
    }
    assert group["flags"] == []


def test_a_declared_source_file_that_is_missing_is_no_source(tmp_path: Path) -> None:
    _tree(tmp_path, {".tx/config": TX_CONFIG})
    _, emails = inventory.collect(tmp_path, tx_configs=[".tx/config"])["groups"]
    assert emails["source"] is None
    assert emails["source_language"]["status"] == "declared"
    assert emails["flags"] == ["no-source"]


def test_the_file_holding_every_key_is_the_source(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {"l/en.json": _json(a="A", b="B", c="C"), "l/fr.json": _json(a="A", b="B")},
    )
    # the evidence comes before a given language
    result = inventory.collect(tmp_path, globs=["l/<lang>.json"], source_language="fr")
    (group,) = result["groups"]
    assert group["source"]["path"] == "l/en.json"
    assert group["source_language"] == {
        "code": "en",
        "status": "detected",
        "candidates": ["en"],
    }
    assert [t["path"] for t in group["translations"]] == ["l/fr.json"]


def test_plural_suffixes_are_collapsed_for_the_every_key_rule(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "l/en.json": _json(
                title="T", item_one="1 item", item_other="{{count}} items"
            ),
            "l/ru.json": _json(
                item_one="1", item_few="2", item_many="5", item_other="x"
            ),
        },
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source_language"]["status"] == "detected"
    assert group["source"]["path"] == "l/en.json"


def test_a_given_source_language_picks_among_full_files(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="A"), "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="fr"
    )["groups"]
    assert group["source"]["path"] == "l/fr.json"
    assert group["source_language"] == {
        "code": "fr",
        "status": "given",
        "candidates": ["fr"],
    }


def test_two_english_files_holding_every_key_are_unclear(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "l/en.json": _json(a="One two", b="Three"),
            "l/en_GB.json": _json(a="One two", b="Three"),
            "l/fr.json": _json(a="Un deux"),
        },
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"] is None
    assert group["source_language"] == {
        "code": None,
        "status": "unclear",
        "candidates": ["en", "en_GB"],
    }
    assert group["flags"] == ["source-unclear"]
    words = {t["language"]: t["words"] for t in group["translations"]}
    # each candidate is counted as a source; `en` and `en_GB` are two codes
    assert words == {"en": 3, "en_GB": 3, "fr": None}


def test_a_given_code_no_file_has_is_no_source(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="A"), "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="de"
    )["groups"]
    assert group["source"] is None
    assert group["source_language"] == {
        "code": "de",
        "status": "given",
        "candidates": ["de"],
    }
    assert group["flags"] == ["no-source"]


def test_a_given_locale_form_finds_its_language_file(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="A"), "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="en-us"
    )["groups"]
    assert group["source"]["path"] == "l/en.json"
    assert group["source_language"] == {
        "code": "en",
        "status": "given",
        "candidates": ["en"],
    }


def test_a_given_locale_form_prefers_its_transifex_spelling(tmp_path: Path) -> None:
    files = {"l/en.json": _json(a="A"), "l/en_US.json": _json(a="A")}
    _tree(tmp_path, {**files, "l/fr.json": _json(a="A")})
    (group,) = inventory.collect(
        tmp_path, globs=["l/<lang>.json"], source_language="en-us"
    )["groups"]
    assert group["source"]["path"] == "l/en_US.json"
    assert group["source_language"] == {
        "code": "en_US",
        "status": "given",
        "candidates": ["en_US"],
    }


def test_a_source_with_no_language_takes_the_given_code(tmp_path: Path) -> None:
    _tree(tmp_path, {"languages/a.pot": PO, "languages/a-fr_FR.po": PO})
    glob = ["languages/a-<lang>.po"]
    (unclear,) = inventory.collect(tmp_path, globs=glob)["groups"]
    assert unclear["source"]["path"] == "languages/a.pot"
    assert unclear["source_language"]["status"] == "unclear"
    assert unclear["flags"] == ["source-unclear"]
    (given,) = inventory.collect(tmp_path, globs=glob, source_language="en")["groups"]
    assert given["source_language"] == {
        "code": "en",
        "status": "given",
        "candidates": ["en"],
    }
    assert given["flags"] == []
    assert given["source"]["language"] == "en"


# counts

FORMATS = Path(__file__).resolve().parents[1] / "fixtures" / "formats"
STORED = FORMATS.parent / "stored"
# fixture -> (where the test puts it, the glob that finds it)
COUNTED = {
    "android.xml": ("res/values/strings.xml", "res/values-<lang>/strings.xml"),
    "yaml.yaml": ("locales/en.yaml", "locales/<lang>.yaml"),
    "yml.yml": ("config/locales/en.yml", "config/locales/<lang>.yml"),
    "json.json": ("l/en.json", "l/<lang>.json"),
    "po.po": (
        "locale/en/LC_MESSAGES/django.po",
        "locale/<lang>/LC_MESSAGES/*.po",
    ),
}


def _copy(tmp_path: Path, fixture: str) -> Dict[str, Any]:
    target, glob = COUNTED[fixture]
    path = tmp_path / target
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((FORMATS / fixture).read_bytes())
    groups: List[Dict[str, Any]] = inventory.collect(tmp_path, globs=[glob])["groups"]
    (group,) = groups
    assert group["source"]["path"] == target
    return group


@pytest.mark.parametrize("fixture", sorted(COUNTED))
def test_string_counts_equal_what_transifex_stores(
    tmp_path: Path, fixture: str
) -> None:
    from test_stored_strings import KNOWN_DIFFERENCES

    fmt = fixture.split(".")[0]
    recording = STORED / f"{fmt}.json"
    if not recording.is_file():
        pytest.skip(f"no recording of {fixture} yet")
    rows = json.loads(recording.read_text(encoding="utf-8"))
    # a Rails mapping with a mistyped category is one plural here, several rows there
    differences = KNOWN_DIFFERENCES.get(fmt, {})
    expected = len(rows) - sum(len(keys) - 1 for _, keys in differences.values())
    assert _copy(tmp_path, fixture)["source"]["strings"] == expected


@pytest.mark.parametrize(
    ("fixture", "words"),
    # worked by hand: whitespace tokens holding a letter or digit, after the
    # placeholders and tags are cut; a plural's first form when it has no `other`
    [("json.json", 33), ("po.po", 20)],
)
def test_word_counts_follow_the_rule(tmp_path: Path, fixture: str, words: int) -> None:
    assert _copy(tmp_path, fixture)["source"]["words"] == words


def test_a_token_of_underscores_is_not_a_word(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="Signature: ________")})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["words"] == 1


def test_placeholders_and_tags_are_not_words(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a="<b>{name}</b> %s {{n}}", b="Hi <i>you</i>")})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["strings"] == 2
    assert group["source"]["words"] == 2


def test_a_placeholder_inside_a_tag_is_cut_once(tmp_path: Path) -> None:
    _tree(tmp_path, {"l/en.json": _json(a='<a href="{url}">Read more</a>')})
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["words"] == 2


def test_a_pot_counts_its_msgids_and_a_plural_once(tmp_path: Path) -> None:
    pot = (
        'msgid ""\nmsgstr ""\n\nmsgid "Sign in now"\nmsgstr ""\n\n'
        'msgid "%d file"\nmsgid_plural "%d files left"\nmsgstr[0] ""\nmsgstr[1] ""\n'
    )
    _tree(tmp_path, {"languages/a.pot": pot})
    (group,) = inventory.collect(tmp_path, globs=["languages/a-<lang>.po"])["groups"]
    assert group["source"]["strings"] == 2
    # the plural's `other` form: "files left"
    assert group["source"]["words"] == 5


def test_translations_count_strings_with_a_value_and_no_words(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {"l/en.json": _json(a="A", b="B", c="C"), "l/fr.json": _json(a="A", b="")},
    )
    (group,) = inventory.collect(tmp_path, globs=["l/<lang>.json"])["groups"]
    assert group["source"]["strings"] == 3
    (fr,) = group["translations"]
    assert (fr["strings"], fr["words"]) == (1, None)


def test_no_string_text_is_in_the_output(tmp_path: Path) -> None:
    group = _copy(tmp_path, "json.json")
    texts = json.loads((FORMATS / "json.json").read_text(encoding="utf-8"))
    stack: List[Any] = [texts]
    out = json.dumps(group, ensure_ascii=False)
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        else:
            assert node not in out


# no group argument


def test_with_no_group_argument_the_default_globs_find_the_usual_trees(
    tmp_path: Path,
) -> None:
    _tree(
        tmp_path,
        {
            "public/locales/en/common.json": _json(a="A"),
            "public/locales/fr/common.json": _json(a="A"),
            "src/lang/en.json": _json(a="A"),
            "src/lang/de.json": _json(a="A"),
            "src/locales/en.json": _json(a="A"),
            "shop/locale/fr/LC_MESSAGES/django.po": PO,
            "app/src/main/res/values/strings.xml": ANDROID,
            "app/src/main/res/values-fr/strings.xml": ANDROID,
            "lib/l10n/app_en.arb": "{}",
            "lib/l10n/app_fr.arb": "{}",
        },
    )
    assert sorted(_patterns(inventory.collect(tmp_path))) == [
        "app/src/main/res/values-<lang>/strings.xml",
        "lib/l10n/app_<lang>.arb",
        "public/locales/<lang>/common.json",
        "shop/locale/<lang>/LC_MESSAGES/django.po",
        "src/lang/<lang>.json",
        # matched by two default globs, listed once
        "src/locales/<lang>.json",
    ]


def test_a_glob_adds_to_the_default_globs(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "src/locales/en.json": _json(a="A"),
            "apps/web/strings/en.json": _json(a="A"),
            "apps/web/strings/fr.json": _json(a="A"),
        },
    )
    result = inventory.collect(tmp_path, globs=["apps/web/strings/<lang>.json"])
    assert sorted(_patterns(result)) == [
        "apps/web/strings/<lang>.json",
        "src/locales/<lang>.json",
    ]


def test_with_no_group_argument_root_configs_are_used(tmp_path: Path) -> None:
    gitapp = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: en\n    source_file: web/en.json\n"
        "    translation_files_expression: 'web/<lang>.json'\n"
    )
    _tree(
        tmp_path,
        {
            ".tx/config": TX_CONFIG,
            "src/lang/en.json": _json(a="A"),
            "src/lang/fr.json": _json(a="A"),
            "tx.yml": gitapp,
            "web/en.json": _json(a="A"),
            "docker-compose.yml": "services: {}\n",
        },
    )
    result = inventory.collect(tmp_path)
    assert [g["declared_by"] for g in result["groups"]] == [
        ".tx/config",
        ".tx/config",
        "tx.yml",
    ]
    assert result["errors"] == []


@pytest.mark.parametrize("name", ["pnpm-lock.yaml", "big.yml"])
def test_root_lock_and_large_yaml_files_are_never_read(
    tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    gitapp = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: en\n    source_file: web/en.json\n"
        "    translation_files_expression: 'web/<lang>.json'\n"
    )
    _tree(tmp_path, {name: gitapp, "web/en.json": _json(a="A")})
    if name == "big.yml":
        monkeypatch.setattr(inventory, "MAX_FILE_BYTES", len(gitapp) - 1)
    assert inventory.collect(tmp_path)["groups"] == []


# the output bound


def test_large_output_goes_to_a_file_with_its_counts(tmp_path: Path) -> None:
    import languages

    codes = sorted(c for c in languages.CODES if c.isalpha())[:80]
    repo = _tree(tmp_path / "repo", {f"l/{c}.json": _json(a="A") for c in codes})
    temp = tmp_path / "tmp"
    temp.mkdir()
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPT),
            "--repo",
            str(repo),
            "--glob",
            "l/<lang>.json",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "TMPDIR": str(temp), "TEMP": str(temp), "TMP": str(temp)},
    )
    assert done.returncode == 0, done.stderr
    line = json.loads(done.stdout)
    assert len(done.stdout.encode("utf-8")) <= 4096
    assert line["counts"] == {
        "groups": 1,
        "files": 80,
        "unmatched": 0,
        "missing": 0,
        "skipped": 0,
    }
    assert Path(line["file"]).parent == temp
    full = json.loads(Path(line["file"]).read_text(encoding="utf-8"))
    assert full["counts"] == line["counts"]
    assert line["bytes"] == len(Path(line["file"]).read_bytes())
