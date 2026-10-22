"""Unit tests for the file listing: git call, walk, scope rules, size and read limits."""

from __future__ import annotations

import builtins
import io
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping

import assess_files
import pytest
from assess_helpers import Content, git_available, init_repo, run_git, write_files

GIT_ARGS = [
    "-c",
    "core.fsmonitor=false",
    "ls-files",
    "-z",
    "--cached",
    "--others",
    "--exclude-standard",
]
MB = 1024 * 1024


@pytest.fixture(autouse=True)
def empty_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give git an empty home, so a global ignore file cannot change a listing."""
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "XDG_CONFIG_HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))


@pytest.fixture(params=["git", "walk"])
def mode(request: pytest.FixtureRequest) -> str:
    if request.param == "git" and not git_available():
        pytest.skip("git is not installed")
    return str(request.param)


def _prepare(root: Path, files: Mapping[str, Content], how: str) -> Path:
    write_files(root, files)
    if how == "git":
        init_repo(root)
    return root


def _listing(root: Path, files: Mapping[str, Content], how: str) -> Dict[str, Any]:
    """Write `files` and list them through git (`git`) or by walking (`walk`)."""
    _prepare(root, files, how)
    out: Dict[str, Any] = assess_files.list_files(root)
    assert out["mode"] == how
    return out


def _entries(out: Dict[str, Any], key: str) -> Dict[str, Dict[str, Any]]:
    entries: Dict[str, Dict[str, Any]] = {item["path"]: item for item in out[key]}
    return entries


@pytest.fixture
def spy_subprocess(monkeypatch: pytest.MonkeyPatch) -> Dict[str, List[Any]]:
    """Record every process start: `run` calls and `Popen` constructions."""
    calls: Dict[str, List[Any]] = {"run": [], "popen": []}
    real_run = subprocess.run
    real_popen: Any = subprocess.Popen

    class SpyPopen(real_popen):  # type: ignore[misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            calls["popen"].append((args, kwargs))
            super().__init__(*args, **kwargs)

    def spy_run(*args: Any, **kwargs: Any) -> Any:
        calls["run"].append((args, kwargs))
        return real_run(*args, **kwargs)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("another way to start a process was used")

    monkeypatch.setattr(subprocess, "run", spy_run)
    monkeypatch.setattr(subprocess, "Popen", SpyPopen)
    monkeypatch.setattr(os, "system", refuse)
    monkeypatch.setattr(os, "popen", refuse)
    return calls


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    """Record the name of every file opened through `open` or `io.open`."""
    seen: List[str] = []
    real_open = io.open

    def spy_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(file, (str, os.PathLike)):
            seen.append(os.fspath(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", spy_open)
    monkeypatch.setattr(builtins, "open", spy_open)
    return seen


@pytest.fixture
def scanned(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    """Record every folder the walk lists."""
    seen: List[str] = []
    real_scandir = os.scandir

    def spy_scandir(path: Any = ".") -> Any:
        seen.append(os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", spy_scandir)
    return seen


def _relative(root: Path, folder: str) -> List[str]:
    real = os.path.realpath(root)
    rel = os.path.relpath(os.path.realpath(folder), real)
    return [] if rel == "." else rel.replace(os.sep, "/").split("/")


TREE: Dict[str, Content] = {
    "README.md": "# Demo\n",
    "package.json": '{"name": "demo"}\n',
    "src/app.js": "export const a = 1;\n",
    "src/locales/en.json": '{"hello": "Hello"}\n',
    "src/locales/fr.json": '{"hello": "Bonjour"}\n',
    "node_modules/pkg/locales/en.json": '{"x": "y"}\n',
    ".tox/env/x.py": "x = 1\n",
    "docs/notes.txt": "notes\n",
    ".env": "SECRET=fake\n",
    "assets/logo.png": b"\x89PNG\xff\xfe\x00",
}


# the listing


def test_git_listing_is_the_one_command_with_a_timeout(
    tmp_path: Path, spy_subprocess: Dict[str, List[Any]]
) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    root = tmp_path / "repo"
    write_files(root, {"a.txt": "a\n"})
    init_repo(root)
    spy_subprocess["run"].clear()
    spy_subprocess["popen"].clear()
    out = assess_files.list_files(root)
    assert out["mode"] == "git"
    assert len(spy_subprocess["run"]) == 1
    assert len(spy_subprocess["popen"]) == 1
    args, kwargs = spy_subprocess["run"][0]
    argv = list(args[0])
    assert argv[1:] == GIT_ARGS
    assert os.path.isabs(argv[0])
    assert os.path.basename(argv[0]).lower() in ("git", "git.exe")
    assert kwargs["timeout"] == 10
    assert os.path.realpath(kwargs["cwd"]) == os.path.realpath(root)
    assert not kwargs.get("shell")
    assert not [
        name
        for name in kwargs["env"]
        if name.startswith("GIT_") and name != "GIT_TERMINAL_PROMPT"
    ]


def test_the_listing_never_runs_a_program_the_repo_names(
    tmp_path: Path, spy_subprocess: Dict[str, List[Any]]
) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    if os.name == "nt":
        pytest.skip("the repo program is a POSIX shell script")
    root = tmp_path / "repo"
    write_files(root, {"a.txt": "a\n"})
    init_repo(root)
    marker = tmp_path / "ran"
    script = tmp_path / "monitor.sh"
    script.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    script.chmod(0o755)
    subprocess.run(
        ["git", "config", "core.fsmonitor", str(script)],
        cwd=root,
        check=True,
        capture_output=True,
    )
    # the script must work when run directly, or the check proves nothing
    subprocess.run([str(script)], check=True)
    assert marker.exists()
    marker.unlink()
    spy_subprocess["run"].clear()
    out = assess_files.list_files(root)
    assert out["mode"] == "git"
    assert out["files"] == ["a.txt"]
    assert not marker.exists()
    assert len(spy_subprocess["run"]) == 1
    env = spy_subprocess["run"][0][1]["env"]
    assert not [name for name in env if name.startswith("GIT_CONFIG")]


def test_git_and_walk_give_the_same_files_on_a_tree_without_ignored_files(
    tmp_path: Path,
) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    via_git = _listing(tmp_path / "a", TREE, "git")
    via_walk = _listing(tmp_path / "b", TREE, "walk")
    assert via_git["files"] == via_walk["files"]
    assert via_git["skipped"] == via_walk["skipped"]
    assert "src/locales/en.json" in via_git["files"]
    assert "node_modules/pkg/locales/en.json" not in via_git["files"]


def test_a_tree_that_is_not_a_repo_is_walked(tmp_path: Path) -> None:
    out = _listing(tmp_path / "plain", TREE, "walk")
    assert "src/app.js" in out["files"]


def test_the_listing_is_sorted_and_uses_forward_slashes(
    tmp_path: Path, mode: str
) -> None:
    out = _listing(tmp_path / "r", TREE, mode)
    assert out["files"] == sorted(out["files"])
    assert all("\\" not in path for path in out["files"])


def test_walk_when_git_is_missing_from_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    spy_subprocess: Dict[str, List[Any]],
) -> None:
    root = tmp_path / "repo"
    write_files(root, TREE)
    if git_available():
        init_repo(root)
    nowhere = tmp_path / "empty-bin"
    nowhere.mkdir()
    monkeypatch.setenv("PATH", str(nowhere))
    spy_subprocess["run"].clear()
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert "src/app.js" in out["files"]
    assert spy_subprocess["run"] == []


def test_walk_when_the_folder_is_not_a_repo(tmp_path: Path) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    root = write_files(tmp_path / "plain", TREE)
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert "src/app.js" in out["files"]


def test_a_git_failure_is_reported_and_nothing_is_walked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_files(tmp_path / "repo", TREE)
    (root / ".git").mkdir()

    def failing(*args: Any, **kwargs: Any) -> Any:
        return subprocess.CompletedProcess(
            args[0], 128, b"", b"fatal: detected dubious ownership in repository"
        )

    monkeypatch.setattr(subprocess, "run", failing)
    out = assess_files.list_files(root)
    assert out["mode"] == "error"
    assert "dubious ownership" in out["error"]
    assert out["files"] == []


def test_a_git_timeout_is_reported_and_nothing_is_walked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_files(tmp_path / "repo", TREE)
    (root / ".git").mkdir()
    calls: List[Any] = []

    def slow(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", slow)
    out = assess_files.list_files(root)
    assert calls and calls[0]["timeout"] == 10
    assert out["mode"] == "error"
    assert "timed out" in out["error"]
    assert out["files"] == []


def test_the_walk_applies_no_gitignore_rule(tmp_path: Path) -> None:
    root = write_files(
        tmp_path / "plain",
        {".gitignore": "local-data/\n", "local-data/a.json": '{"a": "b"}\n'},
    )
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert "local-data/a.json" in out["files"]


def test_a_folder_a_parent_repo_ignores_lists_nothing_through_git(
    tmp_path: Path,
) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    parent = init_repo(tmp_path / "parent", {".gitignore": "child/\n", "a.js": "a\n"})
    child = write_files(parent / "child", {"src/app.js": "a\n"})
    out = assess_files.list_files(child)
    assert out["mode"] == "git"
    assert out["files"] == []


def test_a_subfolder_of_a_repo_is_listed_through_git_with_the_repo_ignore_rules(
    tmp_path: Path,
) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    root = init_repo(
        tmp_path / "repo",
        {
            ".gitignore": "debug.log\n",
            "sub/app.js": "a\n",
            "sub/.gitignore": "local/\n",
            "sub/local/a.json": "{}\n",
            "sub/debug.log": "x\n",
            "top.js": "a\n",
        },
    )
    out = assess_files.list_files(root / "sub")
    assert out["mode"] == "git"
    assert out["files"] == [".gitignore", "app.js"]


def test_a_worktree_whose_git_entry_is_a_file_is_listed_through_git(
    tmp_path: Path,
) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    root = init_repo(tmp_path / "repo", {"a.js": "a\n"}, commit=True)
    tree = tmp_path / "tree"
    run_git(root, "worktree", "add", "-q", str(tree))
    assert (tree / ".git").is_file()
    out = assess_files.list_files(tree)
    assert out["mode"] == "git"
    assert out["files"] == ["a.js"]


# the walk-skip folders


def _skip_tree() -> Dict[str, Content]:
    tree: Dict[str, Content] = {"src/app.js": "export const a = 1;\n"}
    for name in assess_files.WALK_SKIP:
        tree[f"{name}/pkg/locales/en.json"] = '{"a": "b"}\n'
        if name != "build":
            tree[f"web/{name}/pkg/locales/en.json"] = '{"a": "b"}\n'
    return tree


def test_the_walk_never_enters_a_skip_folder(
    tmp_path: Path, scanned: List[str]
) -> None:
    assert len(assess_files.WALK_SKIP) == 13
    root = write_files(tmp_path / "plain", _skip_tree())
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert out["files"] == ["src/app.js"]
    for folder in scanned:
        parts = _relative(root, folder)
        assert not set(parts) & set(assess_files.WALK_SKIP), parts


def test_every_walk_skip_name_is_in_the_excluded_or_build_dir_list() -> None:
    assert set(assess_files.WALK_SKIP) == {
        ".git",
        "node_modules",
        "bower_components",
        "vendor",
        "Pods",
        ".venv",
        "venv",
        "__pycache__",
        "build",
        "dist",
        "target",
        ".next",
        ".nuxt",
    }
    for name in assess_files.WALK_SKIP:
        assert (
            name in assess_files.EXCLUDED_FOLDERS
            or name in assess_files.BUILD_DIR_NAMES
        ), name


def test_a_skipped_generated_folder_is_one_entry_and_an_excluded_one_is_dropped(
    tmp_path: Path,
) -> None:
    root = write_files(tmp_path / "plain", _skip_tree())
    out = assess_files.list_files(root)
    folders = {
        item["path"]: item for item in out["generated_excluded"] if item.get("folder")
    }
    assert set(folders) == {"build/", "dist/", "target/", ".next/", ".nuxt/"} | {
        f"web/{name}/" for name in ("dist", "target", ".next", ".nuxt")
    }
    assert all(item["reason"] == "build-dir" for item in folders.values())
    assert len(out["generated_excluded"]) == len(folders)
    assert out["skipped"] == []


def test_the_walk_never_enters_an_excluded_folder(
    tmp_path: Path, scanned: List[str]
) -> None:
    tree: Dict[str, Content] = {"src/app.js": "a\n"}
    for name in assess_files.EXCLUDED_FOLDERS:
        tree[f"{name}/x/a.json"] = '{"a": "b"}\n'
        tree[f"src/{name}/a.json"] = '{"a": "b"}\n'
    root = write_files(tmp_path / "plain", tree)
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert out["files"] == ["src/app.js"]
    assert scanned
    for folder in scanned:
        parts = _relative(root, folder)
        assert not set(parts) & set(assess_files.EXCLUDED_FOLDERS), parts


def test_links_and_unreadable_folders_under_an_excluded_folder_are_dropped(
    tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_files(
        tmp_path / "r",
        {
            "src/app.js": "a\n",
            ".idea/real/a.xml": "<a/>\n",
            ".idea/locked/b.xml": "<b/>\n",
            "coverage/real/a.json": "{}\n",
            "coverage/locked/b.json": "{}\n",
        },
    )
    try:
        for name in (".idea", "coverage"):
            os.symlink("real", root / name / "linked", target_is_directory=True)
            os.symlink("real/a.json", root / name / "alias.json")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    if mode == "git":
        init_repo(root)
    real_scandir = os.scandir

    def scandir(path: Any = ".") -> Any:
        if os.path.basename(os.fspath(path)) == "locked":
            raise PermissionError(13, "denied", os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    out = assess_files.list_files(root)
    assert out["mode"] == mode
    assert out["files"] == ["src/app.js"]
    assert out["skipped"] == []
    assert out["generated_excluded"] == []


def test_a_build_folder_at_the_root_is_one_folder_entry_in_the_walk_and_files_in_git(
    tmp_path: Path,
) -> None:
    tree: Dict[str, Content] = {
        "src/app.js": "a\n",
        "build/one.json": "{}\n",
        "build/two.json": "{}\n",
        "build/deep/three.json": "{}\n",
    }
    walked = _listing(tmp_path / "w", tree, "walk")
    assert walked["generated_excluded"] == [
        {"path": "build/", "reason": "build-dir", "folder": True}
    ]
    assert walked["files"] == ["src/app.js"]
    if git_available():
        listed = _listing(tmp_path / "g", tree, "git")
        assert listed["files"] == ["src/app.js"]
        assert _entries(listed, "generated_excluded").keys() == {
            "build/one.json",
            "build/two.json",
            "build/deep/three.json",
        }
        assert not any(item.get("folder") for item in listed["generated_excluded"])


def test_build_is_skipped_only_at_the_root_or_an_app_root(
    tmp_path: Path, mode: str
) -> None:
    out = _listing(
        tmp_path / "r",
        {
            "src/main/java/x/build/Foo.java": "class Foo {}\n",
            "lib/build/Bar.java": "class Bar {}\n",
            "packages/web/package.json": "{}\n",
            "packages/web/build/main.js": "a\n",
            "build/root.js": "a\n",
        },
        mode,
    )
    assert "src/main/java/x/build/Foo.java" in out["files"]
    assert "lib/build/Bar.java" in out["files"]
    assert "packages/web/build/main.js" not in out["files"]
    assert "build/root.js" not in out["files"]
    reasons = {item["path"]: item["reason"] for item in out["generated_excluded"]}
    assert set(reasons.values()) == {"build-dir"}
    assert any(path.startswith("packages/web/build") for path in reasons)
    assert any(path.startswith("build/") for path in reasons)


def test_in_an_android_app_only_the_app_build_folder_is_excluded(
    tmp_path: Path, mode: str
) -> None:
    out = _listing(
        tmp_path / "r",
        {
            "app/build.gradle": "plugins { id 'com.android.application' }\n",
            "app/src/main/AndroidManifest.xml": "<manifest/>\n",
            "app/src/main/java/x/build/Foo.java": "class Foo {}\n",
            "app/src/main/res/layout/main.xml": "<LinearLayout/>\n",
            "app/src/main/res/values/strings.xml": "<resources/>\n",
            "app/build/x.json": "{}\n",
            "app/build/intermediates/y.json": "{}\n",
        },
        mode,
    )
    assert "app/src/main/java/x/build/Foo.java" in out["files"]
    assert "app/src/main/res/layout/main.xml" in out["files"]
    assert "app/src/main/res/values/strings.xml" in out["files"]
    assert "app/build/x.json" not in out["files"]
    assert not [path for path in out["files"] if path.startswith("app/build/")]
    paths = {item["path"] for item in out["generated_excluded"]}
    if mode == "git":
        assert paths == {"app/build/x.json", "app/build/intermediates/y.json"}
    else:
        assert paths == {"app/build/"}


def test_app_roots_come_from_the_marker_files_of_a_listing() -> None:
    roots = assess_files.app_roots(
        [
            "package.json",
            "web/package.json",
            "py/requirements-dev.txt",
            "py/other.txt",
            "droid/src/main/AndroidManifest.xml",
            "ios/App.xcodeproj/project.pbxproj",
            "svc/Service.csproj",
            "gr/build.gradle.kts",
            "docs/readme.md",
        ]
    )
    assert roots == {".", "web", "py", "droid", "ios", "svc", "gr"}
    assert assess_files.app_roots(["docs/readme.md"]) == {"."}


def test_the_walk_finds_the_same_app_roots_as_a_listing(tmp_path: Path) -> None:
    tree: Dict[str, Content] = {
        "droid/src/main/AndroidManifest.xml": "<manifest/>\n",
        "droid/build/x.json": "{}\n",
        "ios/App.xcodeproj/project.pbxproj": "x\n",
        "ios/build/x.json": "{}\n",
        "docs/build/x.json": "{}\n",
    }
    out = _listing(tmp_path / "w", tree, "walk")
    assert {item["path"] for item in out["generated_excluded"]} == {
        "droid/build/",
        "ios/build/",
    }
    assert "docs/build/x.json" in out["files"]


# scope rules


def test_excluded_folders_are_dropped(tmp_path: Path, mode: str) -> None:
    tree: Dict[str, Content] = {"src/app.js": "a\n"}
    for name in assess_files.EXCLUDED_FOLDERS:
        tree[f"{name}/x/a.json"] = '{"a": "b"}\n'
        tree[f"src/{name}/a.json"] = '{"a": "b"}\n'
    out = _listing(tmp_path / "r", tree, mode)
    assert out["files"] == ["src/app.js"]
    assert out["generated_excluded"] == []
    assert out["skipped"] == []


def test_each_generated_rule_lands_with_its_reason(tmp_path: Path, mode: str) -> None:
    tree: Dict[str, Content] = {
        "dist/a.json": "{}\n",
        "web/out/b.json": "{}\n",
        "src/generated/c.json": "{}\n",
        "public/build/d.json": "{}\n",
        "locale/de.mo": b"\xde\x12\x04\x95",
        "static/app.min.js": "a\n",
        "static/app.bundle.js": "a\n",
        "static/app.js.map": "{}\n",
        "src/ok.js": "export const ok = 1;\n",
        ".gitattributes": (
            "/vendored/** linguist-vendored\n"
            "*.pb.js linguist-generated=true\n"
            "docs/api/ linguist-generated\n"
            "keep.pb.js -linguist-generated\n"
        ),
        "vendored/a.js": "a\n",
        "src/x.pb.js": "a\n",
        "keep.pb.js": "a\n",
        "docs/api/a.md": "a\n",
    }
    out = _listing(tmp_path / "r", tree, mode)
    reasons = {item["path"]: item["reason"] for item in out["generated_excluded"]}
    expected = {
        "dist/a.json": "build-dir",
        "web/out/b.json": "build-dir",
        "src/generated/c.json": "build-dir",
        "public/build/d.json": "build-dir",
        "locale/de.mo": "compiled",
        "static/app.min.js": "compiled",
        "static/app.bundle.js": "compiled",
        "static/app.js.map": "compiled",
        "vendored/a.js": "gitattributes",
        "src/x.pb.js": "gitattributes",
        "docs/api/a.md": "gitattributes",
    }
    if mode == "walk":
        expected.pop("dist/a.json")
        expected["dist/"] = "build-dir"
    assert reasons == expected
    assert "src/ok.js" in out["files"]
    assert "keep.pb.js" in out["files"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("// @generated\nx\n", True),
        ("/* Auto-Generated file */\nx\n", True),
        ("# AUTOGENERATED\nx\n", True),
        ("// do not edit\nx\n", True),
        ("// Code generated by a tool. DO NOT EDIT.\n", True),
        ("1\n2\n3\n4\n5\n// @generated\n", False),
        ('a: 1\nb: 2\nwarning: "Do not edit this field"\n', False),
        ("import { autoGeneratedId } from './id';\n", False),
        ('{"a": "QR code generated"}', False),
        ("", False),
    ],
)
def test_a_generated_marker_counts_only_in_a_comment_line_of_the_first_lines(
    text: str, expected: bool
) -> None:
    assert assess_files.is_generated_text(text) is expected


def test_no_file_is_opened_to_list_files(
    tmp_path: Path, mode: str, opened: List[str]
) -> None:
    root = _prepare(tmp_path / "r", {"src/app.js": "// @generated\n"}, mode)
    opened.clear()
    out = assess_files.list_files(root)
    assert out["files"] == ["src/app.js"]
    assert not [name for name in opened if name.endswith("app.js")]


def test_android_resources_are_not_a_build_folder(tmp_path: Path, mode: str) -> None:
    out = _listing(
        tmp_path / "r",
        {"src/main/res/values/strings.xml": "<resources/>\n"},
        mode,
    )
    assert out["files"] == ["src/main/res/values/strings.xml"]
    assert out["generated_excluded"] == []


ENV_FILES = (
    ".env",
    ".env.local",
    "config/.env.production",
    ".envrc",
    ".env-local",
    ".env_production",
    ".environment.json",
)


def test_env_files_are_skipped_and_never_opened(
    tmp_path: Path, mode: str, opened: List[str]
) -> None:
    tree: Dict[str, Content] = {name: "A=1\n" for name in ENV_FILES}
    tree["src/app.js"] = "a\n"
    root = _prepare(tmp_path / "r", tree, mode)
    opened.clear()
    out = assess_files.list_files(root)
    assert out["files"] == ["src/app.js"]
    assert out["skipped"] == [
        {"path": name, "reason": "env-file"} for name in sorted(ENV_FILES)
    ]
    assert not [name for name in opened if os.path.basename(name).startswith(".env")]


def test_a_gitattributes_symlinked_to_an_env_file_is_not_read(
    tmp_path: Path, opened: List[str]
) -> None:
    root = _prepare(
        tmp_path / "r", {".env": "* linguist-generated\n", "src/app.js": "a\n"}, "walk"
    )
    try:
        os.symlink(".env", str(root / ".gitattributes"))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symlinks here: {type(exc).__name__}")
    opened.clear()
    out = assess_files.list_files(root)
    assert out["files"] == ["src/app.js"]
    assert not [name for name in opened if os.path.basename(name).startswith(".env")]


@pytest.mark.parametrize(
    "path, expected",
    [
        (".env", True),
        ("a/.envrc", True),
        (".environment.json", True),
        ("env.js", False),
        (".en", False),
        ("src/.env/app.js", True),
        (".ENV", True),
        ("a/.Env.local", True),
        (".envs/.production/.django", True),
        ("src/environment.ts", False),
    ],
)
def test_an_env_file_is_one_with_a_part_starting_with_dot_env_in_any_case(
    path: str, expected: bool
) -> None:
    assert assess_files.is_env_file(path) is expected


def test_a_file_over_2_mb_is_too_large_and_not_read(
    tmp_path: Path, mode: str, opened: List[str]
) -> None:
    root = _prepare(
        tmp_path / "r",
        {"data/huge.json": b"a" * (2 * MB + 1), "data/limit.json": b"a" * (2 * MB)},
        mode,
    )
    opened.clear()
    out = assess_files.list_files(root)
    assert out["skipped"] == [{"path": "data/huge.json", "reason": "too-large"}]
    assert "data/limit.json" in out["files"]
    assert "data/huge.json" not in out["files"]
    assert not [n for n in opened if n.endswith("huge.json")]


def test_files_that_do_not_decode_as_utf8_stay_in_scope(
    tmp_path: Path, mode: str
) -> None:
    out = _listing(
        tmp_path / "r",
        {
            "locale/fr.po": (
                b'msgid ""\nmsgstr ""\n"Content-Type: text/plain; '
                b'charset=ISO-8859-1\\n"\n\nmsgid "a"\nmsgstr "caf\xe9"\n'
            ),
            "ios/fr.lproj/Localizable.strings": (
                '"a" = "caf\u00e9";\n'.encode("utf-16")
            ),
            "assets/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe",
            "data/bad.json": b'{"a": "\xff\xfe"}',
        },
        mode,
    )
    assert out["skipped"] == []
    assert out["generated_excluded"] == []
    assert out["files"] == [
        "assets/logo.png",
        "data/bad.json",
        "ios/fr.lproj/Localizable.strings",
        "locale/fr.po",
    ]
    assert assess_files.code_files(out["files"]) == []


def test_a_file_with_a_byte_order_mark_and_crlf_endings_is_listed(
    tmp_path: Path, mode: str
) -> None:
    out = _listing(
        tmp_path / "r",
        {"a.json": b'\xef\xbb\xbf{"a": "b"}\r\n', "b.py": b"x = 1\r\n"},
        mode,
    )
    assert out["files"] == ["a.json", "b.py"]


def test_a_name_that_is_not_utf8_is_an_unsafe_path_in_the_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Linux hands such names back with surrogate escapes; a fake walk does the same.
    root = write_files(tmp_path / "plain", {"a.json": "{}\n", "caf\u00e9.json": "{}\n"})
    base = str(root)
    bad = "caf\udce9"

    def walk(top: Any, *args: Any, **kwargs: Any) -> Any:
        assert os.fspath(top) == base
        yield base, [bad, "build"], ["a.json", "b\udcff.json", "caf\u00e9.json"]
        yield os.path.join(base, bad), ["dist"], ["c.json"]

    monkeypatch.setattr(os, "walk", walk)
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert out["files"] == ["a.json", "caf\u00e9.json"]
    assert out["generated_excluded"] == [
        {"path": "build/", "reason": "build-dir", "folder": True}
    ]
    assert out["skipped"] == [
        {"path": "b\ufffd.json", "reason": "unsafe-path"},
        {"path": "caf\ufffd/c.json", "reason": "unsafe-path"},
        {"path": "caf\ufffd/dist/", "reason": "unsafe-path", "folder": True},
    ]


def test_a_name_that_is_not_utf8_is_an_unsafe_path_in_git_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_files(tmp_path / "repo", {"a.json": "{}\n", "caf\u00e9.json": "{}\n"})
    (root / ".git").mkdir()
    monkeypatch.setattr(assess_files, "_find_git", lambda *a, **k: "/usr/bin/git")
    listing = "a.json\0b\xff.json\0caf\xe9/c.json\0".encode("latin-1")
    listing += "caf\u00e9.json\0".encode("utf-8")

    def run(*args: Any, **kwargs: Any) -> Any:
        return subprocess.CompletedProcess(args[0], 0, listing, b"")

    monkeypatch.setattr(subprocess, "run", run)
    out = assess_files.list_files(root)
    assert out["mode"] == "git"
    assert out["files"] == ["a.json", "caf\u00e9.json"]
    assert out["skipped"] == [
        {"path": "b\ufffd.json", "reason": "unsafe-path"},
        {"path": "caf\ufffd/c.json", "reason": "unsafe-path"},
    ]


def test_a_file_name_that_is_not_utf8_on_disk_is_an_unsafe_path(
    tmp_path: Path, mode: str
) -> None:
    root = write_files(tmp_path / "r", {"a.json": "{}\n"})
    name = b"caf\xe9.json"
    try:
        with open(os.path.join(os.fsencode(root), name), "wb") as handle:
            handle.write(b"{}\n")
    except (OSError, ValueError):
        pytest.skip("this file system refuses names that are not UTF-8")
    if name not in os.listdir(os.fsencode(root)):
        pytest.skip("this file system rewrites names that are not UTF-8")
    if mode == "git":
        init_repo(root)
    out = assess_files.list_files(root)
    assert out["mode"] == mode
    assert out["files"] == ["a.json"]
    assert out["skipped"] == [{"path": "caf\ufffd.json", "reason": "unsafe-path"}]


def test_a_symlink_is_skipped_and_never_followed(tmp_path: Path, mode: str) -> None:
    root = write_files(tmp_path / "r", {"real/a.json": "{}\n", "src/app.js": "a\n"})
    try:
        os.symlink("real", root / "linked", target_is_directory=True)
        os.symlink("src/app.js", root / "alias.js")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    if mode == "git":
        init_repo(root)
    out = assess_files.list_files(root)
    assert out["mode"] == mode
    assert out["files"] == ["real/a.json", "src/app.js"]
    assert _entries(out, "skipped").keys() == {"linked", "alias.js"}
    assert {item["reason"] for item in out["skipped"]} == {"symlink"}


def test_a_file_that_git_lists_but_is_gone_is_dropped(tmp_path: Path) -> None:
    if not git_available():
        pytest.skip("git is not installed")
    root = init_repo(tmp_path / "r", {"a.js": "a\n", "b.js": "b\n"}, commit=True)
    (root / "b.js").unlink()
    out = assess_files.list_files(root)
    assert out["mode"] == "git"
    assert out["files"] == ["a.js"]
    assert out["skipped"] == []


def test_an_unreadable_folder_is_one_skipped_folder_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_files(
        tmp_path / "plain", {"locked/a.json": "{}\n", "ok/b.json": "{}\n"}
    )
    real_scandir = os.scandir

    def scandir(path: Any = ".") -> Any:
        if os.path.basename(os.fspath(path)) == "locked":
            raise PermissionError(13, "denied", os.fspath(path))
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    out = assess_files.list_files(root)
    assert out["files"] == ["ok/b.json"]
    assert out["skipped"] == [
        {"path": "locked/", "reason": "unreadable", "folder": True}
    ]


# code files


def test_code_files_are_picked_by_extension_and_tests_are_left_out() -> None:
    files = [
        "src/app.js",
        "src/App.TSX",
        "src/view.vue",
        "src/page.html",
        "src/tpl.j2",
        "src/main.py",
        "Sources/Main.swift",
        "src/data.json",
        "src/style.css",
        "src/README.md",
        "src/app.test.js",
        "src/app.spec.ts",
        "src/test_models.py",
        "src/models_test.py",
        "tests/helper.py",
        "src/__tests__/a.js",
        "src/e2e/login.ts",
        "src/fixtures/page.html",
        "src/__mocks__/m.js",
        "spec/foo.rb",
        "src/test/Foo.java",
        "src/latest.js",
    ]
    assert assess_files.code_files(files) == [
        "src/app.js",
        "src/App.TSX",
        "src/view.vue",
        "src/page.html",
        "src/tpl.j2",
        "src/main.py",
        "Sources/Main.swift",
        "src/latest.js",
    ]
    assert assess_files.code_files(files, "Sources") == ["Sources/Main.swift"]


def test_every_listed_code_extension_is_a_code_file() -> None:
    extensions = (
        ".js .jsx .mjs .cjs .ts .tsx .vue .svelte .html .htm .py .kt .java .swift "
        ".m .mm .dart .rb .php .erb .jinja .jinja2 .j2 .hbs"
    ).split()
    names = [f"src/f{ext}" for ext in extensions]
    assert assess_files.code_files(names) == names


def test_android_resource_files_hold_layout_menu_navigation_and_manifest() -> None:
    files = [
        "app/src/main/AndroidManifest.xml",
        "app/src/main/res/layout/main.xml",
        "app/src/main/res/layout-land/main.xml",
        "app/src/main/res/menu/m.xml",
        "app/src/main/res/menu-v21/m.xml",
        "app/src/main/res/navigation/nav.xml",
        "app/src/main/res/values/strings.xml",
        "app/src/main/res/values-fr/strings.xml",
        "app/src/main/res/drawable/d.xml",
        "app/src/test/res/layout/t.xml",
        "app/src/main/java/x/Foo.java",
        "other/src/main/res/layout/o.xml",
    ]
    assert assess_files.android_resource_files(files, "app") == [
        "app/src/main/AndroidManifest.xml",
        "app/src/main/res/layout/main.xml",
        "app/src/main/res/layout-land/main.xml",
        "app/src/main/res/menu/m.xml",
        "app/src/main/res/menu-v21/m.xml",
        "app/src/main/res/navigation/nav.xml",
    ]
    assert len(assess_files.android_resource_files(files, ".")) == 7
    assert not [p for p in assess_files.code_files(files) if p.endswith(".xml")]


# finding git


def _program(folder: Path, name: str, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _path_of(*entries: Any) -> str:
    return os.pathsep.join(str(entry) for entry in entries)


def test_git_is_found_in_an_absolute_entry_outside_the_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    real = _program(tmp_path / "bin", "git")
    found = assess_files._find_git(str(repo), _path_of(tmp_path / "bin"), ["git"])
    assert found is not None and os.path.isabs(found)
    assert os.path.realpath(found) == os.path.realpath(real)


def test_relative_empty_and_dot_entries_are_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    cwd = tmp_path / "cwd"
    _program(cwd, "git")
    _program(cwd / "rel", "git")
    monkeypatch.chdir(cwd)
    path = _path_of("", ".", "rel", os.curdir + os.sep + "rel")
    assert assess_files._find_git(str(repo), path, ["git"]) is None


def test_an_entry_inside_the_repo_is_skipped(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _program(repo / "tools", "git")
    _program(repo, "git")
    assert (
        assess_files._find_git(str(repo), _path_of(repo, repo / "tools"), ["git"])
        is None
    )
    outside = _program(tmp_path / "bin", "git")
    found = assess_files._find_git(
        str(repo), _path_of(repo, repo / "tools", tmp_path / "bin"), ["git"]
    )
    assert found is not None
    assert os.path.realpath(found) == os.path.realpath(outside)


def test_an_entry_that_is_a_symlink_into_the_repo_is_skipped(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _program(repo / "tools", "git")
    link = tmp_path / "link"
    try:
        os.symlink(repo / "tools", link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    assert assess_files._find_git(str(repo), _path_of(link), ["git"]) is None


def test_a_program_that_is_a_symlink_into_the_repo_is_skipped(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    planted = _program(repo, "git")
    (tmp_path / "bin").mkdir()
    try:
        os.symlink(planted, tmp_path / "bin" / "git")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    assert (
        assess_files._find_git(str(repo), _path_of(tmp_path / "bin"), ["git"]) is None
    )


@pytest.mark.skipif(os.name == "nt", reason="needs the POSIX executable bit")
def test_a_file_without_the_executable_bit_is_not_git(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "git").write_text("x", encoding="utf-8")
    (tmp_path / "bin" / "git").chmod(0o644)
    assert (
        assess_files._find_git(str(repo), _path_of(tmp_path / "bin"), ["git"]) is None
    )


def test_the_candidate_names_follow_the_platform() -> None:
    assert assess_files._git_names("posix") == ["git"]
    assert assess_files._git_names("nt", ".COM;.EXE;.BAT;.CMD") == [
        "git.exe",
        "git.cmd",
    ]
    assert assess_files._git_names("nt", ".EXE") == ["git.exe"]
    assert assess_files._git_names("nt", ".BAT;.VBS") == []


@pytest.mark.skipif(os.name == "nt", reason="the planted program is a POSIX script")
def test_a_git_planted_in_the_repo_or_the_cwd_never_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ran"
    body = f"#!/bin/sh\ntouch '{marker}'\nexit 0\n"
    repo = write_files(tmp_path / "repo", TREE)
    (repo / ".git").mkdir()
    cwd = tmp_path / "cwd"
    for folder in (repo, cwd):
        _program(folder, "git", body)
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("PATH", _path_of("", ".", repo, cwd, "relative"))
    spy: List[Any] = []
    real_run = subprocess.run

    def spy_run(*args: Any, **kwargs: Any) -> Any:
        spy.append(args)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy_run)
    out = assess_files.list_files(repo)
    assert out["mode"] == "walk"
    assert spy == []
    assert not marker.exists()


def _in_git_lookup() -> bool:
    frame: Any = sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_name == "_find_git":
            return True
        frame = frame.f_back
    return False


def _failing_realpath(monkeypatch: pytest.MonkeyPatch, broken: Any) -> List[str]:
    """Make `os.path.realpath` raise, inside the git lookup only, for `broken` paths."""
    real = os.path.realpath
    seen: List[str] = []

    def fake(path: Any, *args: Any, **kwargs: Any) -> str:
        text = os.fspath(path)
        if broken(text) and _in_git_lookup():
            seen.append(text)
            raise OSError("cannot resolve " + text)
        return str(real(path, *args, **kwargs))

    monkeypatch.setattr(os.path, "realpath", fake)
    return seen


def test_an_entry_that_cannot_be_resolved_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    bad = tmp_path / "bad"
    good = tmp_path / "good"
    _program(bad, "git")
    real = _program(good, "git")
    seen = _failing_realpath(
        monkeypatch, lambda p: os.path.normcase(p) == os.path.normcase(str(bad))
    )
    found = assess_files._find_git(str(repo), _path_of(bad, good), ["git"])
    assert seen
    assert found is not None
    assert os.path.dirname(found) == str(good)
    assert os.path.realpath(found) == os.path.realpath(real)


def test_a_program_that_cannot_be_resolved_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    bad = tmp_path / "bad"
    good = tmp_path / "good"
    _program(bad, "git")
    _program(good, "git")
    seen = _failing_realpath(
        monkeypatch,
        lambda p: os.path.normcase(os.path.dirname(p)) == os.path.normcase(str(bad)),
    )
    found = assess_files._find_git(str(repo), _path_of(bad, good), ["git"])
    assert seen
    assert found is not None and os.path.dirname(found) == str(good)


def test_the_walk_takes_over_when_no_entry_can_be_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_files(tmp_path / "repo", TREE)
    (root / ".git").mkdir()
    first = tmp_path / "one"
    second = tmp_path / "two"
    _program(first, "git")
    _program(second, "git")
    monkeypatch.setenv("PATH", _path_of(first, second))
    monkeypatch.setattr(assess_files, "_git_names", lambda *a, **k: ["git"])
    _failing_realpath(monkeypatch, lambda p: p != str(root))
    spy: List[Any] = []
    real_run = subprocess.run

    def spy_run(*args: Any, **kwargs: Any) -> Any:
        spy.append(args)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy_run)
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert "src/app.js" in out["files"]
    assert spy == []


def test_the_walk_takes_over_when_the_repo_root_cannot_be_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = write_files(tmp_path / "repo", TREE)
    (root / ".git").mkdir()
    _program(tmp_path / "bin", "git")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(assess_files, "_git_names", lambda *a, **k: ["git"])
    _failing_realpath(
        monkeypatch, lambda p: os.path.normcase(p) == os.path.normcase(str(root))
    )
    spy: List[Any] = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: spy.append(a))
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert "src/app.js" in out["files"]
    assert spy == []


def test_an_unknown_current_folder_does_not_break_the_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    write_files(root, TREE)
    (root / ".git").mkdir()
    nowhere = tmp_path / "empty-bin"
    nowhere.mkdir()
    monkeypatch.setenv("PATH", str(nowhere))

    fired = _unreadable_current_folder(monkeypatch)
    out = assess_files.list_files(root)
    assert out["mode"] == "walk"
    assert "src/app.js" in out["files"]
    assert fired == [1]


def _unreadable_current_folder(monkeypatch: pytest.MonkeyPatch) -> List[int]:
    """Make `os.getcwd` raise, but only when `_current_folder` asks for it.

    The stub finds its caller by the function name `_current_folder`, so renaming
    that function breaks it. The returned list gets one item each time it fires.
    """
    real = os.getcwd
    fired: List[int] = []

    def fake() -> str:
        frame: Any = sys._getframe(1)
        if frame.f_code.co_name == "_current_folder":
            fired.append(1)
            raise FileNotFoundError("the current folder was deleted")
        return real()

    monkeypatch.setattr(os, "getcwd", fake)
    return fired


def test_the_current_folder_is_none_when_it_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert assess_files._current_folder() == os.getcwd()
    _unreadable_current_folder(monkeypatch)
    assert assess_files._current_folder() is None
