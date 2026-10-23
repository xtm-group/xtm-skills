"""Tests for the check that only the approved lines of a file changed."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import pytest
from checks.layout import check_layout
from locale_verify import verify

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugin" / "scripts" / "locale_verify.py"
BEFORE = b'{\n  "a": "{nmae} left",\n  "b": "keep"\n}\n'
FIX = (2, "{nmae}", "{name}")


def test_the_approved_edit_gives_no_problem() -> None:
    after = BEFORE.replace(b"{nmae}", b"{name}")
    assert verify(BEFORE, after, [FIX]) == []


def test_no_edit_and_no_approval_gives_no_problem() -> None:
    assert verify(BEFORE, BEFORE, []) == []


def test_a_second_changed_line_is_a_problem() -> None:
    after = BEFORE.replace(b"{nmae}", b"{name}").replace(b"keep", b"kept")
    assert verify(BEFORE, after, [FIX]) == ["line 3: changed, but not as approved"]


def test_an_approved_line_changed_to_other_text_is_a_problem() -> None:
    after = BEFORE.replace(b"{nmae}", b"{nome}")
    assert verify(BEFORE, after, [FIX]) == ["line 2: changed, but not as approved"]


def test_a_crlf_line_turned_into_lf_is_a_problem() -> None:
    before = b'{\r\n  "a": "x"\r\n}\r\n'
    after = b'{\n  "a": "x"\r\n}\r\n'
    assert verify(before, after, []) == ["line 1: the line ending changed"]


def test_a_bom_added_or_removed_is_a_problem() -> None:
    bom = b"\xef\xbb\xbf"
    message = "the byte-order mark was added or removed"
    assert verify(BEFORE, bom + BEFORE, []) == [message]
    assert verify(bom + BEFORE, BEFORE, []) == [message]


def test_a_different_line_count_is_a_problem() -> None:
    assert verify(BEFORE, BEFORE + b"\n", []) == ["the file had 4 lines and now has 5"]
    # a lost final newline is a changed ending
    assert verify(BEFORE, BEFORE[:-1], []) == ["line 4: the line ending changed"]


def test_a_file_that_is_not_valid_utf8_is_a_problem() -> None:
    assert verify(BEFORE, BEFORE + b"\xff", []) == [
        "the edited file is not valid utf-8"
    ]
    assert verify(b"\xff", BEFORE, []) == ["the edited file is not valid utf-8"]


def test_the_encoding_is_a_parameter() -> None:
    before = "é\n".encode("latin-1")
    assert verify(before, "è\n".encode("latin-1"), [(1, "é", "è")], "latin-1") == []
    assert verify(before, before, [], "utf-8") == ["the edited file is not valid utf-8"]


def test_an_approved_line_that_no_longer_holds_its_old_text() -> None:
    assert verify(BEFORE, BEFORE, [(2, "{zzz}", "{name}")]) == [
        "line 2 does not hold the approved old text"
    ]
    assert verify(BEFORE, BEFORE, [(9, "x", "y")]) == [
        "line 9 does not hold the approved old text"
    ]


def test_an_untouched_file_with_bom_crlf_and_non_ascii_text_passes() -> None:
    data = b"\xef\xbb\xbf" + 'a\r\n"é€😀": "x"\r\nlast'.encode("utf-8")
    assert verify(data, data, []) == []


def test_lines_end_at_newline_only() -> None:
    before = "a b\x0cc\x85d\r\ne\n".encode("utf-8")
    after = before.replace(b"e\n", b"f\n")
    assert verify(before, after, [(2, "e", "f")]) == []
    # the U+2028 line is one line: an edit on "line 2" is the next one
    assert verify(before, after, [(3, "e", "f")]) == [
        "line 3 does not hold the approved old text",
        "line 2: changed, but not as approved",
    ]


def test_two_approved_changes_on_one_line_and_on_two_lines() -> None:
    before = b"a {x} {y}\nb {z}\n"
    after = b"a {X} {Y}\nb {Z}\n"
    approved: Sequence[Tuple[int, str, str]] = [
        (1, "{x}", "{X}"),
        (1, "{y}", "{Y}"),
        (2, "{z}", "{Z}"),
    ]
    assert verify(before, after, approved) == []


# the command


def run(
    before: Path, after: Path, approved: List[object]
) -> "subprocess.CompletedProcess[bytes]":
    return subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPT),
            "--before",
            str(before),
            "--after",
            str(after),
            "--approved",
            "-",
        ],
        input=json.dumps(approved).encode("utf-8"),
        capture_output=True,
        check=False,
    )


def test_main_prints_ok_and_never_writes(tmp_path: Path) -> None:
    before = tmp_path / "copy.json"
    after = tmp_path / "en.json"
    before.write_bytes(BEFORE)
    after.write_bytes(BEFORE.replace(b"{nmae}", b"{name}"))
    snapshot = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    proc = run(before, after, [list(FIX)])
    assert (proc.returncode, proc.stdout) == (0, b'{"ok":true}\n')
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == snapshot


def test_main_prints_the_problems_and_exits_1(tmp_path: Path) -> None:
    before = tmp_path / "copy.json"
    after = tmp_path / "en.json"
    before.write_bytes(BEFORE)
    after.write_bytes(BEFORE.replace(b"keep", b"kept"))
    proc = run(before, after, [])
    result = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert result["ok"] is False and result["problems"] == [
        "line 3: changed, but not as approved"
    ]
    assert isinstance(result["error"], str)
    assert after.read_bytes() == BEFORE.replace(b"keep", b"kept")


def test_main_lists_at_most_twenty_problems_each_cut(tmp_path: Path) -> None:
    before = tmp_path / "copy.txt"
    after = tmp_path / "en.txt"
    before.write_bytes(b"x\n" * 40)
    after.write_bytes(b"y\n" * 40)
    result = json.loads(run(before, after, []).stdout)
    assert len(result["problems"]) == 20
    assert all(len(p) <= 100 for p in result["problems"])


def test_main_with_a_missing_file_is_an_error(tmp_path: Path) -> None:
    proc = run(tmp_path / "none", tmp_path / "none2", [])
    assert proc.returncode == 1 and "error" in json.loads(proc.stdout)


# layout


def test_nothing_in_plugin_or_tests_mentions_the_span_writer() -> None:
    word = "span" + "_edit"
    for folder in (REPO / "plugin", REPO / "tests"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in (".py", ".md", ".json"):
                assert word not in path.read_text("utf-8", errors="replace"), path
    assert not (REPO / "plugin" / "scripts" / (word + ".py")).exists()


def test_the_plugin_layout_is_clean() -> None:
    assert check_layout(REPO / "plugin")["findings"] == []
    imports = SCRIPT.read_text("utf-8")
    assert "yaml" not in imports.split("def ")[0]


@pytest.mark.parametrize(
    "module, name",
    [
        ("locale_entries", "Value"),
        ("locale_entries", "Unit"),
        ("locale_entries", "FileError"),
        ("locale_entries", "ParsedFile"),
        ("locale_entries", "NotChecked"),
        ("yaml_reader", "YamlError"),
        ("yaml_reader", "Unsupported"),
        ("xml_reader", "XmlError"),
    ],
)
def test_the_older_model_is_gone(module: str, name: str) -> None:
    assert not hasattr(importlib.import_module(module), name)


def test_an_empty_old_text_is_not_held_by_any_line() -> None:
    assert verify(BEFORE, BEFORE, [(2, "", "x")]) == [
        "line 2 does not hold the approved old text"
    ]


def run_with_stdin(
    tmp_path: Path, payload: bytes, env: Dict[str, str]
) -> "subprocess.CompletedProcess[bytes]":
    before = tmp_path / "before.txt"
    after = tmp_path / "after.txt"
    before.write_bytes("café {x}\n".encode("utf-8"))
    after.write_bytes("café {y}\n".encode("utf-8"))
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--before", str(before)]
        + ["--after", str(after), "--approved", "-"],
        input=payload,
        capture_output=True,
        check=False,
        env={**os.environ, **env},
    )


def test_main_reads_the_changes_as_utf8_whatever_the_console_encoding(
    tmp_path: Path,
) -> None:
    payload = json.dumps([[1, "café {x}", "café {y}"]], ensure_ascii=False)
    proc = run_with_stdin(
        tmp_path, payload.encode("utf-8"), {"PYTHONIOENCODING": "cp1252"}
    )
    assert (proc.returncode, proc.stdout) == (0, b'{"ok":true}\n')


@pytest.mark.parametrize(
    "payload",
    [b'[[1e999, "a", "b"]]', b'[[true, "a", "b"]]', b'[[1.5, "a", "b"]]'],
)
def test_main_accepts_only_integer_line_numbers(tmp_path: Path, payload: bytes) -> None:
    proc = run_with_stdin(tmp_path, payload, {})
    result = json.loads(proc.stdout)
    assert proc.returncode == 1
    assert result["error"] == "the files or the approved changes cannot be read"
