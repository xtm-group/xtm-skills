"""Unit tests for the git reader: remotes, host status, default branch, branches, last fetch.

The `.git` contents are written by hand as bytes, so these tests do not need
git installed; one test at the end builds a real repo when git is there.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

import assess_gitinfo
import pytest
from assess_helpers import git_available, init_repo, run_git, write_files

SHA = "0123456789abcdef0123456789abcdef01234567"
SHA2 = "89abcdef0123456789abcdef0123456789abcdef"
EXAMPLE = "https://git.example.test/org/repo.git"


def make_git(
    root: Path,
    *,
    config: str = "",
    head: str = "ref: refs/heads/main\n",
    loose: Optional[Mapping[str, str]] = None,
    packed: Optional[List[str]] = None,
    fetch_head: Optional[float] = None,
) -> Path:
    """Write a `.git` folder under `root` with the given parts; return `root`."""
    files: Dict[str, str] = {".git/config": config, ".git/HEAD": head}
    for name, content in (loose or {}).items():
        files[f".git/{name}"] = content
    if packed is not None:
        files[".git/packed-refs"] = (
            "# pack-refs with: peeled fully-peeled sorted\n"
            + "".join(f"{SHA} {ref}\n" for ref in packed)
        )
    if fetch_head is not None:
        files[".git/FETCH_HEAD"] = f"{SHA}\t\tbranch 'main' of {EXAMPLE}\n"
    write_files(root, files)
    if fetch_head is not None:
        os.utime(root / ".git" / "FETCH_HEAD", (fetch_head, fetch_head))
    return root


def remote_config(**remotes: str) -> str:
    return "".join(f'[remote "{n}"]\n\turl = {u}\n' for n, u in remotes.items())


def info(root: Path, **kwargs: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = assess_gitinfo.read_git(root, **kwargs)
    return out


# --- URL forms ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://github.com/org/repo.git", "github.com"),
        ("http://git.example.test/org/repo", "git.example.test"),
        ("https://user:token@github.com/org/repo.git", "github.com"),
        ("https://token@gitlab.com:8443/org/repo", "gitlab.com"),
        ("HTTPS://GitHub.COM/org/repo", "github.com"),
        ("https://github.com./org/repo", "github.com"),
        ("ssh://git@bitbucket.org/org/repo.git", "bitbucket.org"),
        ("ssh://git@bitbucket.org:22/org/repo.git", "bitbucket.org"),
        ("git+ssh://git@git.example.test/org/repo.git", "git.example.test"),
        ("git@github.com:org/repo.git", "github.com"),
        ("github.com:org/repo", "github.com"),
        ("user:secret@git.example.test:org/repo.git", "git.example.test"),
        ("git://github.com/org/repo", "github.com"),
        ("ssh://git@[2001:db8::1]:22/org/repo.git", "2001:db8::1"),
        ("https://org@dev.azure.com/org/proj/_git/repo", "dev.azure.com"),
        ("git@ssh.dev.azure.com:v3/org/proj/repo", "ssh.dev.azure.com"),
        ("org@vs-ssh.visualstudio.com:v3/org/proj/repo", "vs-ssh.visualstudio.com"),
        ("https://org.visualstudio.com/proj/_git/repo", "org.visualstudio.com"),
    ],
)
def test_parse_host_url_forms(url: str, host: str) -> None:
    assert assess_gitinfo.parse_host(url) == host


@pytest.mark.parametrize(
    "url",
    [
        "file:///srv/repo.git",
        "FILE:///srv/repo.git",
        "/srv/repo.git",
        "../sibling/repo",
        "repo.git",
        "C:\\repos\\project",
        "C:/repos/project",
        "",
        "   ",
        "https://",
        "https:///org/repo",
        "ssh://git@host:notaport/x",
        "https://user:pa/ss@git.example.test/org/repo",
    ],
)
def test_parse_host_gives_none_without_a_host(url: str) -> None:
    assert assess_gitinfo.parse_host(url) is None


# --- host status -------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "service"),
    [
        ("github.com", "GitHub"),
        ("gitlab.com", "GitLab"),
        ("bitbucket.org", "Bitbucket"),
        ("dev.azure.com", "Azure DevOps"),
        ("ssh.dev.azure.com", "Azure DevOps"),
        ("vs-ssh.visualstudio.com", "Azure DevOps"),
        ("org.visualstudio.com", "Azure DevOps"),
        ("a.b.visualstudio.com", "Azure DevOps"),
    ],
)
def test_supported_hosts(host: str, service: str) -> None:
    assert assess_gitinfo.host_info(host) == {
        "host_status": "supported",
        "service": service,
        "supported": True,
    }


@pytest.mark.parametrize(
    "host", ["codeberg.org", "gitea.com", "git.sr.ht", "sourceforge.net"]
)
def test_listed_public_hosts_are_unsupported(host: str) -> None:
    assert assess_gitinfo.host_info(host) == {
        "host_status": "unsupported",
        "service": None,
        "supported": False,
    }


@pytest.mark.parametrize(
    "host",
    [
        "git.example.com",
        "git.example.test",
        "github.example.test",
        "github.com.example.test",
        "notgithub.com",
        "visualstudio.com",
        "2001:db8::1",
    ],
)
def test_any_other_host_is_unknown(host: str) -> None:
    assert assess_gitinfo.host_info(host) == {
        "host_status": "unknown",
        "service": None,
        "supported": None,
    }


def test_no_host_is_unsupported_and_never_asked() -> None:
    assert assess_gitinfo.host_info(None) == {
        "host_status": "unsupported",
        "service": None,
        "supported": False,
    }


def test_remote_entries_carry_host_status(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(
            origin="git@github.com:org/repo.git", other="file:///srv/repo.git"
        ),
    )
    out = info(tmp_path)
    assert out["remotes"] == [
        {
            "name": "origin",
            "url_host": "github.com",
            "service": "GitHub",
            "host_status": "supported",
            "supported": True,
        },
        {
            "name": "other",
            "url_host": None,
            "service": None,
            "host_status": "unsupported",
            "supported": False,
        },
    ]
    assert out["git"] is True
    assert out["remote"] == "origin"
    assert out["flags"] == []


def test_unknown_host_sets_its_flag(tmp_path: Path) -> None:
    make_git(tmp_path, config=remote_config(origin="https://git.example.com/o/r.git"))
    out = info(tmp_path)
    assert out["remotes"][0]["host_status"] == "unknown"
    assert out["remotes"][0]["supported"] is None
    assert out["remotes"][0]["service"] is None
    assert out["flags"] == ["remote-unknown-host"]


def test_listed_unsupported_host_sets_its_flag(tmp_path: Path) -> None:
    make_git(tmp_path, config=remote_config(origin="https://codeberg.org/o/r.git"))
    assert info(tmp_path)["flags"] == ["remote-unsupported-host"]


def test_file_remote_has_no_host(tmp_path: Path) -> None:
    make_git(tmp_path, config=remote_config(origin="file:///srv/repo.git"))
    out = info(tmp_path)
    assert out["remotes"][0]["url_host"] is None
    assert out["flags"] == ["remote-unsupported-host"]


# --- no git, no remote, which remote -----------------------------------------


def test_no_git_folder(tmp_path: Path) -> None:
    write_files(tmp_path, {"a.txt": "x"})
    out = info(tmp_path)
    assert out["git"] is False
    assert out["remotes"] == []
    assert out["remote"] is None
    assert out["default_branch"] is None
    assert out["head"] is None
    assert out["gitapp_branches"] == {"as_of": None, "branches": []}
    assert out["flags"] == ["no-git"]


def test_missing_folder_does_not_crash(tmp_path: Path) -> None:
    out = info(tmp_path / "missing")
    assert out["git"] is False
    assert out["flags"] == ["no-git"]


def test_no_remote(tmp_path: Path) -> None:
    make_git(
        tmp_path, config='[core]\n\tbare = false\n[branch "main"]\n\tremote = origin\n'
    )
    out = info(tmp_path)
    assert out["git"] is True
    assert out["remotes"] == []
    assert out["remote"] is None
    assert out["default_branch"] is None
    assert out["flags"] == ["no-remote"]


def test_origin_is_preferred(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(
            upstream="https://github.com/a/b.git",
            origin="https://git.example.test/o/r.git",
        ),
    )
    out = info(tmp_path)
    assert out["remote"] == "origin"
    assert [r["name"] for r in out["remotes"]] == ["upstream", "origin"]
    assert out["flags"] == ["remote-unknown-host"]


def test_the_only_remote_is_used(tmp_path: Path) -> None:
    make_git(tmp_path, config=remote_config(fork="https://gitlab.com/a/b.git"))
    assert info(tmp_path)["remote"] == "fork"


def test_several_remotes_without_origin_prefer_supported_then_unknown(
    tmp_path: Path,
) -> None:
    make_git(
        tmp_path,
        config=remote_config(
            a="https://codeberg.org/a/b.git",
            b="https://git.example.test/a/b.git",
            c="https://github.com/a/b.git",
            d="https://gitlab.com/a/b.git",
        ),
    )
    assert info(tmp_path)["remote"] == "c"

    one = tmp_path / "one"
    make_git(
        one,
        config=remote_config(
            a="https://codeberg.org/a/b.git",
            b="https://git.example.test/a/b.git",
            c="https://git.example.test/a/c.git",
        ),
    )
    assert info(one)["remote"] == "b"

    last = tmp_path / "last"
    make_git(
        last,
        config=remote_config(a="file:///srv/a.git", b="https://codeberg.org/a/b.git"),
    )
    assert info(last)["remote"] == "a"


# --- config syntax -----------------------------------------------------------


def test_config_syntax_quirks(tmp_path: Path) -> None:
    config = (
        "# a comment\n"
        "; another\n"
        "[core]\n"
        "\tbare\n"
        "\trepositoryformatversion = 0\n"
        "[include]\n\tpath = ../other.config\n"
        '  [Remote "origin"]\n'
        "\tFETCH = +refs/heads/*:refs/remotes/origin/*\n"
        "\tURL = https://github.com/org/repo.git # trailing comment\n"
        "\turl = https://gitlab.com/ignored/second.git\n"
        '[remote "mirror"]\n'
        '\turl = "https://bitbucket.org/org/repo.git"\n'
        '[remote "origin"]\n'
        "\tpushurl = https://codeberg.org/never/used.git\n"
        '[branch "main"]\n'
        "\turl = https://codeberg.org/not/a/remote.git\n"
        '[remote "nourl"]\n'
        "\tfetch = x\n"
        '[remote "multi"] url = https://github.com/same/line.git\n'
    )
    make_git(tmp_path, config=config)
    out = info(tmp_path)
    names = {r["name"]: r["url_host"] for r in out["remotes"]}
    assert names == {
        "origin": "github.com",
        "mirror": "bitbucket.org",
        "nourl": None,
        "multi": "github.com",
    }
    assert [r["name"] for r in out["remotes"]] == ["origin", "mirror", "nourl", "multi"]


def test_config_with_crlf_bom_and_continuation(tmp_path: Path) -> None:
    text = '[remote "origin"]\r\n\turl = https://github.com/o/\\\r\nr.git\r\n'
    write_files(tmp_path, {".git/HEAD": "ref: refs/heads/main\n"})
    (tmp_path / ".git" / "config").write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    out = info(tmp_path)
    assert out["remotes"][0]["url_host"] == "github.com"


def test_config_that_is_not_text_does_not_crash(tmp_path: Path) -> None:
    make_git(tmp_path)
    (tmp_path / ".git" / "config").write_bytes(b'\x00\xff\xfe[remote\n"\n[[[\n')
    out = info(tmp_path)
    assert out["git"] is True
    assert out["remotes"] == []


def test_config_include_is_not_followed(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {"extra.config": remote_config(hidden="https://github.com/a/b.git")},
    )
    make_git(
        tmp_path,
        config=f"[include]\n\tpath = {tmp_path / 'extra.config'}\n",
    )
    assert info(tmp_path)["remotes"] == []


# --- credentials never reach the output --------------------------------------


def test_userinfo_never_reaches_the_output(tmp_path: Path) -> None:
    secret = "s3cretT0ken"
    make_git(
        tmp_path,
        config=remote_config(
            origin=f"https://deploy:{secret}@git.example.test/org/repo.git",
            other=f"https://{secret}@github.com/org/repo.git",
            third=f"https://deploy:{secret}/x@git.example.test/org/repo.git",
            fourth=f"deploy:{secret}@gitlab.com:org/repo.git",
        ),
        loose={"refs/remotes/origin/translations_a": SHA + "\n"},
    )
    out = info(tmp_path, gitapp_found=True)
    text = json.dumps(out)
    assert secret not in text
    assert "deploy" not in text
    assert [r["url_host"] for r in out["remotes"]] == [
        "git.example.test",
        "github.com",
        None,
        "gitlab.com",
    ]
    assert not any("url" in r for r in out["remotes"])


# --- .git as a file, worktrees, submodules -----------------------------------


def test_git_file_with_relative_pointer(tmp_path: Path) -> None:
    gitdir = tmp_path / "modules" / "sub"
    write_files(
        gitdir,
        {
            "config": remote_config(origin="https://github.com/o/r.git"),
            "HEAD": "ref: refs/heads/main\n",
            "refs/remotes/origin/HEAD": "ref: refs/remotes/origin/trunk\n",
        },
    )
    sub = tmp_path / "work" / "sub"
    write_files(sub, {".git": "gitdir: ../../modules/sub\n"})
    out = info(sub)
    assert out["git"] is True
    assert out["remotes"][0]["url_host"] == "github.com"
    assert out["default_branch"] == "trunk"


def test_worktree_pointer_uses_the_common_folder(tmp_path: Path) -> None:
    main = make_git(
        tmp_path / "main",
        config=remote_config(origin="https://gitlab.com/o/r.git"),
        loose={
            "refs/remotes/origin/HEAD": "ref: refs/remotes/origin/develop\n",
            "refs/remotes/origin/translations_x": SHA + "\n",
            "refs/heads/main": SHA + "\n",
        },
        fetch_head=1_760_000_000,
    )
    wt_git = main / ".git" / "worktrees" / "feature"
    write_files(
        wt_git,
        {"HEAD": "ref: refs/heads/feature\n", "commondir": "../..\n", "gitdir": "x\n"},
    )
    (wt_git / "refs" / "heads").mkdir(parents=True)
    (wt_git / "refs" / "heads" / "feature").write_bytes((SHA2 + "\n").encode())
    wt = tmp_path / "wt"
    write_files(wt, {".git": f"gitdir: {wt_git}\n"})
    out = info(wt, gitapp_found=True)
    assert out["git"] is True
    assert out["remote"] == "origin"
    assert out["default_branch"] == "develop"
    assert out["head"] == SHA2
    assert out["gitapp_branches"]["branches"] == [
        {"remote": "origin", "name": "translations_x"}
    ]
    assert out["gitapp_branches"]["as_of"] == "2025-10-09T08:53:20Z"


def test_dangling_git_file_does_not_crash(tmp_path: Path) -> None:
    write_files(tmp_path, {".git": "gitdir: ../nowhere\n"})
    out = info(tmp_path)
    assert out["git"] is False
    assert out["flags"] == ["no-git"]
    garbage = tmp_path / "g"
    write_files(garbage, {".git": "not a pointer\n"})
    assert info(garbage)["git"] is False


def test_bare_folder_does_not_crash(tmp_path: Path) -> None:
    write_files(
        tmp_path,
        {
            "HEAD": "ref: refs/heads/main\n",
            "config": remote_config(origin="https://github.com/o/r.git"),
            "refs/heads/main": SHA + "\n",
        },
    )
    assert info(tmp_path)["git"] is False


def test_git_folder_without_config_or_head(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    out = info(tmp_path)
    assert out["git"] is True
    assert out["remotes"] == []
    assert out["head"] is None
    assert out["flags"] == ["no-remote"]


# --- HEAD --------------------------------------------------------------------


def test_head_from_loose_packed_and_detached(tmp_path: Path) -> None:
    loose = make_git(tmp_path / "a", loose={"refs/heads/main": SHA2 + "\n"})
    assert info(loose)["head"] == SHA2
    packed = make_git(tmp_path / "b", packed=["refs/heads/main"])
    assert info(packed)["head"] == SHA
    detached = make_git(tmp_path / "c", head=SHA2 + "\n")
    assert info(detached)["head"] == SHA2
    unborn = make_git(tmp_path / "d")
    assert info(unborn)["head"] is None
    odd = make_git(tmp_path / "e", head="ref: ../../../etc/passwd\n")
    assert info(odd)["head"] is None


# --- default branch ----------------------------------------------------------


def test_default_branch_from_loose_remote_head(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={"refs/remotes/origin/HEAD": "ref: refs/remotes/origin/main\n"},
    )
    assert info(tmp_path)["default_branch"] == "main"


def test_default_branch_with_slashes_and_when_the_branch_is_only_packed(
    tmp_path: Path,
) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={"refs/remotes/origin/HEAD": "ref: refs/remotes/origin/release/2\n"},
        packed=["refs/remotes/origin/release/2"],
    )
    assert info(tmp_path)["default_branch"] == "release/2"


def test_default_branch_follows_the_remote_used(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(
            origin="https://github.com/o/r.git", fork="https://github.com/me/r.git"
        ),
        loose={
            "refs/remotes/origin/HEAD": "ref: refs/remotes/origin/main\n",
            "refs/remotes/fork/HEAD": "ref: refs/remotes/fork/dev\n",
        },
    )
    assert info(tmp_path)["default_branch"] == "main"


@pytest.mark.parametrize(
    "content",
    [
        "",
        SHA + "\n",
        "ref: refs/heads/main\n",
        "ref: refs/remotes/fork/dev\n",
        "ref: refs/remotes/origin/\n",
        "ref: refs/remotes/origin/../../x\n",
    ],
)
def test_default_branch_is_null_when_unusable(tmp_path: Path, content: str) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={"refs/remotes/origin/HEAD": content},
    )
    assert info(tmp_path)["default_branch"] is None


def test_default_branch_is_null_without_the_remote_head(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={"refs/remotes/origin/main": SHA + "\n"},
    )
    assert info(tmp_path)["default_branch"] is None


# --- GitApp branches ---------------------------------------------------------

REMOTE_REFS = {
    "refs/remotes/origin/HEAD": "ref: refs/remotes/origin/main\n",
    "refs/remotes/origin/main": SHA + "\n",
    "refs/remotes/origin/feature/checkout": SHA + "\n",
    "refs/remotes/origin/translations_src-locales-en-json--main_fr": SHA + "\n",
    "refs/remotes/origin/translations_src-locales-en-json--main_de": SHA + "\n",
}


def test_translation_branches_are_listed_and_feature_is_not(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose=REMOTE_REFS,
    )
    out = info(tmp_path, gitapp_found=True)
    assert out["gitapp_branches"] == {
        "as_of": None,
        "branches": [
            {
                "remote": "origin",
                "name": "translations_src-locales-en-json--main_de",
            },
            {
                "remote": "origin",
                "name": "translations_src-locales-en-json--main_fr",
            },
        ],
    }


def test_nothing_is_listed_without_a_gitapp_config(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose=REMOTE_REFS,
    )
    assert info(tmp_path)["gitapp_branches"]["branches"] == []
    assert (
        info(tmp_path, gitapp_found=False, pr_branch_names=["x_<br_unique_id>"])[
            "gitapp_branches"
        ]["branches"]
        == []
    )


def test_empty_list_without_remote_tracking_branches(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={"refs/heads/translations_local": SHA + "\n"},
    )
    out = info(tmp_path, gitapp_found=True)
    assert out["gitapp_branches"] == {"as_of": None, "branches": []}


def test_pr_branch_name_pattern_with_unique_id(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={
            "refs/remotes/origin/l10n/0a1b2c3d4e-fr": SHA + "\n",
            "refs/remotes/origin/l10n/0A1B2C3D4E-fr": SHA + "\n",
            "refs/remotes/origin/l10n/0a1b2c3d4-fr": SHA + "\n",
            "refs/remotes/origin/l10n/0a1b2c3d4e5-fr": SHA + "\n",
            "refs/remotes/origin/l10nX/0a1b2c3d4e-fr": SHA + "\n",
            "refs/remotes/origin/l10n/0a1b2c3d4e-fr-extra": SHA + "\n",
            "refs/remotes/origin/feature/0a1b2c3d4e-fr": SHA + "\n",
            "refs/remotes/origin/translations_x": SHA + "\n",
        },
    )
    out = info(tmp_path, gitapp_found=True, pr_branch_names=["l10n/<br_unique_id>-fr"])
    assert [b["name"] for b in out["gitapp_branches"]["branches"]] == [
        "l10n/0a1b2c3d4e-fr",
        "translations_x",
    ]


def test_pr_branch_name_literal_parts_are_not_patterns(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={
            "refs/remotes/origin/a.b+c/0a1b2c3d4e": SHA + "\n",
            "refs/remotes/origin/aXb+c/0a1b2c3d4e": SHA + "\n",
            "refs/remotes/origin/exact-name": SHA + "\n",
            "refs/remotes/origin/exact-name-2": SHA + "\n",
        },
    )
    out = info(
        tmp_path,
        gitapp_found=True,
        pr_branch_names=["a.b+c/<br_unique_id>", "exact-name", ""],
    )
    assert [b["name"] for b in out["gitapp_branches"]["branches"]] == [
        "a.b+c/0a1b2c3d4e",
        "exact-name",
    ]


def test_packed_and_loose_refs_are_merged_without_duplicates(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={"refs/remotes/origin/translations_loose": SHA + "\n"},
        packed=[
            "refs/remotes/origin/translations_loose",
            "refs/remotes/origin/translations_packed",
            "refs/remotes/origin/HEAD",
            "refs/remotes/origin/feature/x",
            "refs/heads/translations_local",
            "refs/tags/translations_tag",
        ],
    )
    out = info(tmp_path, gitapp_found=True)
    assert [b["name"] for b in out["gitapp_branches"]["branches"]] == [
        "translations_loose",
        "translations_packed",
    ]


def test_branches_are_tagged_with_their_remote(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(
            origin="https://github.com/o/r.git", fork="https://github.com/me/r.git"
        ),
        loose={
            "refs/remotes/origin/translations_a": SHA + "\n",
            "refs/remotes/fork/translations_b": SHA + "\n",
            "refs/remotes/gone/translations_c": SHA + "\n",
            "refs/remotes/noslash": SHA + "\n",
        },
    )
    out = info(tmp_path, gitapp_found=True)
    assert out["gitapp_branches"]["branches"] == [
        {"remote": "fork", "name": "translations_b"},
        {"remote": "gone", "name": "translations_c"},
        {"remote": "origin", "name": "translations_a"},
    ]


def test_remote_name_with_a_slash(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(**{"team/main": "https://github.com/o/r.git"}),
        loose={"refs/remotes/team/main/translations_a": SHA + "\n"},
    )
    out = info(tmp_path, gitapp_found=True)
    assert out["gitapp_branches"]["branches"] == [
        {"remote": "team/main", "name": "translations_a"}
    ]


def test_lock_files_and_head_are_not_branches(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose={
            "refs/remotes/origin/translations_a.lock": SHA + "\n",
            "refs/remotes/origin/translations_b": SHA + "\n",
        },
    )
    out = info(tmp_path, gitapp_found=True, pr_branch_names=["HEAD"])
    assert [b["name"] for b in out["gitapp_branches"]["branches"]] == ["translations_b"]


# --- as_of -------------------------------------------------------------------


def test_as_of_comes_from_fetch_head(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        fetch_head=1_760_000_000,
    )
    assert info(tmp_path, gitapp_found=True)["gitapp_branches"]["as_of"] == (
        "2025-10-09T08:53:20Z"
    )


def test_as_of_is_null_without_fetch_head(tmp_path: Path) -> None:
    make_git(tmp_path, config=remote_config(origin="https://github.com/o/r.git"))
    assert info(tmp_path, gitapp_found=True)["gitapp_branches"]["as_of"] is None


def test_as_of_with_a_directory_named_fetch_head(tmp_path: Path) -> None:
    make_git(tmp_path)
    (tmp_path / ".git" / "FETCH_HEAD").mkdir()
    assert info(tmp_path)["gitapp_branches"]["as_of"] is None


# --- no process, no write ----------------------------------------------------


def test_no_subprocess_is_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a process was started")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "call", refuse)
    monkeypatch.setattr(subprocess, "check_output", refuse)
    monkeypatch.setattr(os, "system", refuse)
    monkeypatch.setattr(os, "popen", refuse)
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose=REMOTE_REFS,
        packed=["refs/remotes/origin/translations_p"],
        fetch_head=1_760_000_000,
    )
    out = info(tmp_path, gitapp_found=True)
    assert out["gitapp_branches"]["branches"]
    assert not hasattr(assess_gitinfo, "subprocess")


def test_the_repo_is_left_unchanged(tmp_path: Path) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose=REMOTE_REFS,
        packed=["refs/remotes/origin/translations_p"],
        fetch_head=1_760_000_000,
    )

    def snapshot() -> Dict[str, Any]:
        return {
            str(p.relative_to(tmp_path)): (p.stat().st_mtime, p.read_bytes())
            for p in sorted(tmp_path.rglob("*"))
            if p.is_file()
        }

    before = snapshot()
    info(tmp_path, gitapp_found=True)
    assert snapshot() == before


# --- a real repo ---------------------------------------------------------------


@pytest.mark.skipif(not git_available(), reason="git is not installed")
def test_real_repo_loose_packed_and_worktree(tmp_path: Path) -> None:
    repo = init_repo(
        tmp_path / "repo",
        {"a.txt": "x"},
        remotes={"origin": "https://github.com/org/repo.git"},
        refs=[
            "refs/remotes/origin/main",
            "refs/remotes/origin/translations_x_fr",
            "refs/remotes/origin/feature/y",
        ],
    )
    run_git(
        repo,
        "symbolic-ref",
        "refs/remotes/origin/HEAD",
        "refs/remotes/origin/main",
    )
    head = run_git(repo, "rev-parse", "HEAD").strip()

    loose = info(repo, gitapp_found=True)
    assert loose["remote"] == "origin"
    assert loose["default_branch"] == "main"
    assert loose["head"] == head
    assert [b["name"] for b in loose["gitapp_branches"]["branches"]] == [
        "translations_x_fr"
    ]

    run_git(repo, "pack-refs", "--all")
    packed = info(repo, gitapp_found=True)
    assert packed["default_branch"] == "main"
    assert packed["head"] == head
    assert packed["gitapp_branches"] == loose["gitapp_branches"]

    work = tmp_path / "work"
    run_git(repo, "worktree", "add", "-q", "-b", "other", str(work))
    tree = info(work, gitapp_found=True)
    assert tree["git"] is True
    assert tree["remote"] == "origin"
    assert tree["default_branch"] == "main"
    assert tree["gitapp_branches"] == loose["gitapp_branches"]


def test_a_branch_name_that_is_not_utf8_does_not_break_the_output(
    tmp_path: Path,
) -> None:
    make_git(
        tmp_path,
        config=remote_config(origin="https://github.com/o/r.git"),
        loose=REMOTE_REFS,
    )
    folder = tmp_path / ".git" / "refs" / "remotes" / "origin"
    try:
        (folder / os.fsdecode(b"translations_\xff")).write_text(SHA + "\n")
    except (OSError, UnicodeError):
        pytest.skip("the file system refuses a name that is not UTF-8")
    out = info(tmp_path, gitapp_found=True)
    names = [item["name"] for item in out["gitapp_branches"]["branches"]]
    assert "translations_�" in names
    json.dumps(out, ensure_ascii=False).encode("utf-8")


def test_a_surrogate_in_a_walked_ref_name_is_shown_as_a_replacement_character(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = str(tmp_path / ".git" / "refs" / "remotes")
    monkeypatch.setattr(
        os,
        "walk",
        lambda *a, **k: iter([(base + "/origin", [], ["translations_\udcff"])]),
    )
    assert assess_gitinfo._remote_branches(str(tmp_path / ".git")) == {
        "refs/remotes/origin/translations_�"
    }
