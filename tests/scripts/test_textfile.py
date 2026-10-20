"""Unit tests for the shared text reader and path guard."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from checks.layout import check_layout
from script_result import run
from textfile import PathRefused, TextDecodeError, guard_path, read_text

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


def test_guard_accepts_absolute_path_inside(tmp_path: Path) -> None:
    result = guard_path(tmp_path, str(tmp_path / "a.txt"))
    assert result == tmp_path.resolve() / "a.txt"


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


def test_guard_reads_no_file(tmp_path: Path) -> None:
    assert guard_path(tmp_path, "missing/none.txt").name == "none.txt"


def test_refusal_message_has_no_folder(tmp_path: Path) -> None:
    with pytest.raises(PathRefused) as info:
        guard_path(tmp_path, "../x")
    assert str(tmp_path) not in str(info.value)


# layout


def test_check_layout_still_clean_on_plugin() -> None:
    assert check_layout(PLUGIN)["findings"] == []
