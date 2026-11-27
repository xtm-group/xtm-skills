from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import gitapp_config
import inventory
import pytest

SCRIPT = Path(gitapp_config.__file__)

FILTER = """\
  - filter_type: file
    file_format: KEYVALUEJSON
    source_language: en
    source_file: src/locales/en.json
    translation_files_expression: 'src/locales/<lang>.json'
"""
GOOD = "filters:\n" + FILTER


def _filter(**fields: Optional[str]) -> str:
    """A `file` filter with `fields` replacing or (None) removing its keys."""
    base: Dict[str, Optional[str]] = {
        "filter_type": "file",
        "file_format": "KEYVALUEJSON",
        "source_language": "en",
        "source_file": "src/locales/en.json",
        "translation_files_expression": "src/locales/<lang>.json",
    }
    base.update(fields)
    lines = [f"{k}: '{v}'" for k, v in base.items() if v is not None]
    return "  - " + "\n    ".join(lines) + "\n"


def _check(text: str) -> Dict[str, Any]:
    return gitapp_config.check(text)


def _rules(result: Dict[str, Any], key: str = "problems") -> List[str]:
    return [p["rule"] for p in result[key]]


def test_a_valid_config_has_no_problem_and_no_warning() -> None:
    result = _check(GOOD)
    assert result["ok"] is True
    assert result["problems"] == []
    assert result["problems_more"] == 0
    assert result["warnings"] == []
    assert result["warnings_more"] == 0
    assert result["link"] is None


def test_git_wrapper_and_no_wrapper_are_both_accepted() -> None:
    nested = "git:\n" + "".join("  " + line + "\n" for line in GOOD.splitlines())
    assert _check(nested)["ok"] is True
    assert _check(GOOD)["ok"] is True


# structure


def test_yaml_invalid_names_the_line_and_never_quotes_the_text() -> None:
    result = _check("filters:\n  a: SECRETVALUE\n  a: other\n")
    assert _rules(result) == ["yaml-invalid"]
    assert result["ok"] is False
    assert result["problems"][0]["line"] == 3
    assert "SECRETVALUE" not in json.dumps(result)


def test_not_gitapp_for_another_tools_file() -> None:
    other = "version: 2\nupdates:\n  - package-ecosystem: npm\n"
    result = _check(other)
    assert _rules(result) == ["not-gitapp"]
    assert result["ok"] is False
    assert _rules(_check("")) == ["not-gitapp"]
    assert _rules(_check("- a\n- b\n")) == ["not-gitapp"]


def test_not_gitapp_names_the_first_line_of_the_document() -> None:
    result = _check("# a\n# b\nversion: 2\n")
    assert [(p["rule"], p["line"]) for p in result["problems"]] == [("not-gitapp", 3)]


def test_not_gitapp_when_no_typed_filters_list_is_found() -> None:
    for text in (
        "filters:\n",
        "filters: []\n",
        "git:\n  settings:\n    pr_branch_name: x\n",
        "git:\n  filters:\n",
        "git:\n  filters:\n    - source_file: a\n",
        "filters:\n" + FILTER + "  - source_file: a\n",
    ):
        assert _rules(_check(text)) == ["not-gitapp"], text


def test_a_git_key_without_filters_replaces_a_root_list() -> None:
    for git in ("git:\n", "git: x\n", "git:\n  settings:\n    pr_branch_name: x\n"):
        assert _rules(_check(GOOD + git)) == ["not-gitapp"], git


def test_an_empty_filter_type_is_filter_type_invalid() -> None:
    result = _check("filters:\n" + _filter(filter_type=""))
    assert _rules(result) == ["filter-type-invalid"]


def test_a_filter_type_with_spaces_around_it_is_valid() -> None:
    assert _check("filters:\n" + _filter(filter_type="file "))["ok"] is True


def test_filter_type_missing_is_never_field_missing() -> None:
    result = _check("filters:\n" + FILTER + _filter(filter_type=None))
    assert _rules(result) == ["not-gitapp"]


def test_git_wrapped_config_checks_the_git_mapping() -> None:
    text = (
        "git:\n  filters:\n"
        + "".join("  " + line + "\n" for line in FILTER.splitlines())
        + "  other: 1\n  settings:\n    language_mapping: text\n    multi: 1\n"
    )
    result = _check(text)
    assert [(p["rule"], p["entry"]) for p in result["problems"]] == [
        ("language-mapping-invalid", "settings"),
    ]
    assert [(w["rule"], w["entry"]) for w in result["warnings"]] == [
        ("unknown-key", None),
        ("unknown-key", "settings"),
    ]
    assert "other" in result["warnings"][0]["message"]
    assert all("git" not in p["message"] for p in result["problems"])


def test_an_empty_source_file_dir_is_the_repo_root() -> None:
    directory = (
        "filters:\n  - filter_type: dir\n    file_format: PO\n    source_language: en\n"
        "    source_file_dir: ''\n    source_file_extension: po\n"
        "    translation_files_expression: '<lang>/a.po'\n"
    )
    assert _check(directory)["ok"] is True
    assert _check(directory.replace("    source_file_dir: ''\n", ""))["ok"] is False


# keys


def test_unknown_key_in_a_filter_names_entry_and_line() -> None:
    text = "filters:\n" + FILTER + _filter(extra="1")
    result = _check(text)
    problem = result["problems"][0]
    assert problem == {
        "rule": "unknown-key",
        "entry": 2,
        "line": 12,
        "message": problem["message"],
    }
    assert "extra" in problem["message"]


def test_unknown_top_level_key_is_a_warning_with_no_entry() -> None:
    result = _check(GOOD + "other: 1\n")
    assert result["ok"] is True
    assert result["problems"] == []
    assert [(w["rule"], w["entry"], w["line"]) for w in result["warnings"]] == [
        ("unknown-key", None, 7)
    ]


def test_filters_or_settings_next_to_git_is_a_warning() -> None:
    wrapped = "git:\n" + "".join("  " + line + "\n" for line in GOOD.splitlines())
    result = _check(GOOD + wrapped + "settings:\n  pr_branch_name: tx\n")
    assert result["ok"] is True
    assert [(w["rule"], w["entry"], w["line"]) for w in result["warnings"]] == [
        ("unknown-key", None, 1),
        ("unknown-key", None, 14),
    ]
    assert "move it under git" in result["warnings"][1]["message"]


def test_each_filter_type_has_its_own_key_list() -> None:
    dynamic = (
        "filters:\n  - filter_type: dynamic\n    file_format: PO\n"
        "    source_language: en\n    source_files_expression: 'a/<dir>/<file>.po'\n"
        "    translation_files_expression: 'a/<dir>/<lang>/<file>.po'\n"
        "    ignore_dirs:\n      - x\n    ignore_files:\n      - y.po\n    mode: all\n"
    )
    assert _check(dynamic)["ok"] is True
    swapped = _check(dynamic.replace("source_files_expression", "source_file"))
    assert sorted(_rules(swapped)) == ["field-missing", "unknown-key"]
    dynamic_dir = dynamic.replace("source_files_expression", "source_file_dir")
    assert "unknown-key" in _rules(_check(dynamic_dir))
    file_filter = _filter(ignore_dirs="x")
    assert _rules(_check("filters:\n" + file_filter)) == ["unknown-key"]
    directory = (
        "filters:\n  - filter_type: dir\n    file_format: PO\n    source_language: en\n"
        "    source_file_dir: a\n    source_file_extension: po\n"
        "    translation_files_expression: 'a/<lang>'\n"
        "    ignore_dirs:\n      - x\n    ignore_files:\n      - y.po\n"
    )
    assert _check(directory)["ok"] is True
    assert _rules(_check(directory + "    source_file: a.po\n")) == ["unknown-key"]


def test_settings_that_is_not_a_map_is_ignored() -> None:
    assert _check(GOOD + "settings: text\n")["ok"] is True


def test_an_empty_language_mapping_is_valid() -> None:
    assert _check(GOOD + "settings:\n  language_mapping:\n")["ok"] is True


def test_unknown_key_under_settings_is_a_warning_and_ok() -> None:
    text = GOOD + "settings:\n  pr_branch_name: tx\n  multi_branch: true\n"
    result = _check(text)
    assert result["ok"] is True
    assert result["problems"] == []
    assert [(w["rule"], w["entry"], w["line"]) for w in result["warnings"]] == [
        ("unknown-key", "settings", 9)
    ]


# fields


@pytest.mark.parametrize(
    "name",
    ["file_format", "source_language", "translation_files_expression"],
)
def test_a_required_common_field_missing_or_empty(name: str) -> None:
    for text in (_filter(**{name: None}), _filter(**{name: ""})):
        result = _check("filters:\n" + FILTER + text)
        assert _rules(result) == ["field-missing"]
        assert result["problems"][0]["entry"] == 2
        assert name in result["problems"][0]["message"]
        assert result["problems"][0]["line"] >= 7


def test_the_filter_type_decides_the_required_fields() -> None:
    assert _rules(_check("filters:\n" + _filter(source_file=None))) == ["field-missing"]
    directory = "filters:\n  - filter_type: dir\n    file_format: PO\n"
    directory += "    source_language: en\n    translation_files_expression: a/<lang>\n"
    result = _check(directory)
    assert _rules(result) == ["field-missing", "field-missing"]
    named = " ".join(p["message"] for p in result["problems"])
    assert "source_file_dir" in named and "source_file_extension" in named
    dynamic = directory.replace("dir", "dynamic")
    assert "source_files_expression" in _check(dynamic)["problems"][0]["message"]


def test_filter_type_invalid_names_the_value_and_accepts_dynamic() -> None:
    result = _check("filters:\n" + _filter(filter_type="glob"))
    assert _rules(result) == ["filter-type-invalid"]
    assert result["problems"][0]["entry"] == 1
    assert _rules(_check("filters:\n" + _filter(filter_type="dynamic"))) != [
        "filter-type-invalid"
    ]


def test_lang_placeholder_missing() -> None:
    result = _check("filters:\n" + _filter(translation_files_expression="a/fr.json"))
    assert _rules(result) == ["lang-placeholder-missing"]
    assert result["problems"][0]["line"] == 6


def test_dot_dot_is_refused_and_a_leading_slash_is_stripped() -> None:
    refused = _check("filters:\n" + _filter(source_file="../x/en.json"))
    assert _rules(refused) == ["path-invalid"]
    assert _check("filters:\n" + _filter(source_file="a/../en.json"))["ok"] is False
    for path in ("/src/locales/en.json", "./src/locales/en.json"):
        assert _check("filters:\n" + _filter(source_file=path))["ok"] is True
    expr = _check("filters:\n" + _filter(translation_files_expression="../<lang>.json"))
    assert _rules(expr) == ["path-invalid"]
    ignored = (
        "filters:\n  - filter_type: dynamic\n    file_format: PO\n"
        "    source_language: en\n    source_files_expression: a/<file>.po\n"
        "    translation_files_expression: a/<lang>/<file>.po\n"
        "    ignore_dirs:\n      - ../a\n"
    )
    assert _rules(_check(ignored)) == ["path-invalid"]


def test_path_invalid_is_given_once_per_field() -> None:
    text = "filters:\n" + _dir("a", "a/<lang>", ignore_dirs=["../x", "../y"])
    assert _rules(_check(text)) == ["path-invalid"]


def test_language_mapping_invalid() -> None:
    for bad in ("language_mapping: text\n", "language_mapping:\n    - a\n"):
        result = _check(GOOD + "settings:\n  " + bad)
        assert _rules(result) == ["language-mapping-invalid"]
        assert result["problems"][0]["entry"] == "settings"
    nested = GOOD + "settings:\n  language_mapping:\n    pt_BR:\n      - x\n"
    assert _rules(_check(nested)) == ["language-mapping-invalid"]
    fine = GOOD + "settings:\n  language_mapping:\n    pt_BR: pt-BR\n"
    assert _check(fine)["ok"] is True


# one document, every problem


def test_every_problem_of_one_document_is_reported_at_once() -> None:
    text = (
        "filters:\n"
        + _filter(file_format=None)
        + _filter(filter_type="glob")
        + _filter(translation_files_expression="a/fr.json")
        + _filter(source_file="../x")
        + _filter(extra="1")
        + "settings:\n  language_mapping: text\n  other: 1\n"
    )
    result = _check(text)
    assert sorted(_rules(result)) == sorted(
        [
            "field-missing",
            "filter-type-invalid",
            "lang-placeholder-missing",
            "path-invalid",
            "unknown-key",
            "language-mapping-invalid",
        ]
    )
    assert _rules(result, "warnings") == ["unknown-key"]
    assert result["ok"] is False
    assert [p["entry"] for p in result["problems"]] == [1, 2, 3, 4, 5, "settings"]


def test_problems_and_warnings_are_capped_at_twenty() -> None:
    text = "filters:\n" + "".join(_filter(extra="1") for _ in range(25))
    result = _check(text)
    assert len(result["problems"]) == 20
    assert result["problems_more"] == 5
    many = _check(GOOD + "settings:\n" + "".join(f"  k{i}: 1\n" for i in range(25)))
    assert len(many["warnings"]) == 20
    assert many["warnings_more"] == 5


def test_dropped_rules_do_not_exist() -> None:
    dropped = {
        "placeholder-not-allowed",
        "pr-branch-name-invalid",
        "format-unsupported",
        "mode-invalid",
    }
    assert not dropped & set(gitapp_config.CHECK_RULES)
    text = GOOD.replace("KEYVALUEJSON", "NOTAFORMAT") + (
        "settings:\n  pr_branch_name: " + "x" * 80 + "\n"
    )
    assert _check(text)["ok"] is True
    assert _check(GOOD.replace("en.json'", "<dir>.json'"))["ok"] is True
    assert _check(GOOD.replace("source_file:", "mode: bogus\n    source_file:"))["ok"]


# the command


def _run(
    repo: Path, stdin: Dict[str, Any], *args: str
) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), "check", "--repo", str(repo), *args],
        input=json.dumps(stdin),
        capture_output=True,
        text=True,
        check=False,
    )


def test_check_reads_stdin_config_and_writes_nothing(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    before = sorted(p.name for p in tmp_path.rglob("*"))
    done = _run(tmp_path, {"config": GOOD, "sources": [_src("src/locales/en.json")]})
    assert done.returncode == 0
    assert json.loads(done.stdout)["ok"] is True
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_check_file_reads_the_repo_file_and_writes_nothing(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    (tmp_path / "transifex.yml").write_text("filters:\n" + _filter(extra="1"))
    before = sorted(p.name for p in tmp_path.rglob("*"))
    stdin = {"config": None, "sources": [{"path": "src/locales/en.json"}]}
    done = _run(tmp_path, stdin, "--file", "transifex.yml")
    assert done.returncode == 0
    assert _rules(json.loads(done.stdout)) == ["unknown-key"]
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_check_output_never_holds_file_text(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    (tmp_path / "transifex.yml").write_text(
        "filters:\n  - filter_type: file\n    token: SECRETVALUE123\n"
    )
    stdin = {"config": None, "sources": [_src("src/locales/en.json")]}
    done = _run(tmp_path, stdin, "--file", "transifex.yml")
    assert done.returncode == 0
    assert "unknown-key" in done.stdout
    assert "SECRETVALUE123" not in done.stdout


def test_check_file_that_is_not_text_names_the_line(tmp_path: Path) -> None:
    (tmp_path / "transifex.yml").write_bytes(b"filters:\n\xff\n")
    done = _run(tmp_path, {"config": None}, "--file", "transifex.yml")
    assert done.returncode == 1
    assert json.loads(done.stdout) == {"error": "not valid text", "line": 2}


@pytest.mark.parametrize("name", ["folder", "missing.yml"])
def test_check_file_that_cannot_be_read_fails(tmp_path: Path, name: str) -> None:
    (tmp_path / "folder").mkdir()
    done = _run(tmp_path, {"config": None}, "--file", name)
    assert done.returncode == 1
    assert json.loads(done.stdout) == {"error": "cannot read the file"}


@pytest.mark.parametrize("name", ["../outside.yml", ".env", ".env.local"])
def test_check_refuses_a_path_outside_the_repo_or_an_env_file(
    tmp_path: Path, name: str
) -> None:
    (tmp_path / ".env").write_text("filters:\n")
    done = _run(tmp_path, {"config": None}, "--file", name)
    assert done.returncode == 1
    assert "error" in json.loads(done.stdout)


@pytest.mark.parametrize(
    ("stdin", "args"),
    [
        ({"config": None}, ()),
        ({"config": 3}, ()),
        ({"config": GOOD}, ("--file", "transifex.yml")),
        ({}, ()),
    ],
)
def test_check_bad_input_fails(
    tmp_path: Path, stdin: Dict[str, Any], args: Any
) -> None:
    done = _run(tmp_path, stdin, *args)
    assert done.returncode == 1
    assert json.loads(done.stdout)["error"] == "bad input"


def test_a_run_loads_no_network_module(tmp_path: Path) -> None:
    probe = (
        "import runpy, sys\n"
        "sys.argv = [sys.argv[1], 'check', '--repo', sys.argv[2]]\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "finally:\n"
        "    bad = {'socket', 'ssl', 'http.client', 'urllib.request'} & set(sys.modules)\n"
        "    sys.stderr.write('MODULES ' + ','.join(sorted(bad)))\n"
    )
    _tree(tmp_path, ["src/locales/en.json"])
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(SCRIPT), str(tmp_path)],
        input=json.dumps({"config": GOOD, "sources": [_src("src/locales/en.json")]}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["ok"] is True
    assert done.stderr.endswith("MODULES ")


# the repo, coverage and matching rules


def _tree(root: Path, names: List[str]) -> Path:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")
    return root


def _src(path: str, *translations: str) -> Dict[str, Any]:
    """A source file with its translations: `path:language`."""
    found = [
        {"path": t.split(":")[0], "language": t.split(":")[1]} for t in translations
    ]
    return {"path": path, "translations": found}


def _full(
    text: str,
    repo: Path,
    sources: List[Dict[str, Any]],
    left_out: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return gitapp_config.check(text, repo, sources, left_out or [])


def _entry(kind: str, **fields: Any) -> str:
    """A filter of `kind` with `fields`, as YAML; a list value is a YAML list."""
    base: Dict[str, Any] = {"filter_type": kind, "source_language": "en"}
    base.update(fields)
    lines = []
    for key, value in base.items():
        if isinstance(value, list):
            lines.append(key + ":")
            lines.extend(f"  - {v}" for v in value)
        else:
            lines.append(f"{key}: '{value}'")
    return "  - " + "\n    ".join(lines) + "\n"


def _file(source: str, expression: str, **fields: Any) -> str:
    return _entry(
        "file",
        file_format="KEYVALUEJSON",
        source_file=source,
        translation_files_expression=expression,
        **fields,
    )


def _dir(folder: str, expression: str, extension: str = "json", **fields: Any) -> str:
    return _entry(
        "dir",
        file_format="KEYVALUEJSON",
        source_file_dir=folder,
        source_file_extension=extension,
        translation_files_expression=expression,
        **fields,
    )


def _matches(result: Dict[str, Any]) -> List[List[str]]:
    return [e["sources"] for e in result["entries"]]


LAYOUTS = {
    "android": (
        [
            "app/src/main/res/values/strings.xml",
            "app/src/main/res/values-fr/strings.xml",
            "app/src/main/res/values-de/strings.xml",
        ],
        _entry(
            "file",
            file_format="ANDROID",
            source_file="app/src/main/res/values/strings.xml",
            translation_files_expression="app/src/main/res/values-<lang>/strings.xml",
        ),
        [[("app/src/main/res/values/strings.xml")]],
        [
            _src(
                "app/src/main/res/values/strings.xml",
                "app/src/main/res/values-fr/strings.xml:fr",
                "app/src/main/res/values-de/strings.xml:de",
            )
        ],
    ),
    "i18next": (
        [
            "public/locales/en/common.json",
            "public/locales/en/cart.json",
            "public/locales/fr/common.json",
            "public/locales/fr/cart.json",
        ],
        _dir("public/locales/en", "public/locales/<lang>"),
        [["public/locales/en/cart.json", "public/locales/en/common.json"]],
        [
            _src("public/locales/en/cart.json", "public/locales/fr/cart.json:fr"),
            _src("public/locales/en/common.json", "public/locales/fr/common.json:fr"),
        ],
    ),
    "monorepo": (
        [
            "apps/web/locales/en.json",
            "apps/web/locales/fr.json",
            "apps/admin/locales/en.json",
            "apps/admin/locales/fr.json",
        ],
        _entry(
            "dynamic",
            file_format="KEYVALUEJSON",
            source_files_expression="apps/<dir>/locales/en.json",
            translation_files_expression="apps/<dir>/locales/<lang>.json",
        ),
        [["apps/admin/locales/en.json", "apps/web/locales/en.json"]],
        [
            _src("apps/web/locales/en.json", "apps/web/locales/fr.json:fr"),
            _src("apps/admin/locales/en.json", "apps/admin/locales/fr.json:fr"),
        ],
    ),
    "django-po": (
        [
            "locale/en/LC_MESSAGES/django.po",
            "locale/fr/LC_MESSAGES/django.po",
            "locale/de/LC_MESSAGES/django.po",
        ],
        _entry(
            "file",
            file_format="PO",
            source_file="locale/en/LC_MESSAGES/django.po",
            translation_files_expression="locale/<lang>/LC_MESSAGES/django.po",
        ),
        [["locale/en/LC_MESSAGES/django.po"]],
        [
            _src(
                "locale/en/LC_MESSAGES/django.po",
                "locale/fr/LC_MESSAGES/django.po:fr",
                "locale/de/LC_MESSAGES/django.po:de",
            )
        ],
    ),
    "structured-json": (
        [
            "src/locales/en/cart/messages.json",
            "src/locales/en/checkout/messages.json",
            "src/locales/fr/cart/messages.json",
        ],
        _entry(
            "dir",
            file_format="STRUCTURED_JSON",
            source_file_dir="src/locales/en",
            source_file_extension="json",
            translation_files_expression="src/locales/<lang>",
        ),
        [
            [
                "src/locales/en/cart/messages.json",
                "src/locales/en/checkout/messages.json",
            ]
        ],
        [
            _src(
                "src/locales/en/cart/messages.json",
                "src/locales/fr/cart/messages.json:fr",
            ),
            _src("src/locales/en/checkout/messages.json"),
        ],
    ),
    "generic-yaml": (
        ["i18n/en.yaml", "i18n/fr.yaml"],
        _entry(
            "file",
            file_format="YML",
            source_file="i18n/en.yaml",
            translation_files_expression="i18n/<lang>.yaml",
        ),
        [["i18n/en.yaml"]],
        [_src("i18n/en.yaml", "i18n/fr.yaml:fr")],
    ),
    "rails-yaml": (
        [
            "config/locales/en.yml",
            "config/locales/fr.yml",
            "config/locales/devise.en.yml",
            "config/locales/devise.fr.yml",
        ],
        _entry(
            "file",
            file_format="YML",
            source_file="config/locales/en.yml",
            translation_files_expression="config/locales/<lang>.yml",
        )
        + _entry(
            "file",
            file_format="YML",
            source_file="config/locales/devise.en.yml",
            translation_files_expression="config/locales/devise.<lang>.yml",
        ),
        [["config/locales/en.yml"], ["config/locales/devise.en.yml"]],
        [
            _src("config/locales/en.yml", "config/locales/fr.yml:fr"),
            _src("config/locales/devise.en.yml", "config/locales/devise.fr.yml:fr"),
        ],
    ),
}


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
def test_the_seven_format_layouts_pass_with_their_source_files(
    tmp_path: Path, layout: str
) -> None:
    names, entries, expected, sources = LAYOUTS[layout]
    _tree(tmp_path, names)
    result = _full("filters:\n" + entries, tmp_path, sources)
    assert result["problems"] == [], layout
    assert result["warnings"] == [], layout
    assert result["ok"] is True
    assert _matches(result) == expected


def test_there_are_seven_layouts() -> None:
    assert len(LAYOUTS) == 7


def test_a_missing_source_file_is_a_warning_for_a_kept_entry(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json", "a/x.json"])
    sources = [_src("src/locales/en.json")]
    text = (
        "filters:\n"
        + _file("src/locales/en.json", "src/locales/<lang>.json")
        + _file("src/gone.json", "src/<lang>.json")
        + _dir("nowhere", "nowhere/<lang>")
        + _entry(
            "dynamic",
            file_format="KEYVALUEJSON",
            source_files_expression="none/<dir>/en.json",
            translation_files_expression="none/<dir>/<lang>.json",
        )
    )
    result = _full(text, tmp_path, sources)
    assert result["ok"] is True
    assert result["problems"] == []
    assert [(w["rule"], w["entry"]) for w in result["warnings"]] == [
        ("source-not-found", 2),
        ("source-not-found", 3),
        ("source-not-found", 4),
    ]
    assert "src/gone.json" in result["warnings"][0]["message"]
    assert [e["sources"] for e in result["entries"]] == [
        ["src/locales/en.json"],
        [],
        [],
        [],
    ]


def test_a_source_file_no_entry_matches_is_uncovered(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "b/en.json"])
    text = "filters:\n" + _file("a/en.json", "a/<lang>.json")
    result = _full(text, tmp_path, [_src("a/en.json"), _src("b/en.json")])
    assert result["ok"] is False
    assert [(p["rule"], p["entry"]) for p in result["problems"]] == [
        ("source-uncovered", None)
    ]
    assert "b/en.json" in result["problems"][0]["message"]
    assert result["problems"][0]["line"] == 2


def test_a_file_left_out_is_not_uncovered(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "b/en.json"])
    text = "filters:\n" + _file("a/en.json", "a/<lang>.json")
    sources = [_src("a/en.json"), _src("b/en.json")]
    result = _full(text, tmp_path, sources, ["b/en.json"])
    assert result["problems"] == []
    assert result["ok"] is True


def test_a_source_matched_by_two_entries_names_both(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "a/fr.json"])
    text = (
        "filters:\n" + _file("a/en.json", "a/<lang>.json") + _dir("a", "a/<lang>.json")
    )
    result = _full(text, tmp_path, [_src("a/en.json")])
    assert [(p["rule"], p["entry"]) for p in result["problems"]] == [
        ("source-matched-twice", 1)
    ]
    message = result["problems"][0]["message"]
    assert "a/en.json" in message
    assert "1" in message and "2" in message
    assert _matches(result) == [["a/en.json"], ["a/en.json"]]


def test_pattern_matches_extra_on_a_dir_entry_that_matches_a_source(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["loc/en/a.json", "loc/en/notes.json", "loc/fr/a.json"])
    text = "filters:\n" + _dir("loc/en", "loc/<lang>")
    result = _full(text, tmp_path, [_src("loc/en/a.json", "loc/fr/a.json:fr")])
    assert [(p["rule"], p["entry"]) for p in result["problems"]] == [
        ("pattern-matches-extra", 1)
    ]
    assert "loc/en/notes.json" in result["problems"][0]["message"]


def test_a_left_out_file_a_dir_entry_matches_is_extra(tmp_path: Path) -> None:
    _tree(tmp_path, ["loc/en/a.json", "loc/en/b.json"])
    text = "filters:\n" + _dir("loc/en", "loc/<lang>")
    sources = [_src("loc/en/a.json"), _src("loc/en/b.json")]
    result = _full(text, tmp_path, sources, ["loc/en/b.json"])
    assert _rules(result) == ["pattern-matches-extra"]
    fixed = text + "    ignore_files:\n      - loc/en/b.json\n"
    assert _full(fixed, tmp_path, sources, ["loc/en/b.json"])["problems"] == []


def test_pattern_matches_extra_not_on_a_dir_entry_that_matches_no_source(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["a/en.json", "other/x.json", "other/y.json"])
    text = (
        "filters:\n" + _file("a/en.json", "a/<lang>.json") + _dir("other", "o/<lang>")
    )
    result = _full(text, tmp_path, [_src("a/en.json")])
    assert result["problems"] == []
    assert result["warnings"] == []
    assert _matches(result) == [["a/en.json"], []]


def test_pattern_matches_extra_not_on_a_dynamic_entry(tmp_path: Path) -> None:
    _tree(tmp_path, ["apps/a/en.json", "apps/b/en.json"])
    text = "filters:\n" + _entry(
        "dynamic",
        file_format="KEYVALUEJSON",
        source_files_expression="apps/<dir>/en.json",
        translation_files_expression="apps/<dir>/<lang>.json",
    )
    result = _full(text, tmp_path, [_src("apps/a/en.json")])
    assert result["problems"] == []
    assert result["warnings"] == []


def test_ignore_dirs_and_ignore_files_are_honoured(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        ["loc/en/a.json", "loc/en/vendor/v.json", "loc/en/skip.json"],
    )
    text = "filters:\n" + _dir(
        "loc/en",
        "loc/<lang>",
        ignore_dirs=["loc/en/vendor"],
        ignore_files=["loc/en/skip.json"],
    )
    result = _full(text, tmp_path, [_src("loc/en/a.json")])
    assert result["problems"] == []
    assert _matches(result) == [["loc/en/a.json"]]


def test_translation_mismatch_names_the_entry_and_the_file(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "a/fr.json", "a/de/x.json"])
    text = "filters:\n" + _file("a/en.json", "a/translated/<lang>.json")
    sources = [_src("a/en.json", "a/fr.json:fr")]
    result = _full(text, tmp_path, sources)
    assert [(p["rule"], p["entry"]) for p in result["problems"]] == [
        ("translation-mismatch", 1)
    ]
    assert "a/fr.json" in result["problems"][0]["message"]
    ok = "filters:\n" + _file("a/en.json", "a/<lang>.json")
    assert _full(ok, tmp_path, sources)["problems"] == []


def test_translation_mismatch_is_given_once_per_entry(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "a/fr.json", "a/de.json"])
    text = "filters:\n" + _file("a/en.json", "a/translated/<lang>.json")
    sources = [_src("a/en.json", "a/fr.json:fr", "a/de.json:de")]
    assert _rules(_full(text, tmp_path, sources)) == ["translation-mismatch"]


def test_a_source_with_no_translation_never_mismatches(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json"])
    text = "filters:\n" + _file("a/en.json", "a/whatever/<lang>.json")
    assert _full(text, tmp_path, [_src("a/en.json")])["problems"] == []


def test_language_mapping_applies_to_translation_paths(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "a/pt-BR.json"])
    config = "filters:\n" + _file("a/en.json", "a/<lang>.json")
    sources = [
        {
            "path": "a/en.json",
            "format": "KEYVALUEJSON",
            "translations": [
                {"path": "a/pt-BR.json", "language": "pt-BR", "transifex_code": "pt_BR"}
            ],
        }
    ]
    assert _rules(_full(config, tmp_path, sources)) == ["translation-mismatch"]
    mapped = config + "settings:\n  language_mapping:\n    pt_BR: pt-BR\n"
    assert _full(mapped, tmp_path, sources)["problems"] == []


def test_the_no_language_code_is_not_a_boolean(tmp_path: Path) -> None:
    _tree(tmp_path, ["loc/en.json", "loc/no.json"])
    text = "filters:\n" + _file("loc/en.json", "loc/<lang>.json")
    result = _full(text, tmp_path, [_src("loc/en.json", "loc/no.json:no")])
    assert result["problems"] == []
    unquoted = (
        "filters:\n  - filter_type: file\n    file_format: KEYVALUEJSON\n"
        "    source_language: no\n    source_file: loc/no.json\n"
        "    translation_files_expression: loc/<lang>.json\n"
    )
    assert _full(unquoted, tmp_path, [_src("loc/no.json")])["problems"] == []


def test_a_pot_source_with_po_translations(tmp_path: Path) -> None:
    _tree(tmp_path, ["locale/django.pot", "locale/fr/LC_MESSAGES/django.po"])
    sources = [_src("locale/django.pot", "locale/fr/LC_MESSAGES/django.po:fr")]
    by_file = "filters:\n" + _entry(
        "file",
        file_format="PO",
        source_file="locale/django.pot",
        translation_files_expression="locale/<lang>/LC_MESSAGES/django.po",
    )
    assert _full(by_file, tmp_path, sources)["problems"] == []
    by_dir = "filters:\n" + _entry(
        "dir",
        file_format="PO",
        source_file_dir="locale",
        source_file_extension="po",
        translation_files_expression="locale/<lang>/LC_MESSAGES",
    )
    result = _full(by_dir, tmp_path, sources)
    assert result["problems"] == []
    assert _matches(result) == [["locale/django.pot"]]


def test_a_source_that_is_a_translation_path_is_dropped(tmp_path: Path) -> None:
    _tree(tmp_path, ["loc/en.json", "loc/fr.json"])
    text = (
        "filters:\n"
        + _file("loc/en.json", "loc/<lang>.json")
        + _dir("loc", "loc/<lang>")
    )
    result = _full(text, tmp_path, [_src("loc/en.json", "loc/fr.json:fr")])
    assert "pattern-matches-extra" not in _rules(result)
    assert _matches(result) == [["loc/en.json"], ["loc/en.json"]]


def test_leading_dot_and_slash_are_stripped(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json", "src/locales/fr.json"])
    text = "filters:\n" + _file("./src/locales/en.json", "/src/locales/<lang>.json")
    result = _full(
        text, tmp_path, [_src("src/locales/en.json", "src/locales/fr.json:fr")]
    )
    assert result["problems"] == []
    assert _matches(result) == [["src/locales/en.json"]]


def test_entries_list_at_most_five_sources_then_the_rest(tmp_path: Path) -> None:
    names = [f"loc/en/f{i}.json" for i in range(8)]
    _tree(tmp_path, names)
    text = "filters:\n" + _dir("loc/en", "loc/<lang>")
    result = _full(text, tmp_path, [_src(n) for n in names])
    entry = result["entries"][0]
    assert entry["sources"] == names[:5]
    assert entry["sources_more"] == 3
    assert (entry["n"], entry["line"], entry["filter_type"]) == (1, 2, "dir")


def test_a_field_error_in_a_kept_entry_is_a_warning_and_ok(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "old/en.json"])
    sources = [_src("a/en.json")]
    kept = _file("old/en.json", "old/x.json")  # no <lang>
    text = "filters:\n" + _file("a/en.json", "a/<lang>.json") + kept
    result = _full(text, tmp_path, sources)
    assert result["ok"] is True
    assert result["problems"] == []
    assert [(w["rule"], w["entry"]) for w in result["warnings"]] == [
        ("lang-placeholder-missing", 2)
    ]
    own = "filters:\n" + _file("a/en.json", "a/x.json")
    blocked = _full(own, tmp_path, sources)
    assert blocked["ok"] is False
    assert [p["rule"] for p in blocked["problems"]] == ["lang-placeholder-missing"]


def test_an_unknown_key_in_a_kept_entry_is_a_warning(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "old/en.json"])
    text = (
        "filters:\n"
        + _file("a/en.json", "a/<lang>.json")
        + _file("old/en.json", "old/<lang>.json", extra="1")
    )
    result = _full(text, tmp_path, [_src("a/en.json")])
    assert result["ok"] is True
    assert [(w["rule"], w["entry"]) for w in result["warnings"]] == [("unknown-key", 2)]


def test_a_missing_field_in_an_entry_for_a_source_blocks(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json"])
    text = "filters:\n" + _entry(
        "file", source_file="a/en.json", translation_files_expression="a/<lang>.json"
    )
    result = _full(text, tmp_path, [_src("a/en.json")])
    assert result["ok"] is False
    assert "field-missing" in _rules(result, "problems")
    assert "source-uncovered" not in _rules(result)


@pytest.mark.parametrize(
    ("entry", "rule"),
    [
        (
            _file("old/en.json", "old/<lang>.json").replace("source_file", "x_file"),
            "field-missing",
        ),
        (
            _file("old/en.json", "old/<lang>.json").replace(
                "translation_files_expression", "x_expr"
            ),
            "field-missing",
        ),
        (
            _dir("old", "old/<lang>").replace("source_file_dir", "x_dir"),
            "field-missing",
        ),
        (
            _dir("old", "old/<lang>").replace("source_file_extension", "x_ext"),
            "field-missing",
        ),
        (
            _file("old/en.json", "old/<lang>.json").replace(
                "file_format: 'KEYVALUEJSON'", "file_format: ' '"
            ),
            "field-missing",
        ),
        (
            _file("old/en.json", "old/<lang>.json").replace(
                "source_language: 'en'", "source_language: ' '"
            ),
            "field-missing",
        ),
        (
            _entry(
                "dynamic",
                file_format="KEYVALUEJSON",
                translation_files_expression="o/<lang>.json",
            ),
            "field-missing",
        ),
        (
            _file("old/en.json", "old/<lang>.json").replace(
                "    file_format: 'KEYVALUEJSON'\n", ""
            ),
            "field-missing",
        ),
        (
            _file("old/en.json", "old/<lang>.json").replace(
                "source_language: 'en'\n    ", ""
            ),
            "field-missing",
        ),
        (_file("old/en.json", "../old/<lang>.json"), "path-invalid"),
        (_file("../old/en.json", "old/<lang>.json"), "path-invalid"),
        (
            _file("old/en.json", "old/<lang>.json").replace("'file'", "'bogus'"),
            "filter-type-invalid",
        ),
        (
            _file("old/en.json", "old/<lang>.json").replace("'file'", "''"),
            "filter-type-invalid",
        ),
        (_dir("old", "old/<lang>", ignore_dirs=["../x"]), "path-invalid"),
        (
            _file("old/en.json", "old/<lang>.json").replace(
                "source_file: 'old/en.json'", "source_file:\n      - old/en.json"
            ),
            None,
        ),
    ],
    ids=[
        "no-source_file",
        "no-expression",
        "no-source_file_dir",
        "no-source_file_extension",
        "blank-file_format",
        "blank-source_language",
        "no-dynamic-expression",
        "no-file_format",
        "no-source_language",
        "dot-dot-expression",
        "dot-dot-source",
        "bad-type",
        "empty-type",
        "dot-dot-ignore",
        "list-for-text",
    ],
)
def test_an_entry_the_matcher_refuses_is_never_kept(
    tmp_path: Path, entry: str, rule: Optional[str]
) -> None:
    _tree(tmp_path, ["a/en.json"])
    text = "filters:\n" + _file("a/en.json", "a/<lang>.json") + entry
    result = _full(text, tmp_path, [_src("a/en.json")])
    assert result["ok"] is False
    assert [p for p in result["problems"] if p["entry"] == 2]
    if rule is not None:
        assert rule in [p["rule"] for p in result["problems"] if p["entry"] == 2]
    assert [w for w in result["warnings"] if w["entry"] == 2] == []


def test_without_a_repo_nothing_is_kept() -> None:
    result = gitapp_config.check(GOOD.replace("<lang>", "x"))
    assert result["ok"] is False
    assert _rules(result) == ["lang-placeholder-missing"]


def test_a_bad_path_expression_in_an_entry_for_a_source_blocks(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["a/en.json"])
    text = "filters:\n" + _file("a/en.json", "../a/<lang>.json")
    result = _full(text, tmp_path, [_src("a/en.json")])
    assert result["ok"] is False
    assert "source-uncovered" in _rules(result)


def test_problems_are_still_capped_with_repo_rules(tmp_path: Path) -> None:
    names = [f"a/f{i}.json" for i in range(25)]
    _tree(tmp_path, names)
    text = "filters:\n" + _file("a/f0.json", "a/<lang>.json")
    result = _full(text, tmp_path, [_src(n) for n in names])
    assert len(result["problems"]) == 20
    assert result["problems_more"] == 4


def test_without_a_repo_the_repo_rules_do_not_run() -> None:
    result = gitapp_config.check(GOOD)
    assert result["entries"] == []
    assert result["warnings"] == []


def test_check_matches_through_the_command(tmp_path: Path) -> None:
    _tree(tmp_path, ["src/locales/en.json", "src/locales/fr.json", "src/b/en.json"])
    stdin = {
        "config": GOOD,
        "sources": [
            _src("src/locales/en.json", "src/locales/fr.json:fr"),
            _src("src/b/en.json"),
        ],
        "left_out": [],
    }
    result = json.loads(_run(tmp_path, stdin).stdout)
    assert [p["rule"] for p in result["problems"]] == ["source-uncovered"]
    assert result["entries"][0]["sources"] == ["src/locales/en.json"]
    stdin["left_out"] = ["src/b/en.json"]
    assert json.loads(_run(tmp_path, stdin).stdout)["ok"] is True


@pytest.mark.parametrize(
    ("value", "detail_start"),
    [
        ("a.json", "left_out: must be a list"),
        ([3], "left_out[0]: must be"),
        (["../a.json"], "left_out[0]"),
        ([".env.local"], "left_out[0]"),
    ],
)
def test_check_bad_left_out_fails(
    tmp_path: Path, value: Any, detail_start: str
) -> None:
    request = {"config": GOOD, "sources": [_src("src/locales/en.json")]}
    done = _run(tmp_path, {**request, "left_out": value})
    assert done.returncode == 1, value
    out = json.loads(done.stdout)
    assert out["field"] == "left_out"
    assert out["error"] in ("bad input", "file refused")
    assert out["detail"].startswith(detail_start), out


@pytest.mark.parametrize(
    "extra",
    [{}, {"sources": None}, {"sources": []}, {"sources": None, "left_out": []}],
)
def test_check_requires_a_non_empty_sources_list(
    tmp_path: Path, extra: Dict[str, Any]
) -> None:
    done = _run(tmp_path, {"config": GOOD, **extra})
    assert done.returncode == 1, extra
    assert "error" in json.loads(done.stdout)


@pytest.mark.parametrize("path", ["src//en.json", "src/./en.json", "src\\en.json"])
def test_check_refuses_a_path_not_in_normal_form(tmp_path: Path, path: str) -> None:
    _tree(tmp_path, ["src/en.json"])
    config = "filters:\n" + _file("src/en.json", "src/<lang>.json")
    done = _run(tmp_path, {"config": config, "sources": [_src(path)]})
    assert done.returncode == 1, path
    assert json.loads(done.stdout) == {
        "error": "bad input",
        "field": "sources",
        "detail": "sources[0].path: must be a normal '/' path inside the repo",
    }


def test_a_long_result_goes_to_a_file_with_its_counts(tmp_path: Path) -> None:
    names = [f"a/f{i}.json" for i in range(60)]
    _tree(tmp_path, names)
    config = "filters:\n" + "".join(_file(n, "a/<lang>/" + n[2:]) for n in names[:35])
    stdin = {"config": config + "x: 1\ny: 1\n", "sources": [_src(n) for n in names]}
    done = _run(tmp_path, stdin)
    assert done.returncode == 0, done.stdout
    line = json.loads(done.stdout)
    path = Path(line["file"])
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    finally:
        path.unlink()
    assert line["counts"] == {"problems": 25, "warnings": 2}
    assert (len(result["problems"]), result["problems_more"]) == (20, 5)


# the link status


def _slug(path: str, repository: str = "eval-org/storefront") -> str:
    return hashlib.md5(f"github#{repository}#main#{path}".encode()).hexdigest()


TWO = (
    "filters:\n"
    + _file("a/en.json", "a/<lang>.json")
    + _file("b/en.json", "b/<lang>.json")
)
LINK: Dict[str, Any] = {
    "branch": "main",
    "service": "github",
    "repository": "eval-org/storefront",
}


def _linked(repo: Path, resources: List[str], **given: Any) -> Dict[str, Any]:
    _tree(repo, ["a/en.json", "b/en.json"])
    sources = [_src("a/en.json"), _src("b/en.json")]
    return gitapp_config.check(
        TWO, repo, sources, [], **{**LINK, **given, "resources": resources}
    )


def test_the_resource_name_is_gitapps_public_example() -> None:
    name = gitapp_config._resource_name(
        "github",
        "transifex/GitHub-Transifex-Integration",
        "master",
        "source/product_A.json",
    )
    assert name == "4e18446ca9ed69e98e4846aca5a1d816"


def test_every_source_with_its_resource_is_linked(tmp_path: Path) -> None:
    result = _linked(tmp_path, [_slug("a/en.json"), _slug("b/en.json"), "other"])
    assert result["link"] == {
        "linked": True,
        "with_resource": 2,
        "sources": [
            {"path": "a/en.json", "resource": _slug("a/en.json")},
            {"path": "b/en.json", "resource": _slug("b/en.json")},
        ],
    }


def test_a_source_without_its_resource_is_not_yet_linked(tmp_path: Path) -> None:
    result = _linked(tmp_path, [_slug("a/en.json")])
    assert result["link"] == {
        "linked": False,
        "with_resource": 1,
        "sources": [
            {"path": "a/en.json", "resource": _slug("a/en.json")},
            {"path": "b/en.json", "resource": None},
        ],
    }
    assert result["ok"] is True


def test_another_repository_name_is_not_yet_linked(tmp_path: Path) -> None:
    slugs = [_slug("a/en.json"), _slug("b/en.json")]
    result = _linked(tmp_path, slugs, repository="eval-org/Storefront")
    assert result["link"]["linked"] is False
    assert result["link"]["with_resource"] == 0


@pytest.mark.parametrize("field", ["service", "repository", "branch"])
def test_a_null_link_input_is_not_yet_linked(tmp_path: Path, field: str) -> None:
    slugs = [_slug("a/en.json"), _slug("b/en.json")]
    result = _linked(tmp_path, slugs, **{field: None})
    assert result["link"]["linked"] is False
    assert [s["resource"] for s in result["link"]["sources"]] == [None, None]


def test_a_config_matching_no_source_is_not_linked(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json"])
    text = "filters:\n" + _file("c/en.json", "c/<lang>.json")
    result = gitapp_config.check(
        text, tmp_path, [_src("a/en.json")], [], resources=[], **LINK
    )
    assert result["link"] == {"linked": False, "with_resource": 0, "sources": []}


def test_no_resources_gives_no_link(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "b/en.json"])
    result = _full(TWO, tmp_path, [_src("a/en.json"), _src("b/en.json")])
    assert result["link"] is None


def test_a_config_with_problems_still_gives_them_with_the_link(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "b/en.json", "c/en.json"])
    sources = [_src("a/en.json"), _src("b/en.json"), _src("c/en.json")]
    result = gitapp_config.check(
        TWO, tmp_path, sources, [], resources=[_slug("a/en.json")], **LINK
    )
    assert result["ok"] is False
    assert _rules(result) == ["source-uncovered"]
    assert [s["path"] for s in result["link"]["sources"]] == ["a/en.json", "b/en.json"]
    assert result["link"]["with_resource"] == 1


def test_check_gives_the_link_through_the_command(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "b/en.json"])
    (tmp_path / "transifex.yml").write_text(TWO, encoding="utf-8")
    stdin = {
        "sources": [_src("a/en.json"), _src("b/en.json")],
        "resources": [_slug("a/en.json"), _slug("b/en.json")],
        **LINK,
    }
    done = _run(tmp_path, stdin, "--file", "transifex.yml")
    assert done.returncode == 0, done.stdout
    assert json.loads(done.stdout)["link"]["linked"] is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("resources", "abc"),
        ("resources", [3]),
        ("branch", 3),
        ("service", ["github"]),
        ("repository", {"a": 1}),
    ],
)
def test_check_bad_link_input_fails(tmp_path: Path, field: str, value: Any) -> None:
    _tree(tmp_path, ["a/en.json"])
    stdin = {"config": GOOD, "sources": [_src("a/en.json")], **LINK, "resources": []}
    stdin[field] = value
    done = _run(tmp_path, stdin)
    assert done.returncode == 1, (field, value)
    assert "error" in json.loads(done.stdout)


# the language mapping

PROJECT = {"source_language": "en", "languages": ["de", "pt_BR"]}


def _mapped(
    repo: Path, settings: str = "", project: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    _tree(repo, ["a/en.json", "a/pt-BR.json", "a/de.json"])
    text = "filters:\n" + _file("a/en.json", "a/<lang>.json") + settings
    sources = [_src("a/en.json", "a/pt-BR.json:pt-BR", "a/de.json:de")]
    return gitapp_config.check(text, repo, sources, [], project=project)


def test_a_code_spelled_unlike_the_project_needs_a_mapping(tmp_path: Path) -> None:
    result = _mapped(tmp_path, project=PROJECT)
    assert result["ok"] is False
    assert [(p["rule"], p["entry"]) for p in result["problems"]] == [
        ("language-mapping-missing", "settings")
    ]
    assert "pt_BR: pt-BR" in result["problems"][0]["message"]


def test_the_mapping_entry_satisfies_it(tmp_path: Path) -> None:
    settings = "settings:\n  language_mapping:\n    pt_BR: pt-BR\n"
    result = _mapped(tmp_path, settings, PROJECT)
    assert result["ok"] is True
    assert result["problems"] == []


def test_a_mapping_to_the_same_spelling_is_only_a_warning(tmp_path: Path) -> None:
    # the recipe never writes one, so it is in the file already and does no harm
    settings = "settings:\n  language_mapping:\n    pt_BR: pt-BR\n    de: de\n"
    result = _mapped(tmp_path, settings, PROJECT)
    assert result["ok"] is True
    assert result["problems"] == []
    problem = result["warnings"][0]
    assert (problem["rule"], problem["entry"], problem["line"]) == (
        "language-mapping-unneeded",
        "settings",
        10,  # `de: de`
    )


def test_one_language_spelled_two_ways_is_a_conflict(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "a/pt-BR.json", "b/en.json", "b/pt_BR.json"])
    text = (
        "filters:\n"
        + _file("a/en.json", "a/<lang>.json")
        + _file("b/en.json", "b/<lang>.json")
    )
    sources = [
        _src("a/en.json", "a/pt-BR.json:pt-BR"),
        _src("b/en.json", "b/pt_BR.json:pt_BR"),
    ]
    result = gitapp_config.check(text, tmp_path, sources, [], project=PROJECT)
    assert _rules(result) == ["language-conflict"]
    message = result["problems"][0]["message"]
    assert "pt-BR" in message and "pt_BR" in message
    assert result["problems"][0]["entry"] is None


def test_a_conflict_is_found_by_transifex_code(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "a/sr-Latn.json", "b/en.json", "b/sr@latin.json"])
    text = (
        "filters:\n"
        + _file("a/en.json", "a/<lang>.json")
        + _file("b/en.json", "b/<lang>.json")
    )
    latin = {
        "path": "a/sr-Latn.json",
        "language": "sr-Latn",
        "transifex_code": "sr@latin",
    }
    sources = [
        {"path": "a/en.json", "translations": [latin]},
        _src("b/en.json", "b/sr@latin.json:sr@latin"),
    ]
    project = {"source_language": "en", "languages": ["sr@latin"]}
    result = gitapp_config.check(text, tmp_path, sources, [], project=project)
    assert "language-conflict" in _rules(result)
    message = next(p for p in result["problems"] if p["rule"] == "language-conflict")
    assert "sr-Latn" in message["message"] and "sr@latin" in message["message"]


def test_a_missing_mapping_is_found_by_the_transifex_code(tmp_path: Path) -> None:
    res = "app/src/main/res/values"
    names = ["", "-de", "-fr-rCA", "-in"]
    _tree(tmp_path, [f"{res}{n}/strings.xml" for n in names])
    text = "filters:\n" + _entry(
        "file",
        file_format="ANDROID",
        source_file=f"{res}/strings.xml",
        translation_files_expression=f"{res}-<lang>/strings.xml",
    )
    translations = [
        {"path": f"{res}-de/strings.xml", "language": "de", "transifex_code": "de"},
        {
            "path": f"{res}-fr-rCA/strings.xml",
            "language": "fr-rCA",
            "transifex_code": "fr_CA",
        },
        {"path": f"{res}-in/strings.xml", "language": "in", "transifex_code": "id"},
    ]
    sources = [{"path": f"{res}/strings.xml", "translations": translations}]
    project = {"source_language": "en", "languages": ["de", "fr_CA", "id"]}
    result = gitapp_config.check(text, tmp_path, sources, [], project=project)
    missing = [
        p["message"]
        for p in result["problems"]
        if p["rule"] == "language-mapping-missing"
    ]
    assert len(missing) == 2
    assert "fr_CA: fr-rCA" in missing[0] and "id: in" in missing[1]
    mapped = text + "settings:\n  language_mapping:\n    fr_CA: fr-rCA\n    id: in\n"
    assert gitapp_config.check(mapped, tmp_path, sources, [], project=project)["ok"]


def test_a_source_language_unlike_the_project_blocks(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json"])
    text = "filters:\n" + _file("a/en.json", "a/<lang>.json", source_language="de")
    sources = [_src("a/en.json")]
    result = gitapp_config.check(text, tmp_path, sources, [], project=PROJECT)
    assert result["ok"] is False
    problem = result["problems"][0]
    assert (problem["rule"], problem["entry"], problem["line"]) == (
        "source-language-mismatch",
        1,
        3,
    )
    # the file's own value is never quoted
    assert problem["message"] == (
        "source_language is not the project's source language en"
    )
    assert _full(text, tmp_path, sources)["problems"] == []


def test_a_source_language_spelled_like_the_project_passes(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json"])
    text = "filters:\n" + _file("a/en.json", "a/<lang>.json", source_language="EN")
    sources = [_src("a/en.json")]
    result = gitapp_config.check(text, tmp_path, sources, [], project=PROJECT)
    assert [p["rule"] for p in result["problems"]] == []


def test_a_source_language_unlike_the_project_warns_on_a_kept_entry(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, ["a/en.json", "old/de.json"])
    text = (
        "filters:\n"
        + _file("a/en.json", "a/<lang>.json")
        + _file("old/de.json", "old/<lang>.json", source_language="de")
    )
    result = gitapp_config.check(
        text, tmp_path, [_src("a/en.json")], [], project=PROJECT
    )
    assert result["ok"] is True
    assert [(w["rule"], w["entry"]) for w in result["warnings"]] == [
        ("source-language-mismatch", 2)
    ]


def test_the_project_source_language_needs_a_mapping_too(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/base.json", "a/pt-BR.json"])
    text = "filters:\n" + _file("a/base.json", "a/<lang>.json", source_language="pt_BR")
    sources = [_src("a/base.json", "a/pt-BR.json:pt-BR")]
    project = {"source_language": "pt_BR", "languages": ["de"]}
    result = gitapp_config.check(text, tmp_path, sources, [], project=project)
    assert _rules(result) == ["language-mapping-missing"]


def test_a_byte_order_mark_in_the_text_is_dropped() -> None:
    assert _check("\ufeff" + GOOD) == _check(GOOD)


def test_no_mapping_rule_runs_with_no_project(tmp_path: Path) -> None:
    settings = "settings:\n  language_mapping:\n    de: de\n"
    assert _mapped(tmp_path, settings)["problems"] == []
    _tree(tmp_path, ["b/en.json", "b/pt_BR.json"])
    text = (
        "filters:\n"
        + _file("a/en.json", "a/<lang>.json")
        + _file("b/en.json", "b/<lang>.json")
    )
    sources = [
        _src("a/en.json", "a/pt-BR.json:pt-BR"),
        _src("b/en.json", "b/pt_BR.json:pt_BR"),
    ]
    assert gitapp_config.check(text, tmp_path, sources, [])["problems"] == []


def test_check_takes_the_project_through_the_command(tmp_path: Path) -> None:
    _tree(tmp_path, ["a/en.json", "a/pt-BR.json"])
    stdin = {
        "config": "filters:\n" + _file("a/en.json", "a/<lang>.json"),
        "sources": [_src("a/en.json", "a/pt-BR.json:pt-BR")],
        "project": PROJECT,
    }
    done = _run(tmp_path, stdin)
    assert done.returncode == 0, done.stdout
    assert _rules(json.loads(done.stdout)) == ["language-mapping-missing"]


@pytest.mark.parametrize(
    "project",
    [
        "en",
        [],
        {"languages": ["de"]},
        {"source_language": 3, "languages": ["de"]},
        {"source_language": "en", "languages": "de"},
        {"source_language": "en", "languages": [3]},
    ],
)
def test_check_bad_project_fails(tmp_path: Path, project: Any) -> None:
    _tree(tmp_path, ["src/locales/en.json"])
    stdin = {
        "config": GOOD,
        "sources": [_src("src/locales/en.json")],
        "project": project,
    }
    done = _run(tmp_path, stdin)
    assert done.returncode == 1, project
    assert json.loads(done.stdout) == {"error": "bad input", "field": "project"}


def test_check_takes_the_sources_as_the_inventory_lists_them(tmp_path: Path) -> None:
    # the shape the connect references give: one item per group with a source
    for lang, text in (("en", "Hello"), ("fr", "Bonjour"), ("pt-br", "Olá")):
        path = tmp_path / "src" / "locales" / lang / "app.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"hi": text}), encoding="utf-8")
    groups = inventory.collect(tmp_path, source_language="en")["groups"]
    sources = [
        {"path": g["source"]["path"], "translations": g["translations"]}
        for g in groups
        if g["source"]
    ]
    codes = [t.get("transifex_code") for t in sources[0]["translations"]]
    assert "pt_BR" in codes, groups
    config = "filters:\n" + _file(
        "src/locales/en/app.json", "src/locales/<lang>/app.json"
    )
    project = {"source_language": "en", "languages": ["fr", "pt_BR"]}
    stdin = {"config": config, "sources": sources, "project": project}
    done = _run(tmp_path, stdin)
    assert done.returncode == 0, done.stdout
    # pt-br is read through its code, pt_BR, so it needs a mapping
    assert "language-mapping-missing" in _rules(json.loads(done.stdout))


@pytest.mark.parametrize(
    ("sources", "detail_start"),
    [
        ("a.json", "sources: must be a non-empty list"),
        ([], "sources: must be a non-empty list"),
        (["a.json"], "sources[0]: must be an object"),
        ([{"format": "PO"}], "sources[0].path: must be"),
        ([{"path": 3}], "sources[0].path: must be"),
        ([{"path": {"path": "a.json"}}], "sources[0].path: must be"),
        ([{"path": ""}], "sources[0].path: must be"),
        ([{"path": "../a.json"}], "sources[0].path: must be a normal '/' path inside"),
        ([{"path": "src/\ud800.json"}], "sources[0].path: cannot be used"),
        ([{"path": "src/\udc80.json"}], "sources[0].path: cannot be used"),
        ([{"path": ".env"}], "sources[0].path"),
        ([{"path": "a.json", "translations": "x"}], "sources[0].translations: must"),
        (
            [{"path": "a.json", "translations": {"fr": "fr.json"}}],
            "sources[0].translations: must be a list",
        ),
        (
            [{"path": "a.json", "translations": ["fr.json"]}],
            "sources[0].translations[0]: must be an object",
        ),
        (
            [{"path": "a.json", "translations": [{"path": "b.json"}]}],
            "sources[0].translations[0]: 'language' must",
        ),
        (
            [
                {"path": "a.json", "translations": []},
                {"path": "b.json", "translations": [{"path": "c.json", "language": 3}]},
            ],
            "sources[1].translations[0]: 'language' must",
        ),
        (
            [{"path": "a.json", "translations": [{"path": ".env", "language": "fr"}]}],
            "sources[0].translations[0].path",
        ),
    ],
)
def test_a_bad_source_says_which_item_is_wrong(
    tmp_path: Path, sources: Any, detail_start: str
) -> None:
    done = _run(tmp_path, {"config": GOOD, "sources": sources})
    assert done.returncode == 1, sources
    out = json.loads(done.stdout)
    assert out["field"] == "sources"
    assert out["error"] in ("bad input", "file refused")
    assert out["detail"].startswith(detail_start), out


@pytest.mark.parametrize("code", [3, 0, False, []])
def test_a_non_string_transifex_code_is_named(tmp_path: Path, code: Any) -> None:
    item = {"path": "b.json", "language": "fr", "transifex_code": code}
    done = _run(
        tmp_path,
        {"config": GOOD, "sources": [{"path": "a.json", "translations": [item]}]},
    )
    assert done.returncode == 1, code
    out = json.loads(done.stdout)
    assert out["field"] == "sources"
    assert out["detail"].startswith("sources[0].translations[0]: 'transifex_code' must")
