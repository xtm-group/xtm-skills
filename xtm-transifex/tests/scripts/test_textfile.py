"""Unit tests for the shared text reader and path guard."""

from __future__ import annotations

import ntpath
import os
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest
import textfile
from checks.layout import check_layout
from locale_entries import Entry, ParseError
from script_result import run
from textfile import (
    PathRefused,
    TextDecodeError,
    _parts_under,
    guard_path,
    read_and_parse,
    read_for_parse,
    read_text,
)

PLUGIN = Path(__file__).resolve().parents[2] / "plugin"


def _write(tmp_path: Path, data: bytes, name: str = "f.txt") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _symlink(link: Path, target: Path, is_dir: bool = False) -> None:
    try:
        os.symlink(str(target), str(link), target_is_directory=is_dir)
    except (OSError, NotImplementedError, AttributeError) as exc:
        pytest.skip(f"cannot create symlinks here: {type(exc).__name__}")


# read_text


def test_read_text_plain_utf8(tmp_path: Path) -> None:
    path = _write(tmp_path, "café\n".encode("utf-8"))
    assert read_text(path) == ("café\n", "utf-8")


def test_read_text_drops_bom(tmp_path: Path) -> None:
    path = _write(tmp_path, b"\xef\xbb\xbfhello\n")
    text, encoding = read_text(path)
    assert text == "hello\n"
    assert not text.startswith("﻿")
    assert encoding == "utf-8-sig"


def test_read_text_same_line_numbers_for_lf_and_crlf(tmp_path: Path) -> None:
    lf = _write(tmp_path, b"a\nb\nc\n", "lf.txt")
    crlf = _write(tmp_path, b"a\r\nb\r\nc\r\n", "crlf.txt")
    lines_lf = read_text(lf)[0].splitlines()
    lines_crlf = read_text(crlf)[0].splitlines()
    assert lines_lf == lines_crlf == ["a", "b", "c"]
    assert read_text(crlf)[0] == "a\r\nb\r\nc\r\n"


def test_invalid_utf8_raises_with_file_and_line(tmp_path: Path) -> None:
    path = _write(tmp_path, b"ok\nstill ok\nbad \xff here\n", "bad.txt")
    with pytest.raises(TextDecodeError) as info:
        read_text(path)
    assert info.value.file == "bad.txt"
    assert info.value.line == 3


def test_invalid_utf8_line_is_the_same_for_crlf(tmp_path: Path) -> None:
    path = _write(tmp_path, b"ok\r\nbad \xff\r\n", "bad.txt")
    with pytest.raises(TextDecodeError) as info:
        read_text(path)
    assert info.value.line == 2


def test_decode_error_message_holds_no_content(tmp_path: Path) -> None:
    path = _write(tmp_path, b"secret-token \xff\n", "bad.txt")
    with pytest.raises(TextDecodeError) as info:
        read_text(path)
    assert "secret-token" not in str(info.value)
    assert str(tmp_path) not in str(info.value)


def test_decode_error_becomes_fail_only_through_run(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path, b"x\n\xff\n", "bad.txt")
    with pytest.raises(TextDecodeError):
        read_text(path)  # a plain call raises, it does not exit
    with pytest.raises(SystemExit) as info:
        run(lambda: read_text(path))
    assert info.value.code == 1
    out = capfd.readouterr().out
    assert '"error":"TextDecodeError"' in out
    assert "bad" not in out.replace("TextDecodeError", "")


# declared encodings

PO_LATIN1 = (
    'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=ISO-8859-1\\n"\n\n'
    'msgid "a"\nmsgstr "café"\n'
)
XML_LATIN1 = '<?xml version="1.0" encoding="ISO-8859-1"?>\n<r>café</r>\n'


def test_po_charset_latin1(tmp_path: Path) -> None:
    path = _write(tmp_path, PO_LATIN1.encode("iso-8859-1"), "a.po")
    text, encoding = read_text(path, declared="po")
    assert "café" in text
    assert encoding == "iso8859-1"


def _po(header_comment: str, charset: str, text: str, pad: int = 0) -> bytes:
    comments = "# translator\n" * pad
    body = (
        f"# {header_comment}\n{comments}"
        f'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset={charset}\\n"\n\n'
        f'msgid "a"\nmsgstr "{text}"\n'
    )
    return body.encode(charset)


def test_po_charset_in_a_comment_does_not_win_over_the_header(tmp_path: Path) -> None:
    data = _po("converted from charset=latin-1", "utf-8", "Zürich")
    path = _write(tmp_path, data, "a.po")
    text, encoding = read_text(path, declared="po")
    assert "Zürich" in text
    assert encoding == "utf-8"


def test_po_charset_in_a_translation_is_ignored(tmp_path: Path) -> None:
    body = (
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain\\n"\n\n'
        'msgid "a"\nmsgstr "see charset=latin-1 café"\n'
    )
    path = _write(tmp_path, body.encode("utf-8"), "a.po")
    assert read_text(path, declared="po")[1] == "utf-8"


@pytest.mark.parametrize(
    "header",
    [
        'msgstr "Content-Type: text/plain; charset=ISO-8859-1\\n"\n',
        'msgstr "Language: de\\nContent-Type: text/plain; charset=ISO-8859-1\\n"\n',
        'msgstr ""\n"Language: de\\n"\n"Content-Type: text/plain; charset=ISO-8859-1\\n"\n',
    ],
)
def test_po_header_written_in_any_string_layout(tmp_path: Path, header: str) -> None:
    body = f'msgid ""\n{header}\nmsgid "a"\nmsgstr "café"\n'
    path = _write(tmp_path, body.encode("iso-8859-1"), "a.po")
    text, encoding = read_text(path, declared="po")
    assert "café" in text
    assert encoding == "iso8859-1"


def test_po_header_after_a_long_comment_block_is_still_read(tmp_path: Path) -> None:
    data = _po("translators", "iso-8859-1", "café", pad=1000)
    assert len(data.split(b"msgid")[0]) > 4096
    path = _write(tmp_path, data, "a.po")
    text, encoding = read_text(path, declared="po")
    assert "café" in text
    assert encoding == "iso8859-1"


def test_po_header_with_crlf_endings(tmp_path: Path) -> None:
    data = PO_LATIN1.replace("\n", "\r\n").encode("iso-8859-1")
    path = _write(tmp_path, data, "a.po")
    assert read_text(path, declared="po")[1] == "iso8859-1"


def test_po_without_a_header_reads_utf8(tmp_path: Path) -> None:
    body = '# charset=latin-1\nmsgid "a"\nmsgstr "café"\n'
    path = _write(tmp_path, body.encode("utf-8"), "a.po")
    assert read_text(path, declared="po")[1] == "utf-8"


def test_xml_encoding_latin1(tmp_path: Path) -> None:
    path = _write(tmp_path, XML_LATIN1.encode("iso-8859-1"), "a.xml")
    text, encoding = read_text(path, declared="xml")
    assert "café" in text
    assert encoding == "iso8859-1"


def test_po_placeholder_charset_reads_utf8(tmp_path: Path) -> None:
    body = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=CHARSET\\n"\n\nmsgid "a"\nmsgstr "café"\n'
    path = _write(tmp_path, body.encode("utf-8"), "a.po")
    text, encoding = read_text(path, declared="po")
    assert "café" in text
    assert encoding == "utf-8"


def test_unknown_charset_reads_utf8(tmp_path: Path) -> None:
    body = '<?xml version="1.0" encoding="no-such-codec"?>\n<r>café</r>\n'
    path = _write(tmp_path, body.encode("utf-8"), "a.xml")
    text, encoding = read_text(path, declared="xml")
    assert "café" in text
    assert encoding == "utf-8"


@pytest.mark.parametrize("codec", ["rot13", "hex", "bz2"])
def test_non_text_codec_reads_utf8(tmp_path: Path, codec: str) -> None:
    body = f'<?xml version="1.0" encoding="{codec}"?>\n<r>café</r>\n'
    path = _write(tmp_path, body.encode("utf-8"), "a.xml")
    text, encoding = read_text(path, declared="xml")
    assert "café" in text
    assert encoding == "utf-8"


@pytest.mark.parametrize("codec", ["rot13", "hex", "bz2"])
def test_non_text_codec_bad_utf8_is_a_decode_error(tmp_path: Path, codec: str) -> None:
    body = f'<?xml version="1.0" encoding="{codec}"?>\nsecret-token \xff\n'
    path = _write(tmp_path, body.encode("latin-1"), "a.xml")
    with pytest.raises(TextDecodeError) as info:
        read_text(path, declared="xml")
    assert info.value.file == "a.xml"
    assert info.value.line == 2
    assert "secret-token" not in str(info.value)


def test_codec_that_cannot_decode_is_a_decode_error(tmp_path: Path) -> None:
    body = '<?xml version="1.0" encoding="undefined"?>\nsecret-token\n'
    path = _write(tmp_path, body.encode("utf-8"), "a.xml")
    with pytest.raises(TextDecodeError) as info:
        read_text(path, declared="xml")
    assert info.value.file == "a.xml"
    assert info.value.line == 1
    assert "secret-token" not in str(info.value)


def test_declared_without_declaration_reads_utf8(tmp_path: Path) -> None:
    path = _write(tmp_path, "<r>café</r>".encode("utf-8"), "a.xml")
    assert read_text(path, declared="xml")[1] == "utf-8"


def test_bom_wins_over_declaration(tmp_path: Path) -> None:
    data = b"\xef\xbb\xbf" + XML_LATIN1.replace("café", "cafe").encode("ascii")
    path = _write(tmp_path, data, "a.xml")
    assert read_text(path, declared="xml")[1] == "utf-8-sig"


def test_unknown_declared_kind_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, b"x")
    with pytest.raises(ValueError):
        read_text(path, declared="json")


# guard_path


def test_guard_accepts_plain_path(tmp_path: Path) -> None:
    (tmp_path / "locales").mkdir()
    result = guard_path(tmp_path, "locales/en.json")
    assert result == tmp_path.resolve() / "locales" / "en.json"


@pytest.mark.parametrize(
    "name", [".ENV", ".env/production", "a/.Env.local", ".envs/.production/.django"]
)
def test_guard_refuses_a_read_of_an_env_path_but_not_a_write(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(PathRefused) as caught:
        guard_path(tmp_path, name, written=False)
    assert caught.value.code == "env-file"
    guard_path(tmp_path, name)


def test_guard_refuses_a_read_through_a_symlink_to_an_env_file(
    tmp_path: Path,
) -> None:
    (tmp_path / ".env.local").write_text("TOKEN=x\n")
    _symlink(tmp_path / "token.js", tmp_path / ".env.local")
    with pytest.raises(PathRefused) as caught:
        guard_path(tmp_path, "token.js", written=False)
    assert caught.value.code == "env-file"


@pytest.mark.parametrize(
    "name",
    [
        "server.pem",
        "certs/Private.KEY",
        "a/cert.p12",
        "store.PFX",
        "id_rsa",
        ".ssh/id_rsa.pub",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "AuthKey_ABC123.p8",
        "app/release.jks",
        "debug.keystore",
        "server.ppk",
    ],
)
def test_guard_refuses_a_read_of_a_key_file_but_not_a_write(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(PathRefused) as caught:
        guard_path(tmp_path, name, written=False)
    assert caught.value.code == "env-file"
    guard_path(tmp_path, name)


@pytest.mark.parametrize("name", ["app.env", "config/APP.ENV", "deploy/prod.Env"])
def test_guard_refuses_a_read_of_a_dot_env_name_but_not_a_write(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(PathRefused) as caught:
        guard_path(tmp_path, name, written=False)
    assert caught.value.code == "env-file"
    guard_path(tmp_path, name)


def test_guard_refuses_a_read_through_a_symlink_to_a_dot_env_name(
    tmp_path: Path,
) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "app.env").write_text("TOKEN=x\n")
    _symlink(tmp_path / "settings.js", tmp_path / "config" / "app.env")
    with pytest.raises(PathRefused) as caught:
        guard_path(tmp_path, "settings.js", written=False)
    assert caught.value.code == "env-file"


def test_guard_refuses_a_read_through_a_symlink_to_a_key_file(tmp_path: Path) -> None:
    (tmp_path / "id_rsa").write_text("KEY\n")
    _symlink(tmp_path / "deploy.txt", tmp_path / "id_rsa")
    with pytest.raises(PathRefused) as caught:
        guard_path(tmp_path, "deploy.txt", written=False)
    assert caught.value.code == "env-file"


def test_guard_refuses_a_key_file_before_any_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "server.pem").write_text("KEY\n")

    def no_open(*args: object, **kwargs: object) -> None:
        raise AssertionError("a file was opened")

    monkeypatch.setattr("builtins.open", no_open)
    monkeypatch.setattr(os, "open", no_open)
    with pytest.raises(PathRefused) as caught:
        guard_path(tmp_path, "server.pem", written=False)
    assert caught.value.code == "env-file"


def test_guard_asks_is_env_file_for_the_path_and_a_symlink_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "real.json").write_text("{}\n")
    _symlink(tmp_path / "alias.json", tmp_path / "real.json")
    asked = []
    real = textfile.is_env_file

    def spy(path: str) -> bool:
        asked.append(path)
        return real(path)

    monkeypatch.setattr(textfile, "is_env_file", spy)
    guard_path(tmp_path, "alias.json", written=False)
    assert asked == ["alias.json", "real.json"]


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "a/.ENV.local",
        "certs/server.pem",
        "certs\\server.pem",
        "config\\.env",
        "ID_RSA",
        "k.key",
        "app.env",
        "config/PROD.ENV",
        "config\\local.Env",
        # Windows drops trailing dots and spaces
        "config/app.env.",
        "app.env ",
        "server.key.",
        "id.pem ",
    ],
)
def test_is_env_file_refuses_env_and_key_files(path: str) -> None:
    assert textfile.is_env_file(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "locales/en.json",
        "keyboard.json",
        "pem/en.json",
        "key.yml",
        "envs.json",
        "app.env.js",
        "src/environment.ts",
        "appenv",
        "env",
        "app.env/en.json",
    ],
)
def test_is_env_file_accepts_other_files(path: str) -> None:
    assert textfile.is_env_file(path) is False


def test_guard_accepts_absolute_path_inside(tmp_path: Path) -> None:
    result = guard_path(tmp_path, str(tmp_path / "a.txt"))
    assert result == tmp_path.resolve() / "a.txt"


def test_guard_accepts_absolute_path_when_the_repo_goes_through_a_symlink(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    _symlink(link, real, is_dir=True)
    assert guard_path(link, str(link / "a.po")) == real.resolve() / "a.po"
    assert guard_path(link, str(link)) == real.resolve()
    with pytest.raises(PathRefused) as info:
        guard_path(link, str(tmp_path / "other" / "a.po"))
    assert info.value.code == "outside-repo"


def test_guard_keeps_a_backslash_in_a_name_found_on_disk(tmp_path: Path) -> None:
    if os.sep == "\\":
        pytest.skip("a backslash separates folders on Windows")
    result = guard_path(tmp_path, "a\\b.json", written=False)
    assert result == tmp_path.resolve() / "a\\b.json"


def test_guard_refuses_a_folder_that_is_a_junction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Model an NTFS junction on any platform: `is_symlink` is False for it.
    (tmp_path / "jct").mkdir()
    monkeypatch.setattr(textfile, "is_junction", lambda path: path.endswith("jct"))
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, "jct/en.json")
    assert info.value.code == "symlinked-folder"


def _junction(link: Path, target: Path) -> None:
    done = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        pytest.skip("cannot create junctions here")


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows only")
def test_guard_refuses_junctions_out_of_the_repo_and_into_git(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "config").write_text("x")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.txt").write_text("x")
    _junction(repo / "out", outside)
    _junction(repo / "jgit", repo / ".git")
    for candidate, code in (
        ("out/a.txt", "symlinked-folder"),
        ("jgit/config", "symlinked-folder"),
        ("out", "symlink-outside"),
        ("jgit", "inside-git"),
    ):
        with pytest.raises(PathRefused) as info:
            guard_path(repo, candidate)
        assert info.value.code == code, candidate


@pytest.mark.skipif(sys.platform != "win32", reason="short names are Windows only")
def test_guard_refuses_the_short_name_of_the_git_folder(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("x")
    if not os.path.realpath(tmp_path / "GIT~1").endswith(".git"):
        pytest.skip("this volume has no short names")
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, "GIT~1/config")
    assert info.value.code == "inside-git"


def test_guard_reads_backslash_as_separator(tmp_path: Path) -> None:
    result = guard_path(tmp_path, "locales\\en.json")
    assert result == tmp_path.resolve() / "locales" / "en.json"


def test_guard_refuses_outside_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    for candidate in ("../x.txt", "a/../../x.txt", str(tmp_path / "x.txt")):
        with pytest.raises(PathRefused) as info:
            guard_path(repo, candidate)
        assert info.value.code == "outside-repo"


def test_guard_refuses_inside_git(tmp_path: Path) -> None:
    for candidate in (".git/config", "sub/.git/hooks/x", ".git"):
        with pytest.raises(PathRefused) as info:
            guard_path(tmp_path, candidate)
        assert info.value.code == "inside-git"


def test_guard_refuses_symlinked_folder(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    real = repo / "real"
    real.mkdir(parents=True)
    (real / "en.json").write_text("{}")
    _symlink(repo / "link", real, is_dir=True)
    with pytest.raises(PathRefused) as info:
        guard_path(repo, "link/en.json")
    assert info.value.code == "symlinked-folder"


def test_guard_refuses_symlink_pointing_outside(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    _symlink(repo / "link.txt", outside)
    with pytest.raises(PathRefused) as info:
        guard_path(repo, "link.txt")
    assert info.value.code == "symlink-outside"


def test_guard_refuses_symlink_into_git(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "config").write_text("x")
    _symlink(repo / "cfg", repo / ".git" / "config")
    with pytest.raises(PathRefused) as info:
        guard_path(repo, "cfg")
    assert info.value.code == "inside-git"


def test_guard_accepts_symlink_to_file_inside_repo(tmp_path: Path) -> None:
    (tmp_path / "real.txt").write_text("x")
    _symlink(tmp_path / "alias.txt", tmp_path / "real.txt")
    assert guard_path(tmp_path, "alias.txt") == tmp_path.resolve() / "alias.txt"


def test_guard_refuses_a_symlink_loop(tmp_path: Path) -> None:
    _symlink(tmp_path / "loop", tmp_path / "loop")
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, "loop")
    assert info.value.code == "symlink-outside"
    assert str(tmp_path) not in str(info.value)


def test_guard_refuses_a_symlink_chain_that_is_too_long(tmp_path: Path) -> None:
    (tmp_path / "end.txt").write_text("x")
    previous = tmp_path / "end.txt"
    for number in range(45):
        link = tmp_path / f"l{number}"
        _symlink(link, previous)
        previous = link
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, previous.name)
    assert info.value.code == "symlink-outside"


def test_guard_refuses_a_two_link_loop(tmp_path: Path) -> None:
    _symlink(tmp_path / "a", tmp_path / "b")
    _symlink(tmp_path / "b", tmp_path / "a")
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, "a")
    assert info.value.code == "symlink-outside"


def test_guard_accepts_a_dangling_symlink_inside_the_repo(tmp_path: Path) -> None:
    _symlink(tmp_path / "dangling", tmp_path / "missing.txt")
    assert guard_path(tmp_path, "dangling") == tmp_path.resolve() / "dangling"


def test_guard_refuses_a_drive_relative_path_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise the Windows rule on any platform: split drives the Windows way.
    monkeypatch.setattr(os.path, "splitdrive", ntpath.splitdrive)
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, "D:x")
    assert info.value.code == "outside-repo"


def test_guard_accepts_a_name_without_a_drive_when_splitting_the_windows_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os.path, "splitdrive", ntpath.splitdrive)
    assert guard_path(tmp_path, "sub/a.txt") == tmp_path.resolve() / "sub" / "a.txt"


def test_guard_accepts_an_absolute_path_inside_the_repo(tmp_path: Path) -> None:
    inside = tmp_path / "sub" / "a.txt"
    assert guard_path(tmp_path, str(inside)) == tmp_path.resolve() / "sub" / "a.txt"


@pytest.mark.parametrize("name", [".git.", ".git ", ".GIT.. ", "sub/.git."])
def test_guard_refuses_git_names_with_trailing_dots_or_spaces(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, name + "/config")
    assert info.value.code == "inside-git"


@pytest.mark.parametrize("name", ["a:b", "C:x", ".git::$INDEX_ALLOCATION", "a/b:c/d"])
def test_guard_refuses_a_part_with_a_colon(tmp_path: Path, name: str) -> None:
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, name)
    assert info.value.code == "outside-repo"


def test_guard_reads_no_file(tmp_path: Path) -> None:
    assert guard_path(tmp_path, "missing/none.txt").name == "none.txt"


def test_refusal_message_has_no_folder(tmp_path: Path) -> None:
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, "../x")
    assert str(tmp_path) not in str(info.value)


# walk


def _files(root: Path, names: List[str]) -> None:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n")


def test_walk_lists_the_files_under_a_folder_sorted(tmp_path: Path) -> None:
    _files(tmp_path, ["src/b.json", "src/a/c.json", "other/d.json"])
    assert list(textfile.walk(tmp_path, "src")) == ["src/a/c.json", "src/b.json"]
    assert list(textfile.walk(tmp_path)) == [
        "other/d.json",
        "src/a/c.json",
        "src/b.json",
    ]


@pytest.mark.parametrize(
    "folder", ["node_modules", "Pods", "PODS", ".venv", "build", ".next", "vendor"]
)
def test_walk_never_enters_a_skip_folder(tmp_path: Path, folder: str) -> None:
    _files(tmp_path, [f"app/{folder}/x/en.json", "app/en.json"])
    assert list(textfile.walk(tmp_path)) == ["app/en.json"]


def test_walk_never_enters_git_or_a_symlinked_folder(tmp_path: Path) -> None:
    _files(tmp_path, [".git/config", "real/en.json"])
    _symlink(tmp_path / "linked", tmp_path / "real", is_dir=True)
    assert list(textfile.walk(tmp_path)) == ["real/en.json"]


def test_walk_yields_nothing_for_a_symlinked_start_folder(tmp_path: Path) -> None:
    _files(tmp_path, ["real/en.json"])
    _symlink(tmp_path / "linked", tmp_path / "real", is_dir=True)
    assert list(textfile.walk(tmp_path, "linked")) == []


def test_walk_yields_nothing_for_a_refused_or_missing_folder(tmp_path: Path) -> None:
    _files(tmp_path, [".env/secrets.json", "a.json"])
    assert list(textfile.walk(tmp_path, ".env")) == []
    assert list(textfile.walk(tmp_path, "../")) == []
    assert list(textfile.walk(tmp_path, "missing")) == []


def test_walk_never_enters_an_excluded_folder_or_lists_an_excluded_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _files(tmp_path, ["app/en.json", "third_party/lib/en.json", "gen/en.json"])
    entered: List[str] = []
    real = os.scandir

    def spy(path: object = ".") -> object:
        entered.append(os.fspath(path))  # type: ignore[call-overload]
        return real(path)  # type: ignore[call-overload]

    monkeypatch.setattr(os, "scandir", spy)
    found = textfile.walk(
        tmp_path, exclude=lambda p: p in ("third_party", "gen/en.json")
    )
    assert list(found) == ["app/en.json"]
    assert not [p for p in entered if "third_party" in p]


def test_walk_enters_at_most_depth_folders(tmp_path: Path) -> None:
    _files(tmp_path, ["en.json", "a/fr.json", "a/b/de.json"])
    assert list(textfile.walk(tmp_path, depth=0)) == ["en.json"]
    assert list(textfile.walk(tmp_path, depth=1)) == ["a/fr.json", "en.json"]
    assert list(textfile.walk(tmp_path, "a", depth=0)) == ["a/fr.json"]


def test_walk_opens_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _files(tmp_path, ["src/en.json"])

    def no_open(*args: object, **kwargs: object) -> None:
        raise AssertionError("a file was opened")

    monkeypatch.setattr("builtins.open", no_open)
    assert list(textfile.walk(tmp_path)) == ["src/en.json"]


# layout


def test_check_layout_still_clean_on_plugin() -> None:
    assert check_layout(PLUGIN)["findings"] == []


ROOT_WIN = "C:\\Users\\runneradmin\\AppData\\Local\\Temp\\repo"


@pytest.mark.parametrize(
    "target, expected",
    [
        (ROOT_WIN + "\\real.txt", ["real.txt"]),
        (ROOT_WIN, []),
        (ROOT_WIN + "\\.git\\config", [".git", "config"]),
        (ROOT_WIN.lower() + "\\Sub\\a.txt", ["Sub", "a.txt"]),
        (ROOT_WIN.replace("\\", "/") + "/sub/a.txt", ["sub", "a.txt"]),
        ("\\\\?\\" + ROOT_WIN + "\\real.txt", ["real.txt"]),
        (ROOT_WIN + "-other\\real.txt", None),
        (ROOT_WIN[:-5] + "\\x.txt", None),
        ("D:\\Users\\runneradmin\\AppData\\Local\\Temp\\repo\\a.txt", None),
        ("\\\\host\\share\\repo\\a.txt", None),
    ],
)
def test_parts_under_with_windows_paths(target: str, expected: object) -> None:
    assert _parts_under(ROOT_WIN, target, ntpath) == expected


def test_parts_under_accepts_an_extended_prefix_on_the_root() -> None:
    root = "\\\\?\\" + ROOT_WIN
    assert _parts_under(root, ROOT_WIN + "\\a.txt", ntpath) == ["a.txt"]
    unc = "\\\\?\\UNC\\host\\share\\repo"
    assert _parts_under(unc, "\\\\host\\share\\repo\\a", ntpath) == ["a"]


# byte-order marks, surrogates, wrapped PO header


@pytest.mark.parametrize(
    "bom, codec, encoding",
    [
        (b"\xef\xbb\xbf", "utf-8", "utf-8-sig"),
        (b"\xff\xfe\x00\x00", "utf-32-le", "utf-32"),
        (b"\x00\x00\xfe\xff", "utf-32-be", "utf-32"),
        (b"\xff\xfe", "utf-16-le", "utf-16"),
        (b"\xfe\xff", "utf-16-be", "utf-16"),
    ],
)
def test_read_text_byte_order_marks(
    tmp_path: Path, bom: bytes, codec: str, encoding: str
) -> None:
    body = '<?xml version="1.0" encoding="UTF-16"?>\né\n'.encode(codec)
    path = _write(tmp_path, bom + body)
    assert read_text(path, declared="xml") == (
        '<?xml version="1.0" encoding="UTF-16"?>\né\n',
        encoding,
    )


def test_read_text_utf32_le_mark_is_not_read_as_utf16(tmp_path: Path) -> None:
    path = _write(tmp_path, b"\xff\xfe\x00\x00" + "ab".encode("utf-32-le"))
    assert read_text(path) == ("ab", "utf-32")


def test_read_text_refuses_utf7_surrogate_with_its_line(tmp_path: Path) -> None:
    data = b'<?xml version="1.0" encoding="UTF-7"?>\n<a>+2AA-</a>\n'
    path = _write(tmp_path, data)
    with pytest.raises(TextDecodeError) as caught:
        read_text(path, declared="xml")
    assert (caught.value.encoding, caught.value.line) == ("utf-7", 2)


def test_read_text_po_header_wrapped_across_two_strings(tmp_path: Path) -> None:
    data = (
        b'msgid ""\nmsgstr ""\n"Content-Type: text/plain; "\n'
        b'"charset=ISO-8859-1\\n"\n\nmsgid "a"\nmsgstr "\xe9"\n'
    )
    path = _write(tmp_path, data, "a.po")
    text, encoding = read_text(path, declared="po")
    assert encoding == "iso8859-1"
    assert 'msgstr "é"' in text


# read_and_parse


def _entries(text: str) -> "list[Entry]":
    return [Entry(key=text.strip(), text=text, line=1)]


def test_read_and_parse_returns_the_parsers_entries(tmp_path: Path) -> None:
    path = _write(tmp_path, b"hello\n")
    assert read_and_parse(path, _entries) == [Entry(key="hello", text="hello\n")]


def test_read_and_parse_turns_a_decoding_error_into_a_parse_error(
    tmp_path: Path,
) -> None:
    path = _write(tmp_path, b"a\nb\n\xff\xfe\n")
    with pytest.raises(ParseError) as caught:
        read_and_parse(path, _entries)
    assert caught.value.message == "the file is not valid utf-8"
    assert (caught.value.line, caught.value.rule) == (3, "file-parse")


def test_read_and_parse_passes_the_declared_kind(tmp_path: Path) -> None:
    data = b'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=ISO-8859-1\\n"\n\xe9\n'
    path = _write(tmp_path, data)
    assert read_and_parse(path, _entries, declared="po")[0].text.endswith("é\n")


def test_read_for_parse_gives_the_text_and_its_encoding(tmp_path: Path) -> None:
    path = _write(tmp_path, b"\xef\xbb\xbfhi\n")
    assert read_for_parse(path) == ("hi\n", "utf-8-sig")
    with pytest.raises(ParseError) as caught:
        read_for_parse(_write(tmp_path, b"\xff\n"))
    assert caught.value.message == "the file is not valid utf-8"


def test_read_and_parse_lets_a_parser_error_through(tmp_path: Path) -> None:
    def parse(text: str) -> "list[Entry]":
        raise ParseError("bad", 2, 5)

    with pytest.raises(ParseError) as caught:
        read_and_parse(_write(tmp_path, b"x"), parse)
    assert (caught.value.line, caught.value.col) == (2, 5)


def test_a_path_with_a_nul_is_refused(tmp_path: Path) -> None:
    with pytest.raises(PathRefused):
        guard_path(tmp_path, "a\x00b.json")
