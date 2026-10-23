"""Unit tests for the handoff file store: location, write, read, paging, choices."""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import handoff_store
import pytest
from script_result import MAX_BYTES, _dumps

CHOICES_KEYS = {
    "apps",
    "framework",
    "locale_pattern",
    "source_language",
    "git_host",
    "setup_type",
    "keep_config",
}


def _app(app_id: str = "root", **extra: Any) -> Dict[str, Any]:
    app: Dict[str, Any] = {
        "id": app_id,
        "path": ".",
        "stacks": ["javascript"],
        "locale_files": [],
        "unmatched_locale_files": [],
        "code_files": [],
        "android_resource_files": [],
    }
    app.update(extra)
    return app


def _assessment(
    apps: Optional[List[Dict[str, Any]]] = None,
    remotes: Optional[List[Dict[str, Any]]] = None,
    **extra: Any,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "schema": 1,
        "created": "2026-10-15T10:00:00Z",
        "repo": {"root": "/fake/root", "git": True, "head": None},
        "remotes": remotes if remotes is not None else [],
        "default_branch": "main",
        "apps": apps if apps is not None else [_app()],
        "generated_excluded": [],
        "skipped": [],
        "setups": [],
        "other_platforms": [],
        "gitapp_branches": {"as_of": None, "branches": []},
        "fit": {},
        "flags": [],
    }
    data.update(extra)
    return data


def _remote(host: str, status: str = "unknown") -> Dict[str, Any]:
    return {
        "name": "origin",
        "url_host": host,
        "service": None,
        "host_status": status,
        "supported": None,
    }


def _repo(tmp_path: Path, name: str = "repo") -> str:
    path = tmp_path / name
    path.mkdir(exist_ok=True)
    return str(path)


# location


def test_location_is_stable_for_one_resolved_root(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    again = os.path.join(repo, "sub", "..")
    os.makedirs(os.path.join(repo, "sub"), exist_ok=True)
    assert handoff_store.location(repo)
    assert handoff_store.location(repo) == handoff_store.location(again)


def test_location_differs_between_roots(tmp_path: Path) -> None:
    one = handoff_store.location(_repo(tmp_path, "one"))
    two = handoff_store.location(_repo(tmp_path, "two"))
    assert one and two and one != two


def test_location_follows_a_symlinked_root(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    link = tmp_path / "link"
    try:
        os.symlink(repo, str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    assert handoff_store.location(str(link)) == handoff_store.location(repo)


def test_location_sits_under_the_system_temp_folder(tmp_path: Path) -> None:
    path = Path(handoff_store.location(_repo(tmp_path)))
    temp = Path(os.path.realpath(tempfile.gettempdir()))
    assert path.name == "assessment.json"
    base = "transifex-skills"
    if sys.platform != "win32":
        base += f"-{os.geteuid()}"
    assert path.parent.parent.name == base
    assert len(path.parent.name) == 16
    assert all(c in "0123456789abcdef" for c in path.parent.name)
    assert temp in Path(os.path.realpath(str(path))).parents


def test_location_names_the_base_folder_after_the_user_on_posix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1234, raising=False)
    path = Path(handoff_store.location(_repo(tmp_path)))
    assert path.parent.parent.name == "transifex-skills-1234"
    assert str(path.parent.parent.parent) == tempfile.gettempdir()


def test_location_gives_each_user_their_own_base_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    first = handoff_store.location(repo)
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    second = handoff_store.location(repo)
    assert first != second
    assert Path(first).name == Path(second).name == "assessment.json"


def test_location_keeps_the_plain_base_folder_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delattr(os, "geteuid", raising=False)
    path = Path(handoff_store.location(_repo(tmp_path)))
    assert path.parent.parent.name == "transifex-skills"
    assert str(path.parent.parent.parent) == tempfile.gettempdir()


def test_location_uses_the_handoff_dir_when_given(tmp_path: Path) -> None:
    out = tmp_path / "out"
    path = Path(handoff_store.location(_repo(tmp_path), str(out)))
    assert out in path.parents
    assert path.name == "assessment.json"


# write and read


def test_write_then_read_round_trips(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    data = _assessment()
    path = handoff_store.write(repo, data, out)
    assert path == handoff_store.location(repo, out)
    assert os.path.isfile(path)
    back = handoff_store.read(repo, out)
    assert back is not None
    assert back["apps"] == data["apps"]
    assert set(back["choices"]) == CHOICES_KEYS


def test_write_does_not_change_the_input(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    data = _assessment()
    before = copy.deepcopy(data)
    handoff_store.write(repo, data, out)
    assert data == before


def test_read_without_a_file_is_none(tmp_path: Path) -> None:
    assert handoff_store.read(_repo(tmp_path), str(tmp_path / "out")) is None


def test_read_of_a_damaged_or_unknown_schema_file_is_none(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    path = handoff_store.write(repo, _assessment(), out)
    Path(path).write_text("{not json", encoding="utf-8")
    assert handoff_store.read(repo, out) is None
    Path(path).write_text(json.dumps({"schema": 2}), encoding="utf-8")
    assert handoff_store.read(repo, out) is None
    Path(path).write_text("[1]", encoding="utf-8")
    assert handoff_store.read(repo, out) is None


def test_write_is_atomic_through_a_temp_file_in_the_same_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    calls: List[Any] = []
    real = os.replace

    def spy(src: Any, dst: Any) -> None:
        calls.append((str(src), str(dst)))
        real(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    path = handoff_store.write(repo, _assessment(), out)
    assert len(calls) == 1
    src, dst = calls[0]
    assert dst == path and src != dst
    assert os.path.dirname(src) == os.path.dirname(dst)
    assert os.listdir(os.path.dirname(path)) == ["assessment.json"]


def test_a_failed_write_keeps_the_old_file_and_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    path = handoff_store.write(repo, _assessment(created="first"), out)
    old = Path(path).read_bytes()

    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        handoff_store.write(repo, _assessment(created="second"), out)
    assert Path(path).read_bytes() == old
    assert os.listdir(os.path.dirname(path)) == ["assessment.json"]


def test_an_unwritable_handoff_folder_raises(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    with pytest.raises(OSError):
        handoff_store.write(_repo(tmp_path), _assessment(), str(blocker / "sub"))


posix_only = pytest.mark.skipif(
    os.name == "nt", reason="POSIX modes and ownership do not apply on Windows"
)


def _mode(path: Any) -> int:
    return os.stat(path).st_mode & 0o777


@posix_only
def test_a_new_folder_is_private_and_the_file_is_owner_only(tmp_path: Path) -> None:
    base = tmp_path / "handoff"
    path = handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    assert _mode(base) == 0o700
    assert _mode(os.path.dirname(path)) == 0o700
    assert _mode(path) == 0o600


@posix_only
def test_an_existing_private_folder_is_accepted(tmp_path: Path) -> None:
    base = tmp_path / "handoff"
    base.mkdir(mode=0o700)
    path = handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    assert handoff_store.write(_repo(tmp_path), _assessment(), str(base)) == path
    assert handoff_store.read(_repo(tmp_path), str(base)) is not None


@posix_only
def test_a_folder_readable_by_others_but_not_writable_is_accepted(
    tmp_path: Path,
) -> None:
    base = tmp_path / "handoff"
    base.mkdir()
    os.chmod(base, 0o755)
    path = handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    assert os.path.isfile(path)


def _id_folder(tmp_path: Path, base: Path) -> Path:
    return Path(os.path.dirname(handoff_store.location(_repo(tmp_path), str(base))))


def _make_symlink(link: Path, target: Path) -> None:
    target.mkdir()
    os.symlink(target, link)


def _make_foreign(link: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    link.mkdir(mode=0o700)
    if sys.platform != "win32":
        monkeypatch.setattr(handoff_store, "_owner_uid", lambda path: os.geteuid() + 1)


def _make_group_writable(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder.mkdir()
    os.chmod(folder, 0o770)


def _make_other_writable(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder.mkdir()
    os.chmod(folder, 0o707)


def _symlink_case(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _make_symlink(folder, folder.parent / (folder.name + "-target"))


REFUSALS = [
    pytest.param(_symlink_case, id="symlink"),
    pytest.param(_make_foreign, id="other-owner"),
    pytest.param(_make_group_writable, id="group-writable"),
    pytest.param(_make_other_writable, id="other-writable"),
]


@posix_only
@pytest.mark.parametrize("prepare", REFUSALS)
@pytest.mark.parametrize("where", ["parent", "id"])
def test_a_refused_folder_is_an_error_for_write_and_none_for_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prepare: Any, where: str
) -> None:
    base = tmp_path / "handoff"
    if where == "parent":
        prepare(base, monkeypatch)
    else:
        base.mkdir(mode=0o700)
        prepare(_id_folder(tmp_path, base), monkeypatch)
    with pytest.raises(handoff_store.HandoffFolderError) as caught:
        handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    assert isinstance(caught.value, OSError)
    assert "handoff" in str(caught.value)
    assert handoff_store.read(_repo(tmp_path), str(base)) is None


@posix_only
def test_a_refused_folder_is_not_read_even_with_a_valid_file(
    tmp_path: Path,
) -> None:
    base = tmp_path / "handoff"
    path = handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    assert handoff_store.read(_repo(tmp_path), str(base)) is not None
    os.chmod(os.path.dirname(path), 0o777)
    assert handoff_store.read(_repo(tmp_path), str(base)) is None


@posix_only
def test_a_refused_folder_is_left_without_a_new_file(tmp_path: Path) -> None:
    base = tmp_path / "handoff"
    base.mkdir()
    os.chmod(base, 0o777)
    with pytest.raises(handoff_store.HandoffFolderError):
        handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    assert os.listdir(base) == []


@posix_only
def test_location_does_not_touch_the_folder(tmp_path: Path) -> None:
    base = tmp_path / "handoff"
    handoff_store.location(_repo(tmp_path), str(base))
    assert not base.exists()


@posix_only
def test_a_file_already_in_the_folder_is_replaced(tmp_path: Path) -> None:
    base = tmp_path / "handoff"
    path = handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    os.chmod(path, 0o644)
    handoff_store.write(_repo(tmp_path), _assessment(), str(base))
    assert _mode(path) == 0o600


def test_the_file_holds_no_content_of_the_repo_besides_the_assessment(
    tmp_path: Path,
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    path = handoff_store.write(repo, _assessment(), out)
    assert json.loads(Path(path).read_text(encoding="utf-8"))["schema"] == 1


# choices kept across a rewrite


def _with_choices(repo: str, out: str, choices: Dict[str, Any], **extra: Any) -> None:
    first = _assessment(
        apps=[_app("web"), _app("api"), _app("mobile")],
        remotes=[_remote("git.example.com")],
    )
    path = handoff_store.write(repo, first, out)
    stored = json.loads(Path(path).read_text(encoding="utf-8"))
    stored["choices"].update(choices)
    Path(path).write_text(json.dumps(stored), encoding="utf-8")


def test_empty_choices_has_every_key_unset() -> None:
    choices = handoff_store.empty_choices()
    assert set(choices) == CHOICES_KEYS
    assert choices["apps"] is None
    assert choices["framework"] == {}
    assert choices["locale_pattern"] == {}
    assert choices["source_language"] == {}
    assert choices["git_host"] is None
    assert choices["setup_type"] is None
    assert choices["keep_config"] is None
    assert handoff_store.empty_choices() is not choices


def test_a_rewrite_for_the_same_root_keeps_choices(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    _with_choices(
        repo,
        out,
        {
            "apps": ["web", "api"],
            "framework": {"web": "react-intl"},
            "locale_pattern": {"api": "locales/<lang>.json"},
            "source_language": {"web": "en"},
            "git_host": "github-enterprise",
            "setup_type": "file-based",
            "keep_config": "gitapp",
        },
    )
    again = _assessment(
        apps=[_app("web"), _app("api"), _app("mobile")],
        remotes=[_remote("git.example.com")],
    )
    handoff_store.write(repo, again, out)
    back = handoff_store.read(repo, out)
    assert back is not None
    assert back["choices"] == {
        "apps": ["web", "api"],
        "framework": {"web": "react-intl"},
        "locale_pattern": {"api": "locales/<lang>.json"},
        "source_language": {"web": "en"},
        "git_host": "github-enterprise",
        "setup_type": "file-based",
        "keep_config": "gitapp",
    }


def test_a_rewrite_ignores_the_choices_the_new_assessment_carries(
    tmp_path: Path,
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    _with_choices(repo, out, {"setup_type": "gitapp"})
    fresh = _assessment(
        apps=[_app("web")],
        remotes=[_remote("git.example.com")],
        choices=handoff_store.empty_choices(),
    )
    handoff_store.write(repo, fresh, out)
    back = handoff_store.read(repo, out)
    assert back is not None and back["choices"]["setup_type"] == "gitapp"


def test_a_first_write_drops_carried_choices_for_an_app_the_assessment_lacks(
    tmp_path: Path,
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    carried = handoff_store.empty_choices()
    carried["apps"] = ["gone", "web"]
    carried["framework"] = {"gone": "none", "web": "react-intl"}
    handoff_store.write(repo, _assessment(apps=[_app("web")], choices=carried), out)
    back = handoff_store.read(repo, out)
    assert back is not None
    assert back["choices"]["apps"] == ["web"]
    assert back["choices"]["framework"] == {"web": "react-intl"}


def test_a_lone_surrogate_in_the_assessment_is_written_escaped(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    bad = _assessment(
        apps=[_app("web", example={"text": "Welcome back \ud83d friend"})]
    )
    path = handoff_store.write(repo, bad, out)
    assert Path(path).is_file()
    assert handoff_store.read(repo, out) is not None


@pytest.mark.parametrize(
    "stored",
    [
        {"apps": [["web"]]},
        {"remotes": 3},
    ],
)
def test_a_stored_file_with_an_odd_shape_does_not_block_a_write(
    tmp_path: Path, stored: Dict[str, Any]
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    path = handoff_store.write(repo, _assessment(apps=[_app("web")]), out)
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    data.update(stored)
    data["choices"]["apps"] = [["web"]]
    Path(path).write_text(json.dumps(data), encoding="utf-8")
    handoff_store.write(repo, _assessment(apps=[_app("web")]), out)


def test_repo_roots_that_differ_only_by_case_or_normalization_share_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    out = str(tmp_path / "out")
    root = str(tmp_path / "MyRepo")
    assert handoff_store.location(root, out) == handoff_store.location(
        str(tmp_path / "myrepo"), out
    )
    assert handoff_store.location(str(tmp_path / "Caf\u00e9"), out) == (
        handoff_store.location(str(tmp_path / "Cafe\u0301"), out)
    )


def test_a_rewrite_drops_choices_for_an_app_that_is_gone(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    _with_choices(
        repo,
        out,
        {
            "apps": ["web", "api"],
            "framework": {"web": "react-intl", "api": "none"},
            "locale_pattern": {"api": "x/<lang>.json"},
            "source_language": {"api": "en", "mobile": "de"},
            "git_host": "none",
        },
    )
    fewer = _assessment(
        apps=[_app("web"), _app("mobile")], remotes=[_remote("git.example.com")]
    )
    handoff_store.write(repo, fewer, out)
    back = handoff_store.read(repo, out)
    assert back is not None
    choices = back["choices"]
    assert choices["apps"] == ["web"]
    assert choices["framework"] == {"web": "react-intl"}
    assert choices["locale_pattern"] == {}
    assert choices["source_language"] == {"mobile": "de"}
    assert choices["git_host"] == "none"


def test_a_rewrite_with_every_chosen_app_gone_unsets_apps(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    _with_choices(repo, out, {"apps": ["api"]})
    handoff_store.write(
        repo,
        _assessment(apps=[_app("web")], remotes=[_remote("git.example.com")]),
        out,
    )
    back = handoff_store.read(repo, out)
    assert back is not None and back["choices"]["apps"] is None


def test_a_rewrite_drops_git_host_when_the_host_changed(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    _with_choices(
        repo, out, {"git_host": "gitlab-self-managed", "keep_config": "gitapp"}
    )
    moved = _assessment(
        apps=[_app("web"), _app("api"), _app("mobile")],
        remotes=[_remote("code.example.net")],
    )
    handoff_store.write(repo, moved, out)
    back = handoff_store.read(repo, out)
    assert back is not None
    assert back["choices"]["git_host"] is None
    assert back["choices"]["keep_config"] == "gitapp"


def test_a_rewrite_drops_git_host_when_the_host_is_no_longer_unknown(
    tmp_path: Path,
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    _with_choices(repo, out, {"git_host": "github-enterprise"})
    supported = _assessment(
        apps=[_app("web")], remotes=[_remote("github.com", "supported")]
    )
    handoff_store.write(repo, supported, out)
    back = handoff_store.read(repo, out)
    assert back is not None and back["choices"]["git_host"] is None


def test_a_rewrite_keeps_git_host_when_the_host_is_the_same(tmp_path: Path) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    _with_choices(repo, out, {"git_host": "github-enterprise"})
    handoff_store.write(
        repo,
        _assessment(apps=[_app("web")], remotes=[_remote("git.example.com")]),
        out,
    )
    back = handoff_store.read(repo, out)
    assert back is not None and back["choices"]["git_host"] == "github-enterprise"


def test_a_rewrite_over_a_damaged_file_starts_with_empty_choices(
    tmp_path: Path,
) -> None:
    repo, out = _repo(tmp_path), str(tmp_path / "out")
    path = handoff_store.write(repo, _assessment(), out)
    Path(path).write_text("{broken", encoding="utf-8")
    handoff_store.write(repo, _assessment(), out)
    back = handoff_store.read(repo, out)
    assert back is not None and back["choices"] == handoff_store.empty_choices()


def test_a_rewrite_for_another_root_does_not_see_the_choices(tmp_path: Path) -> None:
    out = str(tmp_path / "out")
    one, two = _repo(tmp_path, "one"), _repo(tmp_path, "two")
    _with_choices(one, out, {"setup_type": "native"})
    handoff_store.write(two, _assessment(), out)
    back = handoff_store.read(two, out)
    assert back is not None and back["choices"]["setup_type"] is None


# paging


def _locale_file(index: int, size: int = 120) -> Dict[str, Any]:
    folder = "src/" + "very-long-folder-name/" * (size // 22)
    return {
        "path": f"{folder}locales/messages.{index:05d}.json",
        "format": "KEYVALUEJSON",
        "language": "fr",
        "role": "translation",
        "group": 0,
        "strings": index,
        "words": index * 3,
    }


def _check_pages(
    data: Dict[str, Any], section: str, app: Optional[str], expected: List[Any]
) -> int:
    first = handoff_store.page(data, section, app, 1)
    pages: int = first["pages"]
    total: int = first["total"]
    assert total == len(expected)
    assert pages >= 1
    seen: List[Any] = []
    for number in range(1, pages + 1):
        result = handoff_store.page(data, section, app, number)
        assert set(result) == {"section", "app", "page", "pages", "total", "items"}
        assert result["section"] == section
        assert result["app"] == app
        assert result["page"] == number
        assert result["pages"] == pages
        assert result["total"] == total
        assert len(result["items"]) <= 50
        assert len(_dumps(result).encode("utf-8")) + 1 <= MAX_BYTES
        seen.extend(result["items"])
    assert seen == expected
    return pages


def test_page_splits_by_item_count() -> None:
    items = [f"src/app{i}.js" for i in range(120)]
    data = _assessment(apps=[_app(code_files=items)])
    pages = _check_pages(data, "code_files", "root", items)
    assert pages == 3
    assert len(handoff_store.page(data, "code_files", "root", 1)["items"]) == 50
    assert len(handoff_store.page(data, "code_files", "root", 3)["items"]) == 20


def test_page_of_an_empty_section() -> None:
    data = _assessment()
    result = handoff_store.page(data, "code_files", "root", 1)
    assert result["items"] == [] and result["total"] == 0 and result["pages"] == 1


def test_page_past_the_end_is_empty() -> None:
    data = _assessment(apps=[_app(code_files=["a.js"])])
    result = handoff_store.page(data, "code_files", "root", 9)
    assert result["items"] == [] and result["pages"] == 1 and result["total"] == 1


def test_page_below_one_is_refused() -> None:
    with pytest.raises(ValueError):
        handoff_store.page(_assessment(), "code_files", "root", 0)


def test_page_splits_by_bytes_before_the_count_is_reached() -> None:
    files = [_locale_file(i) for i in range(50)]
    data = _assessment(apps=[_app(locale_files=files)])
    pages = _check_pages(data, "locale_files", "root", files)
    assert pages > 1
    first = handoff_store.page(data, "locale_files", "root", 1)
    assert len(first["items"]) < 50


def test_the_largest_locale_files_page_stays_under_the_byte_bound() -> None:
    files = [_locale_file(i, size=300) for i in range(400)]
    data = _assessment(apps=[_app(locale_files=files)])
    _check_pages(data, "locale_files", "root", files)


def test_pages_are_the_same_for_a_given_file() -> None:
    files = [_locale_file(i) for i in range(200)]
    data = _assessment(apps=[_app(locale_files=files)])
    one = handoff_store.page(data, "locale_files", "root", 2)
    two = handoff_store.page(copy.deepcopy(data), "locale_files", "root", 2)
    assert one == two


def test_a_single_huge_item_is_shortened_to_fit() -> None:
    huge = "x/" * 4000 + "file.js"
    data = _assessment(apps=[_app(code_files=["a.js", huge, "b.js"])])
    result = handoff_store.page(data, "code_files", "root", 1)
    assert len(_dumps(result).encode("utf-8")) + 1 <= MAX_BYTES
    pages = result["pages"]
    total_items = sum(
        len(handoff_store.page(data, "code_files", "root", n)["items"])
        for n in range(1, pages + 1)
    )
    assert total_items == 3


def test_multibyte_paths_are_measured_in_bytes() -> None:
    items = ["src/" + "é" * 60 + f"/{i}.js" for i in range(120)]
    data = _assessment(apps=[_app(code_files=items)])
    _check_pages(data, "code_files", "root", items)


def test_android_resource_files_page_per_app() -> None:
    res = [
        f"app/src/main/res/layout/screen_{i:04d}_with_a_long_name.xml"
        for i in range(300)
    ]
    data = _assessment(apps=[_app("android", android_resource_files=res), _app("web")])
    pages = _check_pages(data, "android_resource_files", "android", res)
    assert pages >= 6
    _check_pages(data, "android_resource_files", "web", [])


def test_app_sections_without_an_app_join_every_app() -> None:
    data = _assessment(
        apps=[_app("a", code_files=["a1.js", "a2.js"]), _app("b", code_files=["b1.js"])]
    )
    _check_pages(data, "code_files", None, ["a1.js", "a2.js", "b1.js"])
    _check_pages(data, "code_files", "b", ["b1.js"])


def test_page_of_an_unknown_app_is_refused() -> None:
    with pytest.raises(ValueError):
        handoff_store.page(_assessment(), "code_files", "nope", 1)


def test_page_of_an_unknown_section_is_refused() -> None:
    with pytest.raises(ValueError):
        handoff_store.page(_assessment(), "choices", None, 1)


@pytest.mark.parametrize(
    "section, key",
    [
        ("generated_excluded", "generated_excluded"),
        ("skipped", "skipped"),
        ("setups", "setups"),
        ("other_platforms", "other_platforms"),
        ("remotes", "remotes"),
    ],
)
def test_top_level_sections_page(section: str, key: str) -> None:
    items = [{"path": f"p{i}", "reason": "r"} for i in range(75)]
    data = _assessment(**{key: items})
    _check_pages(data, section, None, items)


def test_apps_section_pages_the_apps() -> None:
    apps = [_app(f"app{i}") for i in range(60)]
    _check_pages(_assessment(apps=apps), "apps", None, apps)


def test_gitapp_branches_section_pages_the_branch_list() -> None:
    branches = [{"remote": "origin", "name": f"translations_x_{i}"} for i in range(80)]
    data = _assessment(gitapp_branches={"as_of": None, "branches": branches})
    _check_pages(data, "gitapp_branches", None, branches)


def test_unmatched_locale_files_page_per_app() -> None:
    files = [
        {"path": f"l/{i}.json", "format": "KEYVALUEJSON", "language": None}
        for i in range(10)
    ]
    data = _assessment(apps=[_app(unmatched_locale_files=files)])
    _check_pages(data, "unmatched_locale_files", "root", files)


def test_the_module_imports_no_network_module() -> None:
    import subprocess
    import sys

    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); import handoff_store;"
        "bad = {'socket','ssl','http','urllib.request','http.client'} & set(sys.modules);"
        "sys.exit(1 if bad else 0)"
    )
    scripts = Path(handoff_store.__file__).parent
    done = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(scripts)])
    assert done.returncode == 0
