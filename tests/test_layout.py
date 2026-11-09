"""Tests for the layout check.

Every bad tree is built in `tmp_path` at test time; nothing is committed under
`tests/fixtures/layout/`.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Set

import pytest
from checks import layout
from checks.layout import STDLIB_NAMES, check_layout

REPO = Path(__file__).resolve().parent.parent
PLUGIN = REPO / "plugin"
LAYOUT_SCRIPT = REPO / "tools" / "checks" / "layout.py"

Finding = Dict[str, Any]
Builder = Callable[[Path], None]


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _good_plugin(base: Path) -> Path:
    """A minimal clean plugin with two skills, one shared script and one skill script."""
    root = base / "plugin"
    manifest = {"name": "transifex", "skills": ["./skills/sync", "./skills/localize"]}
    _write(root / ".claude-plugin" / "plugin.json", json.dumps(manifest))
    for skill in ("sync", "localize"):
        _write(root / "skills" / skill / "SKILL.md", "---\nname: x\n---\n")
    _write(root / "skills" / "sync" / "references" / "notes.md", "notes\n")
    _write(root / "skills" / "sync" / "scripts" / "push_files.py", "x = 1\n")
    _write(root / "scripts" / "shared_util.py", "x = 1\n")
    return root


def _findings(root: Path) -> List[Finding]:
    result = check_layout(root)
    assert list(result) == ["findings"]
    return list(result["findings"])


def _hits(findings: List[Finding], rule: str) -> List[str]:
    return sorted(f["path"] for f in findings if f["rule"] == rule)


def _symlink(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as error:  # pragma: no cover
        pytest.skip(f"cannot create symlinks here: {type(error).__name__}")


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _evals_folder(root: Path) -> None:
    _write(root / "evals" / "case.yaml", "x\n")


def _test_file(root: Path) -> None:
    _write(root / "skills" / "sync" / "scripts" / "test_x.py", "x = 1\n")


def _fixtures_under_skill(root: Path) -> None:
    _write(root / "skills" / "sync" / "fixtures" / "a.txt", "x\n")


def _readme_at_root(root: Path) -> None:
    _write(root / "README.md", "x\n")


def _mcp_json_in_a_skill(root: Path) -> None:
    _write(root / "skills" / "sync" / ".mcp.json", "{}\n")


def _skill_not_in_manifest(root: Path) -> None:
    _write(root / "skills" / "extra" / "SKILL.md", "---\nname: extra\n---\n")


def _test_only_skill(root: Path) -> None:
    _write(root / "skills" / "sample" / "SKILL.md", "---\nname: sample\n---\n")


def _symlink_in_scripts(root: Path) -> None:
    _symlink(root / "scripts" / "linked.py", root / "scripts" / "shared_util.py")


def _marker_in_scripts(root: Path) -> None:
    _write(root / "scripts" / "conftest.py", "x = 1\n")


def _subfolder_under_scripts(root: Path) -> None:
    _write(root / "scripts" / "txlib" / "x.py", "x = 1\n")


def _init_in_scripts(root: Path) -> None:
    _write(root / "scripts" / "__init__.py", "")


def _same_name_twice(root: Path) -> None:
    _write(root / "skills" / "sync" / "scripts" / "shared_util.py", "x = 1\n")


def _stdlib_named_file(root: Path) -> None:
    _write(root / "scripts" / "html.py", "x = 1\n")


# (case id, builder, rule, expected paths of that rule)
BAD_TREES = [
    ("evals-folder", _evals_folder, "outside-definition", ["plugin/evals"]),
    (
        "test-file",
        _test_file,
        "test-only-marker",
        ["plugin/skills/sync/scripts/test_x.py"],
    ),
    (
        "fixtures-under-skill",
        _fixtures_under_skill,
        "outside-definition",
        ["plugin/skills/sync/fixtures"],
    ),
    ("readme-at-root", _readme_at_root, "outside-definition", ["plugin/README.md"]),
    (
        "skill-not-in-manifest",
        _skill_not_in_manifest,
        "outside-definition",
        ["plugin/skills/extra"],
    ),
    (
        "test-only-skill",
        _test_only_skill,
        "outside-definition",
        ["plugin/skills/sample"],
    ),
    ("symlink", _symlink_in_scripts, "symlink", ["plugin/scripts/linked.py"]),
    (
        "marker-in-scripts",
        _marker_in_scripts,
        "test-only-marker",
        ["plugin/scripts/conftest.py"],
    ),
    (
        "subfolder-under-scripts",
        _subfolder_under_scripts,
        "outside-definition",
        ["plugin/scripts/txlib"],
    ),
    (
        "init-in-scripts",
        _init_in_scripts,
        "outside-definition",
        ["plugin/scripts/__init__.py"],
    ),
    (
        "same-name-twice",
        _same_name_twice,
        "duplicate-name",
        ["plugin/scripts/shared_util.py"],
    ),
    ("stdlib-name", _stdlib_named_file, "stdlib-name", ["plugin/scripts/html.py"]),
    (
        "mcp-json-in-a-skill",
        _mcp_json_in_a_skill,
        "outside-definition",
        ["plugin/skills/sync/.mcp.json"],
    ),
]


def test_real_plugin_is_clean() -> None:
    assert check_layout(PLUGIN) == {"findings": []}


def test_good_tree_is_clean(tmp_path: Path) -> None:
    assert _findings(_good_plugin(tmp_path)) == []


def test_mcp_json_at_the_plugin_root_is_allowed(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _write(root / ".mcp.json", "{}\n")
    assert _findings(root) == []


@pytest.mark.parametrize(
    ("builder", "rule", "paths"),
    [pytest.param(b, r, p, id=i) for i, b, r, p in BAD_TREES],
)
def test_bad_tree_fails_with_rule_and_path(
    tmp_path: Path, builder: Builder, rule: str, paths: List[str]
) -> None:
    root = _good_plugin(tmp_path)
    builder(root)
    findings = _findings(root)
    assert _hits(findings, rule) == paths
    for finding in findings:
        assert set(finding) == {"rule", "path", "message"}
        assert finding["message"]


def test_tracked_pyc_is_bytecode(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    root = _good_plugin(tmp_path)
    pyc = root / "scripts" / "__pycache__" / "shared_util.cpython-39.pyc"
    pyc.parent.mkdir()
    pyc.write_bytes(b"\x00")
    _git(tmp_path, "add", "-f", "-A")
    findings = _findings(root)
    assert _hits(findings, "bytecode") == [
        "plugin/scripts/__pycache__/shared_util.cpython-39.pyc"
    ]
    assert [f["rule"] for f in findings] == ["bytecode"]


def test_untracked_bytecode_on_disk_is_skipped(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    root = _good_plugin(tmp_path)
    pyc = root / "scripts" / "__pycache__" / "shared_util.cpython-39.pyc"
    pyc.parent.mkdir()
    pyc.write_bytes(b"\x00")
    _write(root / "skills" / "sync" / "scripts" / "stray.pyc", "x")
    assert _findings(root) == []


def test_duplicate_name_names_both_paths(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _same_name_twice(root)
    (finding,) = [f for f in _findings(root) if f["rule"] == "duplicate-name"]
    assert "plugin/scripts/shared_util.py" in finding["message"]
    assert "plugin/skills/sync/scripts/shared_util.py" in finding["message"]


def test_duplicate_name_ignores_case(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _write(root / "skills" / "sync" / "scripts" / "Shared_Util.py", "x = 1\n")
    assert len(_hits(_findings(root), "duplicate-name")) == 1


def test_stdlib_name_ignores_case_and_covers_removed_modules(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _write(root / "scripts" / "JSON.py", "x = 1\n")
    _write(root / "scripts" / "formatter.py", "x = 1\n")  # removed in 3.10
    assert _hits(_findings(root), "stdlib-name") == [
        "plugin/scripts/JSON.py",
        "plugin/scripts/formatter.py",
    ]


def test_stdlib_name_matches_mixed_case_module_names(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _write(root / "scripts" / "cProfile.py", "x = 1\n")
    assert _hits(_findings(root), "stdlib-name") == ["plugin/scripts/cProfile.py"]


@pytest.mark.parametrize(
    "name",
    [
        "test_a.py",
        "a_test.py",
        "a.test.py",
        "a.spec.js",
        "conftest.py",
        "Test_foo.py",
        "Conftest.py",
        "foo_TEST.py",
        "a.Test.py",
    ],
)
def test_marker_file_names(tmp_path: Path, name: str) -> None:
    root = _good_plugin(tmp_path)
    _write(root / "scripts" / name, "x = 1\n")
    assert _hits(_findings(root), "test-only-marker") == [f"plugin/scripts/{name}"]


@pytest.mark.parametrize(
    "segment",
    ["test", "tests", "__tests__", "eval", "evals", "fixture", "fixtures", "mocks"],
)
def test_marker_segments(tmp_path: Path, segment: str) -> None:
    root = _good_plugin(tmp_path)
    _write(root / "skills" / "sync" / segment / "a.txt", "x\n")
    findings = _findings(root)
    assert _hits(findings, "test-only-marker") == [f"plugin/skills/sync/{segment}"]
    assert _hits(findings, "outside-definition") == [f"plugin/skills/sync/{segment}"]


def test_symlink_is_reported_and_not_followed(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    outside = tmp_path / "elsewhere"
    _write(outside / "tests" / "x.py", "x = 1\n")
    _symlink(root / "skills" / "sync" / "references" / "dirlink", outside)
    findings = _findings(root)
    assert [(f["rule"], f["path"]) for f in findings] == [
        ("symlink", "plugin/skills/sync/references/dirlink")
    ]


def test_stdlib_names_union_includes_removed_and_new_modules() -> None:
    assert {"formatter", "parser", "symbol", "tomllib", "json", "html"} <= STDLIB_NAMES


@pytest.mark.skipif(
    sys.version_info < (3, 10), reason="sys.stdlib_module_names needs Python 3.10"
)
def test_stdlib_list_holds_every_running_stdlib_name() -> None:
    missing = sorted(set(sys.stdlib_module_names) - STDLIB_NAMES)  # type: ignore[attr-defined,unused-ignore]
    assert missing == [], f"add these names to STDLIB_NAMES in layout.py: {missing}"


def _run_cli(*args: str) -> "subprocess.CompletedProcess[str]":
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    return subprocess.run(
        [sys.executable, "-I", "-B", str(LAYOUT_SCRIPT), *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        env=env,
    )


def test_cli_prints_one_compact_json_on_a_clean_tree() -> None:
    done = _run_cli("plugin")
    assert done.returncode == 0, done.stderr
    assert done.stdout == '{"findings":[]}\n'


def test_cli_prints_findings_and_exits_one(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _readme_at_root(root)
    done = _run_cli(str(root))
    assert done.returncode == 1
    assert done.stdout.count("\n") == 1
    value = json.loads(done.stdout)
    assert (
        done.stdout
        == json.dumps(value, separators=(",", ":"), ensure_ascii=False) + "\n"
    )
    assert [(f["rule"], f["path"]) for f in value["findings"]] == [
        ("outside-definition", "plugin/README.md")
    ]


def _imported(path: Path) -> Set[str]:
    names: Set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


SHIPPED = sorted(PLUGIN.rglob("*.py"))


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.name)
def test_shipped_code_imports_only_the_standard_library(path: Path) -> None:
    # The dev environment has third-party packages installed, so an import of one
    # would pass every other check and fail on a user's machine.
    local = {script.stem for script in SHIPPED}
    names = _imported(path)
    assert names <= set(STDLIB_NAMES) | {"__future__"} | local


@pytest.mark.parametrize(
    "code",
    [
        "from urllib import request\n",
        "import urllib.request\n",
        "import http.client as h\n",
        "import socket\n",
        "from ssl import create_default_context\n",
        "import ftplib\n",
        "import smtplib\n",
        "import imaplib\n",
        "import poplib\n",
        "import telnetlib\n",
        "from xmlrpc import client\n",
    ],
)
def test_network_import_needs_an_allowlist_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    root = _good_plugin(tmp_path)
    _write(root / "scripts" / "fetch_strings.py", code)
    path = "plugin/scripts/fetch_strings.py"
    assert _hits(_findings(root), "network-import") == [path]
    assert layout.NETWORK_ALLOWED == frozenset()
    monkeypatch.setattr(layout, "NETWORK_ALLOWED", frozenset({"fetch_strings.py"}))
    assert _hits(_findings(root), "network-import") == []


def test_other_imports_and_broken_files_are_not_network_imports(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _write(root / "scripts" / "fine.py", "import json\nfrom . import socket_like\n")
    _write(
        root / "scripts" / "parse.py",
        "import urllib.parse\nfrom urllib.parse import urljoin\n",
    )
    _write(root / "scripts" / "broken.py", "def (:\n")
    assert _hits(_findings(root), "network-import") == []


def test_the_rule_looks_at_the_plugin_only(tmp_path: Path) -> None:
    root = _good_plugin(tmp_path)
    _write(tmp_path / "tools" / "fetch.py", "import urllib.request\n")
    assert _hits(_findings(root), "network-import") == []
