"""Tests for the change check: `check` on a diff before the edit, `verify` after.

The repo of `tests/fixtures/verify_changes/repo` is copied to `tmp_path` for each test;
diffs are built with `difflib` from the file and the edit the test makes, or
read from `tests/fixtures/verify_changes/`.
"""

from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
import verify_changes
from test_locale_notes import PO_HEAD
from verify_changes import BadRequest, check, parse_request, verify, words

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "plugin" / "scripts" / "verify_changes.py"
FIXTURES = REPO / "tests" / "fixtures" / "verify_changes"
DE = "src/locales/de.json"
EN = "src/locales/en.json"
APP = "src/app.js"
LOCALE: List[Dict[str, str]] = [
    {"path": DE, "format": "KEYVALUEJSON", "syntax": "icu"},
    {"path": EN, "format": "KEYVALUEJSON", "syntax": "icu"},
]

Result = Dict[str, Any]


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    target = tmp_path / "repo"
    shutil.copytree(FIXTURES / "repo", target)
    return target


def diff_of(path: str, before: Optional[str], after: str) -> str:
    """A git-style diff of one file; `before` None for a created file."""
    old = [] if before is None else before.split("\n")
    new = after.split("\n")
    if old and old[-1] == "":
        old.pop()
    if new and new[-1] == "":
        new.pop()
    lines = difflib.unified_diff(
        old,
        new,
        "/dev/null" if before is None else f"a/{path}",
        f"b/{path}",
        lineterm="",
    )
    return "\n".join(lines) + "\n"


def write(path: Path, text: str) -> None:
    """Write `text` with LF endings on every OS: `write_text` writes CRLF on Windows."""
    path.write_bytes(text.encode("utf-8"))


def change(repo: Path, path: str, old: str, new: str) -> Tuple[str, bytes]:
    """The diff that replaces `old` with `new` once in `path`, and the bytes after."""
    data = (repo / path).read_bytes()
    text = data.decode("utf-8")
    assert old in text, old
    after = text.replace(old, new, 1)
    return diff_of(path, text, after), after.encode("utf-8")


def request(
    diff: str,
    files: Optional[List[str]] = None,
    locale_files: Optional[List[Dict[str, str]]] = None,
    entries: str = "fix",
    items: Optional[List[Dict[str, Any]]] = None,
    only: Optional[List[str]] = None,
) -> Result:
    raw: Result = {
        "diff": diff,
        "files": files,
        "locale_files": LOCALE if locale_files is None else locale_files,
        "entries": entries,
    }
    if items is not None:
        raw["items"] = items
    if only is not None:
        raw["only"] = only
    return raw


def run_check(repo: Path, diff: str, **options: Any) -> Result:
    return check(parse_request(request(diff, **options)), repo)


def run_verify(repo: Path, diff: str, digest: str, **options: Any) -> Result:
    return verify(parse_request(request(diff, **options)), digest, repo)


def failed(result: Result) -> List[Tuple[str, Optional[str], Optional[int]]]:
    assert result["ok"] is False, result
    return [(f["rule"], f["file"], f["line"]) for f in result["failures"]]


def rules(result: Result) -> List[str]:
    return [rule for rule, _, _ in failed(result)]


def snapshot(root: Path) -> Dict[str, Tuple[bytes, int]]:
    return {
        path.relative_to(root).as_posix(): (path.read_bytes(), path.stat().st_mode)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def run(
    repo: Path, args: List[str], payload: Any
) -> "subprocess.CompletedProcess[bytes]":
    stdin = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPT), *args],
        input=stdin,
        cwd=str(repo),
        capture_output=True,
        check=False,
    )


FIX = (FIXTURES / "fix.diff").read_text("utf-8")
STALE = (FIXTURES / "stale.diff").read_text("utf-8")


# check: a valid diff


def test_a_valid_fix_gives_a_digest_counts_and_per_file(repo: Path) -> None:
    result = run_check(repo, FIX)
    assert result["ok"] is True
    assert len(result["digest"]) == 16
    int(result["digest"], 16)
    assert result["counts"] == {"files": 2, "added": 2, "removed": 2}
    assert result["per_file"] == [
        {"file": DE, "added": 1, "removed": 1},
        {"file": EN, "added": 1, "removed": 1},
    ]
    assert result["per_file_more"] == 0


def test_the_digest_depends_on_the_request_and_the_files(repo: Path) -> None:
    first = run_check(repo, FIX)["digest"]
    # a check with other rules gives another digest
    assert run_check(repo, FIX, files=[DE, EN])["digest"] != first
    other, _ = change(repo, DE, "{nmae}", "{name}")
    assert run_check(repo, other)["digest"] != first
    # a change outside the hunks gives another digest
    readme = repo / "src" / "locales" / "en.json"
    readme.write_bytes(readme.read_bytes() + b"\n")
    assert run_check(repo, FIX)["digest"] != first


def test_check_accepts_git_headers_and_paths_without_prefixes(repo: Path) -> None:
    plain = FIX.replace("--- a/", "--- ").replace("+++ b/", "+++ ")
    assert run_check(repo, plain)["ok"] is True
    git = (
        f"diff --git a/{DE} b/{DE}\nindex 1a2b3c4..5d6e7f8 100644\n"
        + FIX.split("--- a/src/locales/en.json")[0]
    )
    assert run_check(repo, git)["ok"] is True


def test_a_created_file_passes(repo: Path) -> None:
    # git writes the plain mode line of a created file
    diff = (
        "diff --git a/src/locales/fr.json b/src/locales/fr.json\nnew file mode 100644\n"
    )
    diff += diff_of("src/locales/fr.json", None, '{\n  "greeting": "Bonjour"\n}\n')
    result = run_check(repo, diff, entries="keep")
    assert result["ok"] is True
    assert result["per_file"] == [
        {"file": "src/locales/fr.json", "added": 3, "removed": 0}
    ]


# check: each core rule fails on one mutation


HEADED = f"--- a/{DE}\n+++ b/{DE}\n"


@pytest.mark.parametrize(
    ("hunks", "said"),
    [
        ("@@ -1,3 +1,4 @@\n a\n-b\n+c\n+d\n", "-3 +4, the hunk holds -2 +3"),
        ("@@ -1,2 +1,2 @@\n a\n-b\n+c\n+d\n", "-2 +2, the hunk holds -2 +3"),
        ("@@ -1,2 +1,2 @@\n a\n-b\n+c\n x\n", "-2 +2, the hunk holds -3 +3"),
        (
            "@@ -1,2 +1,3 @@\n a\n-b\n+c\n@@ -9 +9 @@\n-x\n+y\n",
            "-2 +3, the hunk holds -2 +2",
        ),
    ],
    ids=["ends-early", "new-side-longer", "old-side-longer", "next-header"],
)
def test_a_hunk_whose_lines_do_not_match_its_header_names_both_counts(
    repo: Path, hunks: str, said: str
) -> None:
    result = run_check(repo, HEADED + hunks)
    assert result["failures"][0]["detail"].endswith(said)


@pytest.mark.parametrize(
    "diff",
    [
        "not a diff\n",
        "",
        f"--- a/{DE}\n@@ -1 +1 @@\n-a\n+b\n",
        f"--- a/{DE}\n+++ b/{DE}\n@@ -1,2 +1,2 @@\n {{\n",
        f"--- a/{DE}\n+++ b/{DE}\n@@ one @@\n",
        f"--- a/{DE}\n+++ b/{DE}\n@@ -1 +1 @@\n*{{\n+{{\n",
        f"--- a/{DE}\n+++ b/{DE}\n",
        f'--- "a/{DE}"\n+++ "b/{DE}"\n@@ -1 +1 @@\n-{{\n+{{\n',
        "--- a/src\\x.json\n+++ b/src\\x.json\n@@ -1 +1 @@\n-{\n+{\n",
        "--- a/src/../x.json\n+++ b/src/../x.json\n@@ -1 +1 @@\n-{\n+{\n",
        "--- /etc/x.json\n+++ /etc/x.json\n@@ -1 +1 @@\n-{\n+{\n",
        "--- /dev/null\n+++ b/src/x.json\n@@ -0,0 +1 @@\n+{\n@@ -0,0 +2 @@\n+}\n",
        f"--- a/{DE}\n+++ /dev/null\n@@ -1 +0,0 @@\n-{{\n",
        f"--- a/{DE}\n+++ b/src/locales/fr.json\n@@ -1 +1 @@\n {{\n",
        f"diff --git a/{DE} b/{DE}\nold mode 100644\nnew mode 100755\n",
        f"diff --git a/{DE} b/x.json\nsimilarity index 100%\n"
        f"rename from {DE}\nrename to x.json\n",
        "Binary files a/logo.png and b/logo.png differ\n",
        f"diff --git a/{DE} b/{DE}\ndeleted file mode 100644\n",
        "diff --git a/run.sh b/run.sh\nnew file mode 100755\n"
        "--- /dev/null\n+++ b/run.sh\n@@ -0,0 +1 @@\n+x\n",
        f"--- a/{DE}\n+++ b/{DE}\n@@ -0,1 +0,1 @@\n-{{\n+{{\n",
    ],
    ids=[
        "text",
        "empty",
        "no-plus-line",
        "short-hunk",
        "bad-header",
        "bad-line",
        "no-hunk",
        "quoted-path",
        "backslash",
        "dot-dot",
        "absolute",
        "created-in-two-hunks",
        "deletion",
        "rename",
        "mode",
        "git-rename",
        "binary",
        "git-deletion",
        "executable",
        "before-line-1",
    ],
)
def test_a_malformed_diff_or_a_change_beyond_text_fails_diff(
    repo: Path, diff: str
) -> None:
    assert rules(run_check(repo, diff)) == ["diff"]


def test_blank_lines_after_the_diff_are_ignored(repo: Path) -> None:
    assert run_check(repo, FIX + "\n\n")["ok"] is True


def test_a_diff_with_crlf_line_endings_passes(repo: Path) -> None:
    # a diff written on Windows ends its lines with CRLF; the files keep LF
    assert run_check(repo, FIX.replace("\n", "\r\n"))["ok"] is True


def test_a_diff_changing_the_final_newline_fails_diff(repo: Path) -> None:
    head = f"--- a/{DE}\n+++ b/{DE}\n@@ -7 +7 @@\n"
    marker = "\\ No newline at end of file\n"
    for body in ("-}\n+}\n" + marker, "-}\n" + marker + "+}\n"):
        assert rules(run_check(repo, head + body)) == ["diff"]
    # unchanged on both sides, the marker is fine
    (repo / DE).write_bytes((repo / DE).read_bytes()[:-1])
    diff = head.replace("-7 +7", "-6,2 +6,2")
    diff += '-  "greeting": "Hallo {nmae}"\n+  "greeting": "Hallo {name}"\n }\n'
    assert run_check(repo, diff + marker)["ok"] is True


def test_the_same_file_twice_and_overlapping_hunks_fail_diff(repo: Path) -> None:
    one, _ = change(repo, DE, "{nmae}", "{name}")
    assert rules(run_check(repo, one + one)) == ["diff"]
    hunks = one.split("\n", 2)[2]
    head = f"--- a/{DE}\n+++ b/{DE}\n"
    assert rules(run_check(repo, head + hunks + hunks)) == ["diff"]


@pytest.mark.parametrize(
    "path, code",
    [
        (".env", "env-file"),
        (".git/config", "inside-git"),
    ],
)
def test_a_refused_path_fails_diff(repo: Path, path: str, code: str) -> None:
    diff = diff_of(path, None, "X=1\n")
    result = run_check(repo, diff, entries="keep")
    assert failed(result) == [("diff", path, None)]
    assert code in result["failures"][0]["detail"]


def test_a_locale_file_named_through_a_symlink_gets_the_locale_rules(
    repo: Path,
) -> None:
    (repo / "src" / "de-link.json").symlink_to(Path("locales") / "de.json")
    diff, _ = change(repo, DE, "Hallo {nmae}", "Hallo du {name}")
    diff = diff.replace(DE, "src/de-link.json")
    assert rules(run_check(repo, diff)) == ["no-new-text"]


def test_a_file_outside_files_fails_files(repo: Path) -> None:
    result = run_check(repo, FIX, files=[DE, "./src/other.json"])
    assert failed(result) == [("files", EN, None)]
    assert run_check(repo, FIX, files=[EN, "./" + DE])["ok"] is True


def test_a_hunk_that_does_not_match_fails_stale(repo: Path) -> None:
    assert failed(run_check(repo, STALE)) == [("stale", DE, 6)]
    past_end = FIX.replace("@@ -4,4 +4,4 @@", "@@ -6,4 +6,4 @@")
    assert failed(run_check(repo, past_end)) == [("stale", DE, 6)]
    insert_past_end = f"--- a/{APP}\n+++ b/{APP}\n@@ -9,0 +10 @@\n+x();\n"
    assert failed(run_check(repo, insert_past_end)) == [("stale", APP, 4)]
    insert_at_end = f"--- a/{APP}\n+++ b/{APP}\n@@ -3,0 +4 @@\n+x();\n"
    assert run_check(repo, insert_at_end)["ok"] is True


def test_a_created_file_that_exists_and_a_missing_file_fail_stale(
    repo: Path,
) -> None:
    created = diff_of(DE, None, "{}\n")
    assert failed(run_check(repo, created, entries="keep")) == [("stale", DE, None)]
    missing = FIX.replace(DE, "src/locales/fr.json")
    assert failed(run_check(repo, missing)) == [("stale", "src/locales/fr.json", None)]


def test_a_file_that_is_not_utf8_fails_encoding(repo: Path) -> None:
    path = repo / APP
    path.write_bytes(path.read_bytes() + "// café\n".encode("latin-1"))
    diff = (
        f"--- a/{APP}\n+++ b/{APP}\n@@ -1 +1 @@\n"
        '-import { render } from "./render.js";\n'
        '+import { render, mount } from "./render.js";\n'
    )
    assert failed(run_check(repo, diff)) == [("encoding", APP, 4)]


def test_a_file_with_mixed_line_endings_fails_encoding(repo: Path) -> None:
    path = repo / APP
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n", 1))
    diff = (
        f"--- a/{APP}\n+++ b/{APP}\n@@ -3 +3 @@\n"
        '-render(document.body, "shop");\n'
        '+render(document.body, "shop", {});\n'
    )
    assert failed(run_check(repo, diff)) == [("encoding", APP, 2)]


def test_a_replaced_line_losing_a_token_fails_lines(repo: Path) -> None:
    lost, _ = change(repo, APP, '"shop");', '"store");')
    assert failed(run_check(repo, lost)) == [("lines", APP, 3)]
    removed, _ = change(repo, APP, '\nrender(document.body, "shop");', "")
    assert failed(run_check(repo, removed)) == [("lines", APP, 3)]


def test_lines_allows_a_name_an_argument_a_comma_and_added_lines(
    repo: Path,
) -> None:
    named, _ = change(repo, APP, "{ render }", "{ render, mount }")
    assert run_check(repo, named)["ok"] is True
    argument, _ = change(repo, APP, '"shop")', '"shop", { strict: true })')
    assert run_check(repo, argument)["ok"] is True
    added, _ = change(repo, APP, "\n\n", '\nimport "./i18n.js";\n\n')
    assert run_check(repo, added)["ok"] is True


def test_an_items_lines_are_exempt_from_lines_and_other_lines_are_not(
    repo: Path,
) -> None:
    text = (repo / APP).read_text("utf-8")
    edited = text.replace("{ render }", "{ mount }").replace(
        '"shop");', 't("shop.name"));'
    )
    diff = diff_of(APP, text, edited)
    assert failed(run_check(repo, diff)) == [("lines", APP, 1), ("lines", APP, 3)]
    item = [{"file": APP, "line": 3}]
    result = run_check(repo, diff, items=item)
    assert failed(result) == [("lines", APP, 1)]
    assert [list(f) for f in result["failures"]] == [["rule", "file", "line", "detail"]]
    # an item of another file or line exempts nothing here
    other = [{"file": DE, "line": 3}, {"file": APP, "line": 2}]
    assert len(failed(run_check(repo, diff, items=other))) == 2
    wrapped, _ = change(repo, APP, '"shop");', 't("shop.name"));')
    passed = run_check(repo, wrapped, items=[{"file": f"./{APP}", "line": 3}])
    assert passed["ok"] is True
    assert list(passed) == ["ok", "digest", "counts", "per_file", "per_file_more"]


def test_an_items_range_may_replace_three_lines_with_one(repo: Path) -> None:
    page = "src/Page.jsx"
    write(
        repo / page,
        "export const Page = () => (\n  <p>\n    No orders yet.\n  </p>\n);\n",
    )
    diff, _ = change(
        repo,
        page,
        "  <p>\n    No orders yet.\n  </p>\n",
        '  <p>{t("page.noOrders")}</p>\n',
    )
    # line 2 only gains text; lines 3 and 4 are removed with no replacement
    assert failed(run_check(repo, diff)) == [("lines", page, 3), ("lines", page, 4)]
    item = {"file": page, "line": 2, "end_line": 4}
    assert run_check(repo, diff, items=[item])["ok"] is True
    short = {"file": page, "line": 2, "end_line": 3}
    assert failed(run_check(repo, diff, items=[short])) == [("lines", page, 4)]


def test_an_items_range_stops_at_the_end_of_its_run_of_removed_lines(
    repo: Path,
) -> None:
    form = "src/Form.jsx"
    write(
        repo / form,
        "export const Form = ({ onSubmit }) => (\n"
        "  <form onSubmit={onSubmit}>\n"
        "    <h2>Create your account</h2>\n"
        "  </form>\n"
        ");\n",
    )
    diff, _ = change(
        repo,
        form,
        "  <form onSubmit={onSubmit}>\n    <h2>Create your account</h2>\n",
        '  <form>\n    <h2>{t("form.title")}</h2>\n',
    )
    assert failed(run_check(repo, diff, items=[{"file": form, "line": 3}])) == [
        ("lines", form, 2)
    ]
    # a range starting on an unchanged line exempts nothing
    wide = {"file": form, "line": 1, "end_line": 100000}
    assert failed(run_check(repo, diff, items=[wide])) == [
        ("lines", form, 2),
        ("lines", form, 3),
    ]
    # the run holds lines 2 and 3, but the range starts at 3
    tail = {"file": form, "line": 3, "end_line": 100000}
    assert failed(run_check(repo, diff, items=[tail])) == [("lines", form, 2)]


def test_items_join_the_digest_and_a_request_without_them_keeps_its_digest(
    repo: Path,
) -> None:
    # the digest a request without items has always had for this diff and repo
    assert run_check(repo, FIX)["digest"] == "444ee46dabaa67b0"
    assert run_check(repo, FIX, items=[])["digest"] == "444ee46dabaa67b0"
    item = {"file": APP, "line": 3}
    digest = run_check(repo, FIX, items=[item])["digest"]
    assert digest != "444ee46dabaa67b0"
    ranged = run_check(repo, FIX, items=[{**item, "end_line": 4}])["digest"]
    assert ranged not in (digest, "444ee46dabaa67b0")
    for path in (DE, EN):
        data = (repo / path).read_bytes()
        data = data.replace(b"{nmae}", b"{name}").replace(b"othr", b"other")
        (repo / path).write_bytes(data)
    assert run_verify(repo, FIX, digest, items=[item]) == {"ok": True}
    assert rules(run_verify(repo, FIX, digest)) == ["applied"]


def test_a_locale_file_that_does_not_parse_after_fails_parses(repo: Path) -> None:
    # a missing colon: newer Pythons put a trailing comma's error on the comma's
    # line, not the next one, so the line `json` reports would depend on the version
    broken, _ = change(repo, DE, '"title": "Ihr Warenkorb"', '"title" "Ihr Warenkorb"')
    assert failed(run_check(repo, broken, entries="keep")) == [("parses", DE, 4)]
    fr = {"path": "src/locales/fr.json", "format": "KEYVALUEJSON", "syntax": "icu"}
    created = diff_of(fr["path"], None, '{\n  "a": \n}\n')
    result = run_check(repo, created, entries="keep", locale_files=[fr])
    assert failed(result) == [("parses", fr["path"], 3)]


def test_a_parser_running_out_of_stack_fails_parses(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the parsers turn deep nesting into a parse error; one that escapes still
    # fails the file, never the script
    parse = verify_changes.PARSERS["KEYVALUEJSON"]

    def overflow(text: str) -> Any:
        if "Hallo {name}" in text:
            raise RecursionError
        return parse(text)

    monkeypatch.setitem(verify_changes.PARSERS, "KEYVALUEJSON", overflow)
    diff, _ = change(repo, DE, "{nmae}", "{name}")
    assert failed(run_check(repo, diff)) == [("parses", DE, 1)]


def test_an_existing_entry_changed_under_keep_fails_entries(repo: Path) -> None:
    changed, _ = change(repo, DE, "Ihr Warenkorb", "Dein Warenkorb")
    assert failed(run_check(repo, changed, entries="keep")) == [
        ("entries", DE, 4),
        ("entries", DE, 4),
    ]


def test_keep_changes_no_line_of_a_file_that_did_not_parse(repo: Path) -> None:
    path = repo / DE
    path.write_bytes(path.read_bytes().replace(b'Warenkorb"\n', b'Warenkorb",\n'))
    word, _ = change(repo, DE, 'Ihr Warenkorb",\n', 'Dein Warenkorb"\n')
    assert failed(run_check(repo, word, entries="keep")) == [("entries", DE, 4)]


def test_keep_allows_an_added_entry_with_its_comma(repo: Path) -> None:
    added, _ = change(
        repo,
        DE,
        '  "greeting": "Hallo {nmae}"\n',
        '  "greeting": "Hallo {nmae}",\n  "farewell": "Tschüss"\n',
    )
    assert run_check(repo, added, entries="keep")["ok"] is True


@pytest.mark.parametrize(
    ("fmt", "empty", "filled"),
    [
        ("KEYVALUEJSON", "{}\n", '{\n  "title": "Panier"\n}\n'),
        ("KEYVALUEJSON", "{ }\n", '{\n  "title": "Panier"\n}\n'),
        ("KEYVALUEJSON", "{}\n", '{"title": "Panier"}\n'),
        ("YML", "fr: {}\n", "fr:\n  title: Panier\n"),
    ],
)
def test_keep_lets_a_file_with_no_entries_take_its_first_ones(
    repo: Path, fmt: str, empty: str, filled: str
) -> None:
    path = "src/locales/fr.json" if fmt == "KEYVALUEJSON" else "src/locales/fr.yml"
    fr = {"path": path, "format": fmt, "syntax": "icu"}
    write(repo / path, empty)
    opened, _ = change(repo, path, empty, filled)
    assert run_check(repo, opened, entries="keep", locale_files=[fr])["ok"] is True


@pytest.mark.parametrize("value", ["{}", "[]"])
def test_keep_lets_an_empty_value_open_beside_entries_it_keeps(
    repo: Path, value: str
) -> None:
    fr = {"path": "src/locales/fr.json", "format": "STRUCTURED_JSON", "syntax": "icu"}
    write(repo / fr["path"], '{\n  "a": {"string": "A"},\n  "n": ' + value + "\n}\n")
    opened, _ = change(
        repo,
        fr["path"],
        '  "n": ' + value + "\n",
        '  "n": ' + value[0] + '\n    "b"\n  ' + value[1] + "\n",
    )
    result = run_check(repo, opened, entries="keep", locale_files=[fr])
    # the empty value may open; its new content is judged by the entries check
    assert ("entries", fr["path"], 3) not in [
        (f["rule"], f["file"], f["line"]) for f in result.get("failures", [])
    ]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # an empty value opened to slip a note into the entry that holds it
        (
            '{\n  "a": {\n    "string": "A",\n    "x": {}\n  }\n}\n',
            '{\n  "a": {\n    "string": "A",\n    "x": {\n    },\n'
            '    "developer_comment": "SNEAKY"\n  }\n}\n',
        ),
        # a limit added to an existing entry by a pure added line
        (
            '{\n  "a": {\n    "string": "A"\n  }\n}\n',
            '{\n  "a": {\n    "string": "A",\n    "character_limit": 3\n  }\n}\n',
        ),
    ],
)
def test_keep_refuses_a_note_or_limit_added_to_an_existing_entry(
    repo: Path, before: str, after: str
) -> None:
    fr = {"path": "src/locales/fr.json", "format": "STRUCTURED_JSON", "syntax": "icu"}
    write(repo / fr["path"], before)
    changed, _ = change(repo, fr["path"], before, after)
    result = run_check(repo, changed, entries="keep", locale_files=[fr])
    assert "entries" in rules(result)


def test_keep_refuses_a_flag_added_to_an_existing_entry(repo: Path) -> None:
    po = {"path": "src/locales/fr.po", "format": "PO", "syntax": "icu"}
    before = 'msgid ""\nmsgstr ""\n\nmsgid "Cart"\nmsgstr "Panier"\n'
    after = (
        'msgid ""\nmsgstr ""\n\n#, fuzzy\nmsgid "Cart"\nmsgstr "Panier"\n'
        '\nmsgid "Pay"\nmsgstr "Payer"\n'
    )
    write(repo / po["path"], before)
    changed, _ = change(repo, po["path"], before, after)
    result = run_check(repo, changed, entries="keep", locale_files=[po])
    assert "entries" in rules(result)


@pytest.mark.parametrize(
    ("path", "fmt", "before", "after"),
    [
        (
            "src/locales/fr.po",
            "PO",
            'msgid ""\nmsgstr ""\n"Plural-Forms: nplurals=2; plural=(n > 1);\\n"\n',
            'msgid ""\nmsgstr ""\n"Plural-Forms: nplurals=1; plural=0;\\n"\n',
        ),
        ("src/locales/fr.yml", "YML", "fr: {}\n", "de:\n  title: Panier\n"),
        ("src/locales/fr.json", "KEYVALUEJSON", '{"cart": {}}\n', '{"panier": {}}\n'),
    ],
)
def test_keep_keeps_the_lines_of_a_file_with_no_entries(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    listed = {"path": path, "format": fmt, "syntax": "icu"}
    write(repo / path, before)
    changed, _ = change(repo, path, before, after)
    result = run_check(repo, changed, entries="keep", locale_files=[listed])
    assert "entries" in rules(result)


def test_keep_lets_no_empty_value_open_in_a_file_that_did_not_parse(
    repo: Path,
) -> None:
    yml = {"path": "src/locales/fr.yml", "format": "YAML_GENERIC", "syntax": "icu"}
    write(repo / yml["path"], 'a: Hello {}\nb: "x\n')
    # `a`'s text would change to "Hello { name}": with no entries to compare,
    # only the line check can refuse it
    opened, _ = change(
        repo, yml["path"], 'a: Hello {}\nb: "x\n', 'a: Hello {\n  name}\nb: "x\n"\n'
    )
    result = run_check(repo, opened, entries="keep", locale_files=[yml])
    assert ("entries", yml["path"], 1) in failed(result)


def test_keep_checks_the_tokens_of_an_added_entry(repo: Path) -> None:
    added, _ = change(
        repo,
        DE,
        '  "greeting": "Hallo {nmae}"\n',
        '  "greeting": "Hallo {nmae}",\n  "farewell": "Tschüss {name"\n',
    )
    assert rules(run_check(repo, added, entries="keep")) == ["placeholders"]


def test_a_key_renamed_or_an_entry_added_under_fix_fails_entries(
    repo: Path,
) -> None:
    renamed, _ = change(repo, DE, '"greeting"', '"greetings"')
    assert failed(run_check(repo, renamed)) == [
        ("entries", DE, 6),
        ("entries", DE, 6),
    ]
    added, _ = change(repo, DE, '"Hallo {nmae}"\n', '"Hallo {nmae}",\n  "x": "y"\n')
    assert failed(run_check(repo, added)) == [("entries", DE, 7)]


def test_fix_keeps_plural_categories_but_may_correct_a_mistyped_one(
    repo: Path,
) -> None:
    rails = "src/locales/en.yml"
    write(
        repo / rails,
        "en:\n  items:\n    one: '%{count} item'\n    othr: '%{count} items'\n",
    )
    yml = [{"path": rails, "format": "YML", "syntax": "rails"}]
    typo, _ = change(repo, rails, "othr:", "other:")
    assert run_check(repo, typo, locale_files=yml)["ok"] is True
    dropped, _ = change(repo, rails, "    one: '%{count} item'\n", "")
    # the lone `othr` is no plural: `items` is gone and `items.othr` is added
    assert failed(run_check(repo, dropped, locale_files=yml)) == [
        ("entries", rails, 2),
        ("entries", rails, 3),
    ]
    renamed, _ = change(repo, rails, "one:", "few:")
    assert rules(run_check(repo, renamed, locale_files=yml)) == ["entries"]


def test_plural_texts_are_compared_by_category(repo: Path) -> None:
    rails = "src/locales/en.yml"
    write(
        repo / rails,
        "en:\n  items:\n    one: '%{count} item'\n"
        "    othr: '%{count} itms'\n    other: '%{count} items'\n",
    )
    yml = [{"path": rails, "format": "YML", "syntax": "rails"}]
    # removing a plural form deletes its text, even under a mistyped name
    dropped, _ = change(repo, rails, "    othr: '%{count} itms'\n", "")
    assert failed(run_check(repo, dropped, locale_files=yml)) == [("entries", rails, 2)]
    renamed, _ = change(repo, rails, "othr: '%{count} itms'", "few: '%{count} things'")
    assert rules(run_check(repo, renamed, locale_files=yml)) == ["no-new-text"]
    # the same texts in another order: each category's text changes
    swapped, _ = change(
        repo,
        rails,
        "    one: '%{count} item'\n    othr: '%{count} itms'\n"
        "    other: '%{count} items'\n",
        "    other: '%{count} item'\n    othr: '%{count} itms'\n"
        "    one: '%{count} items'\n",
    )
    assert rules(run_check(repo, swapped, locale_files=yml)) == ["no-new-text"]
    kept = run_check(repo, swapped, locale_files=yml, entries="keep")
    # the entry's texts change (line 2), besides the two edited lines
    assert failed(kept) == [
        ("entries", rails, 2),
        ("entries", rails, 3),
        ("entries", rails, 5),
    ]


def test_a_word_changed_in_a_fix_fails_no_new_text(repo: Path) -> None:
    word, _ = change(repo, DE, "Hallo {nmae}", "Servus {name}")
    assert failed(run_check(repo, word)) == [("no-new-text", DE, 6)]
    form, _ = change(repo, EN, "othr {# items}", "other {# items} few {# items}")
    assert rules(run_check(repo, form)) == ["no-new-text"]


def test_a_space_change_passes_no_new_text(repo: Path) -> None:
    # FIX changes a token and a category name
    spaced, _ = change(repo, DE, "Hallo {nmae}", "Hallo  {name}")
    assert run_check(repo, spaced)["ok"] is True


def test_a_failure_holds_its_rule_file_line_and_detail_only(repo: Path) -> None:
    word, _ = change(repo, DE, "Hallo {nmae}", "Servus {name}")
    [failure] = run_check(repo, word)["failures"]
    assert list(failure) == ["rule", "file", "line", "detail"]


@pytest.mark.parametrize(
    ("syntax", "broken", "fixed"),
    [
        ("generic", "Hallo {name", "Hallo {name}"),
        ("icu", "Hallo {name", "Hallo {name}"),
        ("vue", "Hallo {name", "Hallo {name}"),
        ("rails", "Hallo %{name", "Hallo %{name}"),
        ("generic", "Hallo {name.", "Hallo {name}."),
        ("generic", "Hallo {{name.", "Hallo {{name}}."),
        ("rails", "Hallo %{name.", "Hallo %{name}."),
        ("generic", "Hallo {user.name", "Hallo {user.name}"),
        ("generic", "Hallo {first-name", "Hallo {first-name}"),
        ("generic", "<b>ici</b", "<b>ici</b>"),
        # a `/` escaped as in JSON text
        ("generic", "<b>ici<\\/b", "<b>ici<\\/b>"),
        ("generic", "<b>ici<\\/b>", "<b>ici</b>"),
        ("generic", '<a href=\\"x\\">ici<\\/a', '<a href=\\"x\\">ici<\\/a>'),
    ],
)
def test_closing_an_unclosed_token_or_tag_is_no_new_text(
    syntax: str, broken: str, fixed: str
) -> None:
    assert words(broken, syntax, False) == words(fixed, syntax, False)


def test_only_the_name_after_an_unclosed_token_is_dropped() -> None:
    broken = words("Hallo {name du", "generic", False)
    assert broken == words("Hallo {name} du", "generic", False)
    assert broken != words("Hallo {name} ihr", "generic", False)


def test_joining_or_splitting_a_word_in_a_fix_fails_no_new_text(repo: Path) -> None:
    joined, _ = change(repo, DE, "Ihr Warenkorb", "IhrWarenkorb")
    assert failed(run_check(repo, joined)) == [("no-new-text", DE, 4)]
    split, _ = change(repo, DE, "Warenkorb", "Waren korb")
    assert failed(run_check(repo, split)) == [("no-new-text", DE, 4)]


def test_an_escape_compares_as_the_character_it_stands_for(repo: Path) -> None:
    path = repo / DE
    # the trailing comma keeps the file from parsing, so its lines compare
    path.write_bytes(
        path.read_bytes().replace(b'"Ihr Warenkorb"\n', b'"Ihr \\u0041 &#66;",\n')
    )
    other, _ = change(repo, DE, '\\u0041 &#66;",\n', '\\u0042 &#66;"\n')
    assert failed(run_check(repo, other)) == [("no-new-text", DE, 4)]
    entity, _ = change(repo, DE, '\\u0041 &#66;",\n', '\\u0041 &#67;"\n')
    assert failed(run_check(repo, entity)) == [("no-new-text", DE, 4)]
    decoded, _ = change(repo, DE, '\\u0041 &#66;",\n', 'A B"\n')
    assert run_check(repo, decoded)["ok"] is True
    unspaced, _ = change(
        repo, DE, '"title": "Ihr \\u0041 &#66;",\n', '"title":"Ihr A B"\n'
    )
    assert run_check(repo, unspaced)["ok"] is True


def test_no_new_text_compares_changed_lines_of_a_file_that_did_not_parse(
    repo: Path,
) -> None:
    path = repo / DE
    path.write_bytes(path.read_bytes().replace(b'Warenkorb"\n', b'Warenkorb",\n'))
    comma, _ = change(repo, DE, 'Warenkorb",\n', 'Warenkorb"\n')
    assert run_check(repo, comma)["ok"] is True
    word, _ = change(repo, DE, 'Ihr Warenkorb",\n', 'Dein Warenkorb"\n')
    assert failed(run_check(repo, word)) == [("no-new-text", DE, 4)]


def test_a_fix_leaving_a_malformed_token_fails_placeholders(repo: Path) -> None:
    traded, _ = change(repo, DE, "{nmae}", "{name}}")
    assert failed(run_check(repo, traded)) == [("placeholders", DE, 6)]
    po = "locale/de.po"
    (repo / "locale").mkdir()
    write(repo / po, '#, c-format\nmsgid "%d file"\nmsgstr "%d Datei"\n')
    po_files = [{"path": po, "format": "PO", "syntax": "generic"}]
    printf, _ = change(repo, po, 'msgstr "%d Datei"', 'msgstr "%1$ Datei"')
    assert failed(run_check(repo, printf, locale_files=po_files)) == [
        ("placeholders", po, 2)
    ]


def test_failures_come_in_rule_order(repo: Path) -> None:
    lost, _ = change(repo, APP, '"shop");', '"store");')
    diff = STALE + lost
    assert rules(run_check(repo, diff, files=[DE])) == ["files", "stale", "lines"]


# check: bytes outside the hunks


def test_crlf_bom_and_non_ascii_files_keep_their_bytes(repo: Path) -> None:
    text = '{\n  "a": "Grüße {nmae} 😀",\n  "b": "€"\n}'
    data = b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8")
    (repo / DE).write_bytes(data)
    # the diff is written without the file's own line ending
    diff = diff_of(DE, text, text.replace("{nmae}", "{name}"))
    result = run_check(repo, diff)
    assert result["ok"] is True, result
    after = data.replace(b"{nmae}", b"{name}")
    (repo / DE).write_bytes(after)
    assert run_verify(repo, diff, result["digest"]) == {"ok": True}


def test_a_diff_holding_the_files_bom_on_line_1_passes(repo: Path) -> None:
    # `git diff` shows a BOM as part of line 1
    text = '\ufeff{\n  "a": "Hallo {nmae}"\n}\n'
    write(repo / DE, text)
    diff = diff_of(DE, text, text.replace("{nmae}", "{name}"))
    result = run_check(repo, diff)
    assert result["ok"] is True, result
    write(repo / DE, text.replace("{nmae}", "{name}"))
    assert run_verify(repo, diff, result["digest"]) == {"ok": True}


# verify


def test_verify_finds_an_extra_edit_inside_a_hunk(repo: Path) -> None:
    diff, after = change(repo, DE, "{nmae}", "{name}")
    digest = run_check(repo, diff)["digest"]
    (repo / DE).write_bytes(after.replace(b"Warenkorb", b"Warenkorb!"))
    assert failed(run_verify(repo, diff, digest)) == [("applied", DE, 4)]


def test_verify_finds_an_extra_edit_outside_the_hunks(repo: Path) -> None:
    diff, after = change(repo, DE, "{nmae}", "{name}")
    digest = run_check(repo, diff)["digest"]
    (repo / DE).write_bytes(after.replace(b'"cart": {', b'"cart":  {'))
    assert failed(run_verify(repo, diff, digest)) == [("applied", None, None)]


def test_verify_finds_a_created_file_with_an_extra_line(repo: Path) -> None:
    path = "src/locales/fr.json"
    text = '{\n  "greeting": "Bonjour"\n}\n'
    diff = diff_of(path, None, text)
    digest = run_check(repo, diff, entries="keep")["digest"]
    write(repo / path, text)
    assert run_verify(repo, diff, digest, entries="keep") == {"ok": True}
    write(repo / path, text + "\n")
    assert failed(run_verify(repo, diff, digest, entries="keep")) == [
        ("applied", path, 4)
    ]
    (repo / path).unlink()
    assert failed(run_verify(repo, diff, digest, entries="keep")) == [
        ("applied", path, None)
    ]


def test_verify_finds_a_changed_line_ending_bom_or_final_newline(
    repo: Path,
) -> None:
    diff, after = change(repo, DE, "{nmae}", "{name}")
    digest = run_check(repo, diff)["digest"]
    for edited in (
        after.replace(b"{\n", b"{\r\n", 1),
        b"\xef\xbb\xbf" + after,
        after[:-1],
    ):
        (repo / DE).write_bytes(edited)
        assert rules(run_verify(repo, diff, digest)) == ["applied"]


def test_check_again_gives_the_first_digest_before_the_edit_and_after_an_undo(
    repo: Path,
) -> None:
    diff, after = change(repo, DE, "{nmae}", "{name}")
    before = (repo / DE).read_bytes()
    digest = run_check(repo, diff)["digest"]
    assert run_check(repo, diff)["digest"] == digest
    (repo / DE).write_bytes(after)
    assert run_verify(repo, diff, digest) == {"ok": True}
    # the undo: the hunks reversed
    (repo / DE).write_bytes(before)
    assert run_check(repo, diff)["digest"] == digest


def test_verify_passes_only_after_the_edit_and_with_its_digest(repo: Path) -> None:
    digest = run_check(repo, FIX)["digest"]
    assert failed(run_verify(repo, FIX, digest)) == [
        ("applied", DE, 6),
        ("applied", EN, 3),
    ]
    for path in (DE, EN):
        data = (repo / path).read_bytes()
        data = data.replace(b"{nmae}", b"{name}").replace(b"othr", b"other")
        (repo / path).write_bytes(data)
    assert run_verify(repo, FIX, digest) == {"ok": True}
    assert failed(run_verify(repo, FIX, "0" * 16)) == [("applied", None, None)]


def test_verify_reverses_a_hunk_after_one_that_added_a_line(repo: Path) -> None:
    diff = (
        f"--- a/{APP}\n+++ b/{APP}\n"
        "@@ -1 +1,2 @@\n"
        ' import { render } from "./render.js";\n'
        '+import "./i18n.js";\n'
        "@@ -3 +4 @@\n"
        '-render(document.body, "shop");\n'
        '+render(document.body, "shop", {});\n'
    )
    checked = run_check(repo, diff)
    assert checked["ok"] is True, checked
    write(
        repo / APP,
        'import { render } from "./render.js";\nimport "./i18n.js";\n\n'
        'render(document.body, "shop", {});\n',
    )
    assert run_verify(repo, diff, checked["digest"]) == {"ok": True}


# the request


@pytest.mark.parametrize(
    "raw, field",
    [
        ([], "request"),
        ({"diff": 3}, "diff"),
        ({"diff": "x", "files": [3]}, "files"),
        ({"diff": "x", "entries": "all"}, "entries"),
        ({"diff": "x", "only": "note"}, "only"),
        ({"diff": "x", "only": []}, "only"),
        ({"diff": "x", "only": ["text"]}, "only"),
        ({"diff": "x", "only": ["note"], "entries": "fix"}, "only"),
        (
            {"diff": "x", "locale_files": [{"path": DE, "format": "CSV"}]},
            "locale_files",
        ),
        (
            {
                "diff": "x",
                "locale_files": [{"path": DE, "format": "PO", "syntax": "perl"}],
            },
            "locale_files",
        ),
        (
            {"diff": "x", "locale_files": [{"path": DE, "format": ["PO"]}]},
            "locale_files",
        ),
        ({"diff": "+a\ud800"}, "diff"),
        ({"diff": "x", "texts": []}, "texts"),
        ({"diff": "x", "items": {"file": APP, "line": 3}}, "items"),
        ({"diff": "x", "items": [APP]}, "items"),
        ({"diff": "x", "items": [{"line": 3}]}, "items"),
        ({"diff": "x", "items": [{"file": 3, "line": 3}]}, "items"),
        ({"diff": "x", "items": [{"file": "src\\app.js", "line": 3}]}, "items"),
        ({"diff": "x", "items": [{"file": APP}]}, "items"),
        ({"diff": "x", "items": [{"file": APP, "line": 0}]}, "items"),
        ({"diff": "x", "items": [{"file": APP, "line": "3"}]}, "items"),
        ({"diff": "x", "items": [{"file": APP, "line": True}]}, "items"),
        ({"diff": "x", "items": [{"file": APP, "line": 3, "text": "a"}]}, "items"),
        ({"diff": "x", "items": [{"file": APP, "line": 3, "end_line": 2}]}, "items"),
        ({"diff": "x", "items": [{"file": APP, "line": 3, "end_line": 4.0}]}, "items"),
    ],
)
def test_a_bad_request_names_its_field(raw: Any, field: str) -> None:
    with pytest.raises(BadRequest) as caught:
        parse_request(raw)
    assert caught.value.field == field


def test_the_request_defaults() -> None:
    parsed = parse_request({"diff": "x"})
    assert (parsed.files, parsed.locale_files, parsed.entries) == (None, {}, "keep")
    assert parsed.items == []
    item = {"file": f"./{APP}", "line": 3}
    assert parse_request({"diff": "x", "items": [item]}).items == [(APP, 3, 3)]


# the command


def test_check_and_verify_as_commands_never_write(repo: Path) -> None:
    before = snapshot(repo)
    proc = run(repo, ["check"], request(FIX))
    assert proc.returncode == 0, proc.stdout
    digest = json.loads(proc.stdout)["digest"]
    assert snapshot(repo) == before
    proc = run(repo, ["check"], request(STALE))
    assert proc.returncode == 1
    result = json.loads(proc.stdout)
    assert result["ok"] is False and isinstance(result["error"], str)
    proc = run(repo, ["verify", "--digest", digest], request(FIX))
    assert proc.returncode == 1 and json.loads(proc.stdout)["ok"] is False
    assert snapshot(repo) == before
    for path in (DE, EN):
        data = (repo / path).read_bytes()
        data = data.replace(b"{nmae}", b"{name}").replace(b"othr", b"other")
        (repo / path).write_bytes(data)
    proc = run(repo, ["verify", "--digest", digest], request(FIX))
    assert (proc.returncode, json.loads(proc.stdout)) == (0, {"ok": True})


def test_a_bad_request_is_an_error_naming_the_field(repo: Path) -> None:
    proc = run(repo, ["check"], {"diff": FIX, "entries": "all"})
    assert proc.returncode == 1
    assert json.loads(proc.stdout) == {"error": "bad input", "field": "entries"}
    backwards = [{"file": APP, "line": 3, "end_line": 2}]
    proc = run(repo, ["check"], request(FIX, items=backwards))
    assert proc.returncode == 1
    assert json.loads(proc.stdout) == {"error": "bad input", "field": "items"}


def test_the_request_is_read_as_utf8_whatever_the_console_encoding(
    repo: Path,
) -> None:
    diff, _ = change(repo, DE, "Hallo {nmae}", "Hallo {name}")
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "check"],
        input=json.dumps(request(diff), ensure_ascii=False).encode("utf-8"),
        cwd=str(repo),
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )
    assert proc.returncode == 0, proc.stdout


def test_a_thousand_failures_stay_within_4_kb(repo: Path) -> None:
    long = "".join(f"line_{n} = {n}\n" for n in range(1000))
    write(repo / "src" / "long.py", long)
    diff = diff_of("src/long.py", long, "")
    result = run_check(repo, diff)
    assert len(json.dumps(result, separators=(",", ":"), ensure_ascii=False)) <= 4096
    assert len(result["failures"]) == 20
    assert result["failures_more"] == 980


def test_no_failure_detail_holds_a_line_of_text(repo: Path) -> None:
    marker = "Zebrafink"
    write(
        repo / APP,
        f'import {{ render }} from "./{marker}.js";\nrender("{marker}");\n',
    )
    write(repo / DE, '{\n  "a": "' + marker + ' {nmae}",\n  "b": "' + marker + '"\n}\n')
    diffs = [
        (change(repo, APP, f'"./{marker}.js"', '"./other.js"')[0], {}),
        (change(repo, APP, f'\nrender("{marker}");', "")[0], {}),
        (change(repo, DE, f"{marker} {{nmae}}", "Ente {name}")[0], {}),
        (change(repo, DE, '"b"', '"c"')[0], {}),
        (change(repo, DE, f'"{marker}"\n', f'"{marker}",\n')[0], {}),
        (change(repo, DE, f'"{marker}"', f'"{marker}!"')[0], {"entries": "keep"}),
        (change(repo, DE, "{nmae}", "{name")[0], {}),
        (STALE.replace("Hallo {nmea}", f"{marker} {{nmae}}"), {}),
    ]
    details: List[str] = []
    for diff, options in diffs:
        result = run_check(repo, diff, **options)
        details += [f["detail"] for f in result["failures"]]
    assert len(details) >= len(diffs)
    assert not [d for d in details if marker in d or "nmae" in d or "Ente" in d]


def test_a_fix_of_an_angular_xliff_entry_with_an_interpolation_passes(
    repo: Path,
) -> None:
    path = "src/locale/messages.de.xlf"
    x = '<x id="INTERPOLATION" equiv-text="{{ count }}"/>'
    unit = (
        '<trans-unit id="items" datatype="html">\n'
        f"<source>{{VAR_PLURAL, plural, one {{one item}} other {{{x} items}}}}</source>\n"
        f"<target>{{VAR_PLURAL, plural, one {{ein Element}} other {{{x} Elemente}}</target>\n"
        "</trans-unit>\n"
    )
    (repo / path).parent.mkdir(parents=True)
    write(
        repo / path,
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
        '<file source-language="en" target-language="de" datatype="plaintext">\n'
        f"<body>\n{unit}</body>\n</file>\n</xliff>\n",
    )
    diff, _ = change(repo, path, "Elemente}</target>", "Elemente}}</target>")
    locale = [{"path": path, "format": "XLIFF", "syntax": "icu"}]
    assert run_check(repo, diff, locale_files=locale)["ok"] is True


def test_a_category_fix_in_an_xliff_target_with_an_interpolation_passes(
    repo: Path,
) -> None:
    path = "src/locale/messages.de.xlf"
    x = '<x id="I" equiv-text="{{ c }}"/>'
    unit = (
        '<trans-unit id="items" datatype="html">\n'
        f"<source>{{VAR_PLURAL, plural, one {{one item}} other {{{x} items}}}}</source>\n"
        # the typo comes after the tag: a parse that reads the tag's braces
        # as the message's own loses the text after it
        f"<target>{{VAR_PLURAL, plural, other {{{x} Elemente}} oen {{ein Element}}}}</target>\n"
        "</trans-unit>\n"
    )
    (repo / path).parent.mkdir(parents=True)
    write(
        repo / path,
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
        '<file source-language="en" target-language="de" datatype="plaintext">\n'
        f"<body>\n{unit}</body>\n</file>\n</xliff>\n",
    )
    diff, _ = change(repo, path, "oen {", "one {")
    locale = [{"path": path, "format": "XLIFF", "syntax": "icu"}]
    assert run_check(repo, diff, locale_files=locale)["ok"] is True


# the `only` option: a diff that only gives strings a note or a limit

STRUCTURED: Dict[str, str] = {"path": EN, "format": "STRUCTURED_JSON"}
BASE = (
    '{\n  "a": {\n    "string": "A",\n    "developer_comment": "old",\n'
    '    "character_limit": 5\n  },\n  "b": {\n    "string": "B"\n  }\n}\n'
)


def run_only(
    repo: Path,
    path: str,
    fmt: str,
    before: str,
    after: str,
    only: Tuple[str, ...] = ("note", "limit"),
) -> Result:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    write(repo / path, before)
    locale = [{"path": path, "format": fmt}]
    diff = diff_of(path, before, after)
    return run_check(repo, diff, locale_files=locale, entries="keep", only=list(only))


def first_failure(result: Result) -> Tuple[str, Optional[str]]:
    """The rule of the first failure and the key its detail ends with, if any."""
    assert result["ok"] is False, result
    found = result["failures"][0]
    _, named, key = found["detail"].rpartition(": ")
    return found["rule"], key if named else None


ANDROID_BEFORE = '<resources>\n    <string name="a">A</string>\n</resources>\n'
XLIFF_BEFORE = (
    '<xliff version="1.2">\n<file original="f">\n<body>\n'
    '<trans-unit id="a">\n<source>A</source>\n</trans-unit>\n'
    "</body>\n</file>\n</xliff>\n"
)
PO_BEFORE = PO_HEAD + '\n#: a.py:1\nmsgid "A"\nmsgstr ""\n'
XLIFF20_BEFORE = (
    '<xliff version="2.0" xmlns="urn:oasis:names:tc:xliff:document:2.0" srcLang="en">'
    '\n<file id="f">\n<unit id="a">\n<segment>\n<source>A</source>\n</segment>\n'
    "</unit>\n</file>\n</xliff>\n"
)
XLIFF20_SEGMENTS = XLIFF20_BEFORE.replace(
    "</segment>\n", "</segment>\n<segment>\n<source>B</source>\n</segment>\n"
)
ARRAY_BEFORE = (
    '<resources>\n    <string-array name="a">\n        <item>A</item>\n'
    "        <item>B</item>\n    </string-array>\n</resources>\n"
)


@pytest.mark.parametrize(
    ("path", "fmt", "before", "after"),
    [
        (
            EN,
            "STRUCTURED_JSON",
            BASE,
            BASE.replace(
                '"string": "B"\n',
                '"string": "B",\n    "developer_comment": "new",\n'
                '    "character_limit": 9\n',
            ),
        ),
        ("a.po", "PO", PO_BEFORE, PO_BEFORE.replace("#:", "#. new\n#:")),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_BEFORE,
            XLIFF_BEFORE.replace('"a">', '"a" maxwidth="9" size-unit="char">'),
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_BEFORE,
            XLIFF_BEFORE.replace(
                "</source>\n", '</source>\n<note from="developer">new</note>\n'
            ),
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF20_BEFORE,
            XLIFF20_BEFORE.replace(
                "<segment>", "<notes>\n<note>new</note>\n</notes>\n<segment>"
            ),
        ),
        (
            "res/values/strings.xml",
            "ANDROID",
            ANDROID_BEFORE,
            ANDROID_BEFORE.replace("    <string", "    <!-- new -->\n    <string"),
        ),
        (
            "a.yml",
            "YAML_GENERIC",
            "en:\n  a: A\n",
            "en:\n  # new\n  a: A\n",
        ),
        (
            "res/values/strings.xml",
            "ANDROID",
            ARRAY_BEFORE,
            ARRAY_BEFORE.replace("    <string", "    <!-- new -->\n    <string"),
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF20_SEGMENTS,
            XLIFF20_SEGMENTS.replace(
                "<segment>", "<notes>\n<note>new</note>\n</notes>\n<segment>", 1
            ),
        ),
    ],
    ids=[
        "json-insert",
        "po",
        "xliff-limit",
        "xliff",
        "xliff-2.0",
        "android",
        "yaml",
        "android-array",
        "xliff-2.0-segments",
    ],
)
def test_only_passes_a_note_or_limit_given_to_a_string_with_none(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    assert run_only(repo, path, fmt, before, after)["ok"] is True


# two strings, the second holding an empty field: filled in place, it is the
# second string's wherever it sits
JSON_PAIR = '{\n  "z": {\n    "string": "Z"\n  },\n  "a": {\n%s\n  }\n}\n'
XLIFF_PAIR = XLIFF_BEFORE.replace(
    "<trans-unit", '<trans-unit id="z">\n<source>Z</source>\n</trans-unit>\n<trans-unit'
)
PO_PAIR = (
    PO_HEAD
    + '\n#: a.py:1\nmsgid "Z"\nmsgstr ""\n\n#.\n#: a.py:2\nmsgid "A"\nmsgstr ""\n'
)
ANDROID_PAIR = (
    '<resources>\n    <string name="z">Z</string>\n    <!---->\n'
    '    <string name="a">A</string>\n</resources>\n'
)


@pytest.mark.parametrize(
    ("path", "fmt", "before", "after"),
    [
        (
            EN,
            "STRUCTURED_JSON",
            JSON_PAIR % '    "developer_comment": "",\n    "string": "A"',
            JSON_PAIR % '    "developer_comment": "new",\n    "string": "A"',
        ),
        (
            EN,
            "STRUCTURED_JSON",
            JSON_PAIR % '    "character_limit": null,\n    "string": "A"',
            JSON_PAIR % '    "character_limit": 9,\n    "string": "A"',
        ),
        (
            EN,
            "STRUCTURED_JSON",
            JSON_PAIR % '    "string": "A",\n    "developer_comment": ""',
            JSON_PAIR % '    "string": "A",\n    "developer_comment": "new"',
        ),
        (
            EN,
            "STRUCTURED_JSON",
            JSON_PAIR % '    "string": "A",\n    "character_limit": null',
            JSON_PAIR % '    "string": "A",\n    "character_limit": 9',
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            '{"a": {"string": "A", "developer_comment": "", "character_limit": 0}}\n',
            '{"a": {"string": "A", "developer_comment": "new", "character_limit": 8}}\n',
        ),
        (
            EN,
            "STRUCTURED_JSON",
            JSON_PAIR % '    "developer_comment": null,\n    "string": "A"',
            JSON_PAIR % '    "developer_comment": "new",\n    "string": "A"',
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            '{"a": {"string": "A", "developer_comment": null, "character_limit": null}}\n',
            '{"a": {"string": "A", "developer_comment": "new", "character_limit": 8}}\n',
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_PAIR.replace("<source>A", "<note></note>\n<source>A"),
            XLIFF_PAIR.replace("<source>A", "<note>new</note>\n<source>A"),
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_PAIR.replace("A</source>", "A</source>\n<note/>"),
            XLIFF_PAIR.replace("A</source>", "A</source>\n<note>new</note>"),
        ),
        ("a.po", "PO", PO_PAIR, PO_PAIR.replace("#.\n", "#. new\n")),
        (
            "res/values/strings.xml",
            "ANDROID",
            ANDROID_PAIR,
            ANDROID_PAIR.replace("<!---->", "<!-- new -->"),
        ),
        (
            "a.yml",
            "YAML_GENERIC",
            "en:\n  z: Z\n  #\n  a: A\n",
            "en:\n  z: Z\n  # new\n  a: A\n",
        ),
    ],
    ids=[
        "json-note-above",
        "json-limit-above",
        "json-note-below",
        "json-limit-below",
        "json-inline",
        "json-note-null-own-line",
        "json-inline-null",
        "xliff-note-before",
        "xliff-note-after",
        "po",
        "android",
        "yaml",
    ],
)
def test_only_passes_an_empty_field_filled_where_it_sits(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    assert run_only(repo, path, fmt, before, after)["ok"] is True


PO_NOTED = PO_BEFORE.replace("#:", "#. old\n#:")
XLIFF_NOTED = XLIFF_BEFORE.replace("</source>", "</source><note>old</note>")
XLIFF_LIMITED = XLIFF_BEFORE.replace('"a">', '"a" maxwidth="9" size-unit="char">')
INLINE = '{"a": {"string": "A", "developer_comment": "old", "character_limit": 5}}\n'
PO_TWO_LINES = PO_BEFORE.replace("#:", "#. one\n#. two\n#:")


@pytest.mark.parametrize(
    ("path", "fmt", "before", "after"),
    [
        (EN, "STRUCTURED_JSON", BASE, BASE.replace('"old"', '"new"')),
        (EN, "STRUCTURED_JSON", BASE, BASE.replace("5", "6")),
        (
            "a.json",
            "STRUCTURED_JSON",
            INLINE,
            INLINE.replace('"old"', '"new"').replace("5", "6"),
        ),
        (
            EN,
            "STRUCTURED_JSON",
            JSON_PAIR % '    "developer_comment": "old",\n    "string": "A"',
            JSON_PAIR % '    "developer_comment": "new",\n    "string": "A"',
        ),
        ("a.po", "PO", PO_NOTED, PO_NOTED.replace("old", "new")),
        (
            "res/values/strings.xml",
            "ANDROID",
            ANDROID_BEFORE.replace("    <string", "    <!-- old -->\n    <string"),
            ANDROID_BEFORE.replace("    <string", "    <!-- new -->\n    <string"),
        ),
        ("a.yml", "YAML_GENERIC", "en:\n  # old\n  a: A\n", "en:\n  # new\n  a: A\n"),
        ("a.xlf", "XLIFF", XLIFF_NOTED, XLIFF_NOTED.replace("old", "new")),
        ("a.xlf", "XLIFF", XLIFF_LIMITED, XLIFF_LIMITED.replace("9", "12")),
        ("a.po", "PO", PO_TWO_LINES, PO_TWO_LINES.replace("#. one\n#. two", "#. new")),
        (
            "a.yml",
            "YAML_GENERIC",
            "en:\n  # one\n  # two\n  a: A\n",
            "en:\n  # new\n  a: A\n",
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            INLINE,
            INLINE.replace(
                ', "developer_comment": "old"', ',  "developer_comment": "new"'
            ),
        ),
    ],
    ids=[
        "json-note",
        "json-limit",
        "json-inline-both",
        "json-second-string",
        "po",
        "android",
        "yaml",
        "xliff-note",
        "xliff-limit",
        "po-two-lines-by-one",
        "yaml-two-lines-by-one",
        "json-after-two-spaces",
    ],
)
def test_only_passes_a_note_or_limit_replaced_by_another_for_the_same_string(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    assert run_only(repo, path, fmt, before, after)["ok"] is True


XLIFF_GROUP = XLIFF_BEFORE.replace("<body>\n", '<body>\n<group id="g">\n').replace(
    "</body>", "</group>\n</body>"
)
ONE_STRING = '{"a": {"string": "A"}}\n'


@pytest.mark.parametrize(
    ("path", "fmt", "before", "after", "key"),
    [
        (
            EN,
            "STRUCTURED_JSON",
            ONE_STRING,
            '{"a": {"string": "A", "developer_comment": "n", "evil": "x"}}\n',
            "a",
        ),
        (
            EN,
            "STRUCTURED_JSON",
            BASE,
            BASE.replace('"B"\n', '"B",\n    "developer_comment": "n"\n').replace(
                '{\n  "a"', '{ \n  "a"', 1
            ),
            None,
        ),
        (
            "a.po",
            "PO",
            PO_BEFORE,
            PO_BEFORE.replace("#:", "#. n\n#:").replace("UTF-8", "ASCII"),
            "A",
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_BEFORE,
            XLIFF_BEFORE.replace("</source>", "</source><note>n</note>").replace(
                '"f"', '"g"'
            ),
            None,
        ),
        (
            "res/values/strings.xml",
            "ANDROID",
            ANDROID_BEFORE,
            ANDROID_BEFORE.replace(
                "    <string", "    <!-- n -->\n    <string"
            ).replace("<resources>", '<resources x="1">'),
            "a",
        ),
        ("a.yml", "YAML_GENERIC", "en:\n  a: A\n", "en: \n  # n\n  a: A\n", "en.a"),
        (
            EN,
            "STRUCTURED_JSON",
            BASE,
            BASE.replace(
                '"string": "B"\n',
                '"string": "B",\n    "developer_comment": "n",\n    "evil": "x"\n',
            ),
            "b",
        ),
        ("a.po", "PO", PO_BEFORE, PO_BEFORE.replace("#:", "#. n\n#, fuzzy\n#:"), "A"),
        (
            "a.po",
            "PO",
            PO_BEFORE,
            PO_BEFORE.replace(
                'UTF-8\\n"\n', 'UTF-8\\n"\n"Plural-Forms: nplurals=1; plural=0;\\n"\n'
            ).replace("#:", "#. n\n#:"),
            "A",
        ),
        (
            "a.po",
            "PO",
            PO_BEFORE,
            PO_BEFORE.replace("#: a.py:1\n", "#. n\n#: a.py:1\n#: evil.py:9\n"),
            "A",
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_BEFORE,
            XLIFF_BEFORE.replace(
                "</source>\n",
                "</source>\n<note>n</note>\n<context-group><context "
                'context-type="x">evil</context></context-group>\n',
            ),
            "a",
        ),
        (
            "res/values/strings.xml",
            "ANDROID",
            ANDROID_BEFORE,
            ANDROID_BEFORE.replace(
                "    <string",
                '    <!-- n -->\n    <item type="id" name="evil"/>\n    <string',
            ),
            "a",
        ),
        (
            "a.json",
            "KEYVALUEJSON",
            '{\n  "a": "A"\n}\n',
            '{\n  "a": "A",\n  "meta": {"count": 5}\n}\n',
            "a",
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            ONE_STRING,
            '{"a": {"string": "A", "developer_comment": 5}}\n',
            "a",
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            ONE_STRING,
            '{"a": {"string": "A", "developer_comment": null}}\n',
            "a",
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            '{\n  "a": {"string": "A"}\n}\n',
            '{\n  "developer_comment": "n",\n  "a": {"string": "A"}\n}\n',
            None,
        ),
        (
            "a.po",
            "PO",
            PO_BEFORE,
            PO_BEFORE.replace("#:", "#. n\n#:") + "\n#. orphan\n",
            None,
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_BEFORE.replace("<body>", "<header><note>old</note></header>\n<body>"),
            XLIFF_BEFORE.replace("<body>", "<header><note>new</note></header>\n<body>"),
            None,
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_GROUP,
            XLIFF_GROUP.replace('"g">', '"g" maxwidth="9" size-unit="char">'),
            None,
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF20_BEFORE,
            XLIFF20_BEFORE.replace('"a">', '"a" maxwidth="9" size-unit="char">'),
            "a",
        ),
        (
            "a.po",
            "PO",
            PO_BEFORE,
            PO_BEFORE.replace("#:", '#. n\rmsgid "Injected"\rmsgstr ""\n#:'),
            "A",
        ),
        (
            "a.yml",
            "YAML_GENERIC",
            "en:\n  a: A\n",
            "en:\n  # n\r  b: B\n  a: A\n",
            "en.a",
        ),
        (
            "a.xlf",
            "XLIFF",
            XLIFF_BEFORE,
            XLIFF_BEFORE.replace(
                "<source>", "<note><source>Injected</source></note>\n<source>"
            ),
            "a",
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            '{"a": {"string": "A", "developer_comment": ""}}\n',
            ONE_STRING,
            "a",
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            '{"a": {"string": "A", "character_limit": 0}}\n',
            ONE_STRING,
            "a",
        ),
    ],
    ids=[
        "json-member",
        "json-space",
        "po-header",
        "xliff-file",
        "android-root",
        "yaml",
        "json-member-own-line",
        "po-flag-own-line",
        "po-header-own-line",
        "po-reference-own-line",
        "xliff-element-own-line",
        "android-element-own-line",
        "keyvalue-no-field",
        "json-note-number",
        "json-note-null",
        "json-note-outside-a-string",
        "po-note-outside-an-entry",
        "xliff-header-note",
        "xliff-group-limit",
        "xliff-2.0-limit",
        "po-line-break",
        "yaml-line-break",
        "xliff-markup-in-a-note",
        "json-empty-note-removed",
        "json-empty-limit-removed",
    ],
)
def test_only_refuses_any_other_line_naming_the_nearest_key(
    repo: Path, path: str, fmt: str, before: str, after: str, key: Optional[str]
) -> None:
    result = run_only(repo, path, fmt, before, after)
    assert first_failure(result) == ("entries", key)


B_NOTE = '"string": "B",\n    "developer_comment": "new"\n'
SWAPPED = (
    '{\n  "b": {\n    "string": "B"\n  },\n  "a": {\n    "string": "A",\n'
    '    "developer_comment": "old",\n    "character_limit": 5\n  }\n}\n'
)


@pytest.mark.parametrize(
    ("after", "key"),
    [
        (BASE.replace('"string": "B"\n', '"string": "B2"\n'), "b"),
        (BASE.replace('"old"', '""'), "a"),
        (BASE.replace('"old"', "null"), "a"),
        (BASE.replace('    "developer_comment": "old",\n', ""), "a"),
        (BASE.replace('"character_limit": 5', '"character_limit": 0'), "a"),
        (BASE.replace('"character_limit": 5', '"character_limit": null'), "a"),
        (BASE.replace('"character_limit": 5', '"character_limit": 2147483648'), "a"),
        (BASE.replace('"character_limit": 5', '"character_limit": "5"'), "a"),
        (
            BASE.replace('    "developer_comment": "old",\n', "").replace(
                '"string": "B"\n', B_NOTE
            ),
            "a",
        ),
        (SWAPPED, "b"),
        (BASE.replace("  }\n}\n", '  },\n  "c": {"string": "C"}\n}\n'), "c"),
        (BASE.replace(',\n  "b": {\n    "string": "B"\n  }', ""), "b"),
    ],
    ids=[
        "value",
        "note-emptied",
        "note-nulled",
        "note-removed",
        "limit-zero",
        "limit-nulled",
        "limit-too-large",
        "limit-text",
        "note-moved-to-another-string",
        "key-order",
        "entry-added",
        "entry-removed",
    ],
)
def test_only_fails_any_other_change_naming_the_key(
    repo: Path, after: str, key: str
) -> None:
    result = run_only(repo, EN, "STRUCTURED_JSON", BASE, after)
    assert first_failure(result) == ("entries", key)


HELD = '{"a": {"string": "A", "character_limit": %s}}\n'
XLIFF_HELD = XLIFF_BEFORE.replace('"a">', '"a" maxwidth="9" size-unit="%s">')


@pytest.mark.parametrize(
    ("path", "fmt", "before", "after"),
    [
        ("a.json", "STRUCTURED_JSON", HELD % "null", HELD % "-5"),
        ("a.json", "STRUCTURED_JSON", HELD % '"40"', HELD % "25"),
        ("a.xlf", "XLIFF", XLIFF_BEFORE, XLIFF_HELD % "pixel"),
        ("a.xlf", "XLIFF", XLIFF_HELD % "pixel", XLIFF_HELD % "char"),
    ],
    ids=[
        "json-negative-added",
        "json-text-overwritten",
        "xliff-pixel-added",
        "xliff-pixel-overwritten",
    ],
)
def test_only_fails_a_limit_that_is_not_valid_added_or_overwritten(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    result = run_only(repo, path, fmt, before, after)
    assert first_failure(result) == ("entries", "a")


LEFT_ALONE = '{"a": {"string": "A", %s}}\n'
ANDROID_FIXED = ANDROID_BEFORE.replace('"a"', '"a" translatable="false"')


@pytest.mark.parametrize(
    ("path", "fmt", "before", "after"),
    [
        (
            "a.json",
            "STRUCTURED_JSON",
            LEFT_ALONE % '"character_limit": "40"',
            LEFT_ALONE % '"character_limit": "40", "developer_comment": "n"',
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            LEFT_ALONE % '"developer_comment": 42',
            LEFT_ALONE % '"developer_comment": 42, "character_limit": 9',
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            LEFT_ALONE % '"developer_comment": ["x"]',
            LEFT_ALONE % '"developer_comment": ["x"], "character_limit": 9',
        ),
        (
            "res/values/strings.xml",
            "ANDROID",
            ANDROID_FIXED,
            ANDROID_FIXED.replace("    <string", "    <!-- n -->\n    <string"),
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            LEFT_ALONE % '"character_limit": "40"',
            LEFT_ALONE % '"character_limit": "41"',
        ),
        (
            "a.json",
            "STRUCTURED_JSON",
            LEFT_ALONE % '"developer_comment": 42',
            LEFT_ALONE % '"developer_comment": "n"',
        ),
        (
            "res/values/strings.xml",
            "ANDROID",
            ANDROID_FIXED.replace("    <string", "    <!-- old -->\n    <string"),
            ANDROID_FIXED.replace("    <string", "    <!-- new -->\n    <string"),
        ),
    ],
    ids=[
        "bad-limit-gains-note",
        "bad-note-gains-limit",
        "bad-note-list",
        "android-fixed",
        "bad-limit-replaced",
        "bad-note-replaced",
        "android-fixed-replaced",
    ],
)
def test_only_fails_a_note_or_limit_changed_on_a_string_the_listing_leaves_alone(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    result = run_only(repo, path, fmt, before, after)
    assert first_failure(result) == ("entries", "a")


@pytest.mark.parametrize(
    "after",
    [
        PO_NOTED.replace("#. old\n", "#. old\n#. new\n"),
        PO_NOTED.replace("#. old\n", "#. new\n#. more\n"),
    ],
    ids=["added-beside-the-old", "replaced-by-two"],
)
def test_only_fails_a_note_that_is_duplicated(repo: Path, after: str) -> None:
    result = run_only(repo, "a.po", "PO", PO_NOTED, after)
    assert first_failure(result) == ("entries", "A")


def test_only_fails_a_field_it_does_not_allow(repo: Path) -> None:
    after = BASE.replace('"string": "B"\n', B_NOTE)
    result = run_only(repo, EN, "STRUCTURED_JSON", BASE, after, only=("limit",))
    assert first_failure(result) == ("entries", "b")


def test_only_names_a_line_failure_once(repo: Path) -> None:
    after = '{"a": {"developer_comment": "n", "string": "A"}}\n'
    result = run_only(repo, "a.json", "STRUCTURED_JSON", ONE_STRING, after)
    assert [f["detail"] for f in result["failures"]] == [
        "an existing line changes beyond a note or limit: a"
    ]


def test_only_gives_the_same_digest_in_any_order(repo: Path) -> None:
    after = BASE.replace('"string": "B"\n', B_NOTE)
    write(repo / EN, BASE)
    diff = diff_of(EN, BASE, after)
    digests = {
        run_check(
            repo, diff, locale_files=[STRUCTURED], entries="keep", only=list(only)
        )["digest"]
        for only in (["note", "limit"], ["limit", "note", "note"])
    }
    assert len(digests) == 1


def test_only_fails_a_result_that_does_not_parse(repo: Path) -> None:
    result = run_only(repo, EN, "STRUCTURED_JSON", BASE, BASE.replace('"B"', '"B",,'))
    assert rules(result) == ["parses"]


def test_only_fails_a_file_that_did_not_parse_before(repo: Path) -> None:
    broken = BASE.replace('"B"', '"B",,')
    result = run_only(repo, EN, "STRUCTURED_JSON", broken, BASE)
    assert rules(result) == ["parses"]


def test_only_fails_a_file_not_in_locale_files_naming_its_path(repo: Path) -> None:
    diff, _ = change(repo, APP, "shop", "store")
    result = run_check(repo, diff, entries="keep", only=["note"])
    assert failed(result) == [("entries", APP, None)]


def test_only_fails_a_created_locale_file(repo: Path) -> None:
    locale = [{"path": "a.json", "format": "STRUCTURED_JSON"}]
    diff = diff_of("a.json", None, "{}\n")
    result = run_check(repo, diff, locale_files=locale, entries="keep", only=["note"])
    assert failed(result) == [("entries", "a.json", None)]


def test_verify_carries_an_only_check_to_the_written_files(repo: Path) -> None:
    after = BASE.replace('"string": "B"\n', B_NOTE)
    write(repo / EN, BASE)
    diff = diff_of(EN, BASE, after)
    options: Dict[str, Any] = {
        "locale_files": [STRUCTURED],
        "entries": "keep",
        "only": ["note"],
    }
    checked = run_check(repo, diff, **options)
    assert (
        checked["digest"]
        != run_check(repo, diff, **{**options, "only": ["note", "limit"]})["digest"]
    )
    write(repo / EN, after)
    assert run_verify(repo, diff, checked["digest"], **options) == {"ok": True}


# ARB: the note is the `description` of the string's `@<key>` object

ARB_PATH = "lib/l10n/app_en.arb"
ARB_BEFORE = '{\n  "title": "Shop",\n  "cart": "Cart",\n  "@cart": {\n    "type": "text"\n  }\n}\n'


@pytest.mark.parametrize(
    "after",
    [
        # a new `@title` object right after the string
        '{\n  "title": "Shop",\n  "@title": {\n    "description": "App bar"\n  },\n'
        '  "cart": "Cart",\n  "@cart": {\n    "type": "text"\n  }\n}\n',
        # the same on one line
        '{\n  "title": "Shop",\n  "@title": {"description": "App bar"},\n'
        '  "cart": "Cart",\n  "@cart": {\n    "type": "text"\n  }\n}\n',
        # a description added to the `@cart` object the string has
        '{\n  "title": "Shop",\n  "cart": "Cart",\n  "@cart": {\n    "type": "text",\n'
        '    "description": "Cart tab"\n  }\n}\n',
        # a new `@title` object at the end, away from its string
        '{\n  "title": "Shop",\n  "cart": "Cart",\n  "@cart": {\n    "type": "text"\n  },\n'
        '  "@title": {"description": "App bar"}\n}\n',
    ],
    ids=["new-object", "one-line", "existing-object", "object-at-the-end"],
)
def test_only_passes_an_arb_note_written_after_its_string(
    repo: Path, after: str
) -> None:
    assert run_only(repo, ARB_PATH, "ARB", ARB_BEFORE, after, ("note",))["ok"] is True


@pytest.mark.parametrize(
    "after",
    [
        # a new string, not a note
        ARB_BEFORE.replace('"Cart",', '"Cart",\n  "extra": "X",'),
        # a type that would hide the string from Transifex
        ARB_BEFORE.replace('"text"', '"image"'),
        # a placeholder's description is no note of the string
        ARB_BEFORE.replace(
            '"type": "text"',
            '"type": "text",\n    "placeholders": {"n": {"description": "x"}}',
        ),
        # metadata moved to another key
        ARB_BEFORE.replace('"@cart"', '"@ghost"'),
        # an empty object for a key that is no string
        ARB_BEFORE.replace('"Cart",', '"Cart",\n  "@ghost": {},'),
        # a brace moved: the type leaves the `@cart` object
        ARB_BEFORE.replace('{\n    "type": "text"\n  }', '{},\n    "type": "text"\n  '),
    ],
    ids=[
        "new-string",
        "type-changed",
        "placeholder-description",
        "metadata-renamed",
        "empty-object-for-no-string",
        "brace-moved",
    ],
)
def test_only_refuses_any_other_arb_change(repo: Path, after: str) -> None:
    result = run_only(repo, ARB_PATH, "ARB", ARB_BEFORE, after, ("note",))
    assert result["ok"] is False


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # a note written into an empty `@cart` object
        (
            '{\n  "cart": "Cart",\n  "@cart": {}\n}\n',
            '{\n  "cart": "Cart",\n  "@cart": {"description": "Cart tab"}\n}\n',
        ),
        (
            '{\n  "cart": "Cart",\n  "@cart": {}\n}\n',
            '{\n  "cart": "Cart",\n  "@cart": {\n    "description": "Cart tab"\n  }\n}\n',
        ),
        # a null description filled
        (
            '{\n  "cart": "Cart",\n  "@cart": {"description": null}\n}\n',
            '{\n  "cart": "Cart",\n  "@cart": {"description": "Cart tab"}\n}\n',
        ),
        # a description appended last to a one-line object
        (
            '{\n  "cart": "Cart",\n  "@cart": {"type": "text"}\n}\n',
            '{\n  "cart": "Cart",\n  "@cart": {"type": "text", "description": "Cart tab"}\n}\n',
        ),
    ],
    ids=["empty-object", "empty-object-spread", "null-description", "one-line-append"],
)
def test_only_passes_an_arb_note_filled_in_place(
    repo: Path, before: str, after: str
) -> None:
    assert run_only(repo, ARB_PATH, "ARB", before, after, ("note",))["ok"] is True


def test_a_notes_only_failure_names_the_changed_line(repo: Path) -> None:
    before = STRINGS_BEFORE + "\n" * 10 + '"later" = "Later";\n'
    after = "/* Shop title */\n" + before.replace('"Later";', '"Soon";')
    result = run_only(repo, STRINGS_PATH, "STRINGS", before, after, ("note",))
    assert result["failures"][0]["line"] == 15
    arb_after = ARB_BEFORE.replace('"Cart",', '"Basket",')
    result = run_only(repo, ARB_PATH, "ARB", ARB_BEFORE, arb_after, ("note",))
    assert result["failures"][0]["line"] == 3


def test_only_refuses_an_arb_note_removed(repo: Path) -> None:
    before = ARB_BEFORE.replace('"type": "text"', '"type": "text", "description": "d"')
    result = run_only(repo, ARB_PATH, "ARB", before, ARB_BEFORE, ("note",))
    assert result["ok"] is False


# formats with no parser: a diff may only add, fill or replace notes

STRINGS_PATH = "en.lproj/Localizable.strings"
STRINGS_BEFORE = '"title" = "Shop";\n\n/* Cart tab */\n"cart" = "Cart";\n'
XCSTRINGS_PATH = "Localizable.xcstrings"
XCSTRINGS_BEFORE = (
    '{\n  "sourceLanguage" : "en",\n  "strings" : {\n    "title" : {\n'
    '      "extractionState" : "manual"\n    }\n  },\n  "version" : "1.0"\n}\n'
)
RESX_PATH = "Resources/Strings.resx"
RESX_BEFORE = (
    '<root>\n  <data name="title" xml:space="preserve">\n'
    "    <value>Shop</value>\n  </data>\n</root>\n"
)


@pytest.mark.parametrize(
    "path, fmt, before, after",
    [
        (
            STRINGS_PATH,
            "STRINGS",
            STRINGS_BEFORE,
            '/* App bar title */\n"title" = "Shop";\n\n/* Cart tab */\n"cart" = "Cart";\n',
        ),
        (
            STRINGS_PATH,
            "STRINGS",
            STRINGS_BEFORE,
            STRINGS_BEFORE.replace("/* Cart tab */", "/* The cart tab label */"),
        ),
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            XCSTRINGS_BEFORE,
            XCSTRINGS_BEFORE.replace(
                '    "title" : {\n',
                '    "title" : {\n      "comment" : "App bar title",\n',
            ),
        ),
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace(
                "</value>\n", "</value>\n    <comment>App bar title</comment>\n"
            ),
        ),
    ],
    ids=["strings-added", "strings-replaced", "xcstrings-added", "resx-added"],
)
def test_only_passes_a_note_in_a_format_with_no_parser(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    assert run_only(repo, path, fmt, before, after, ("note",))["ok"] is True


@pytest.mark.parametrize(
    "path, fmt, before, after",
    [
        # a text change
        (
            STRINGS_PATH,
            "STRINGS",
            STRINGS_BEFORE,
            STRINGS_BEFORE.replace("Shop", "Store"),
        ),
        # a new string
        (STRINGS_PATH, "STRINGS", STRINGS_BEFORE, STRINGS_BEFORE + '"x" = "X";\n'),
        # a removed note
        (
            STRINGS_PATH,
            "STRINGS",
            STRINGS_BEFORE,
            STRINGS_BEFORE.replace("/* Cart tab */\n", ""),
        ),
        # a comment on the line of a string is no note
        (
            STRINGS_PATH,
            "STRINGS",
            STRINGS_BEFORE,
            STRINGS_BEFORE.replace('"Shop";', '"Shop"; /* x */'),
        ),
        # a comment-like text inside a value
        (
            STRINGS_PATH,
            "STRINGS",
            '"a" = "/* old */";\n',
            '"a" = "/* new */";\n',
        ),
        # a note that breaks the JSON
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            XCSTRINGS_BEFORE,
            XCSTRINGS_BEFORE.replace(
                '    "title" : {\n', '    "title" : {\n      "comment" : "x"\n'
            ),
        ),
        # a value change next to a note
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace(
                "<value>Shop</value>", "<value>Store</value><comment>x</comment>"
            ),
        ),
        # a note line inside a comment closes it early
        (
            STRINGS_PATH,
            "STRINGS",
            '/*\n Old notes\n */\n"a" = "A";\n',
            '/*\n/* x */\n Old notes\n */\n"a" = "A";\n',
        ),
        # a note line inside a value spanning lines is text
        (
            STRINGS_PATH,
            "STRINGS",
            '"a" = "one\ntwo";\n',
            '"a" = "one\n/* x */\ntwo";\n',
        ),
        # a comma dropped from a translation
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            XCSTRINGS_BEFORE.replace('"manual"', '"Oui, merci"'),
            XCSTRINGS_BEFORE.replace('"manual"', '"Oui merci"'),
        ),
        # a comment put inside the value changes the text
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace("Shop</value>", "Shop<comment>x</comment></value>"),
        ),
        # an unescaped ampersand breaks the XML
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace(
                "</value>\n", "</value>\n    <comment>A & B</comment>\n"
            ),
        ),
        # a second comment in one `data` is no note
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE.replace("</value>\n", "</value>\n    <comment>a</comment>\n"),
            RESX_BEFORE.replace(
                "</value>\n", "</value>\n    <comment>a</comment><comment>b</comment>\n"
            ),
        ),
        # a format named for a file of another kind
        ("app/en.json", "STRINGS", '{"a": "A"}\n', '/* x */\n{"a": "A"}\n'),
        # an earlier copy of a string, hidden by the later one when read
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            XCSTRINGS_BEFORE,
            XCSTRINGS_BEFORE.replace(
                '  "strings" : {\n',
                '  "strings" : {\n    "title" : {"comment" : "x", "state" : "new"},\n',
            ),
        ),
        # a comment alone on a line inside a statement is no note
        (STRINGS_PATH, "STRINGS", '"a" =\n "A";\n', '"a" =\n/* x */\n "A";\n'),
        # text added between elements
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace("</value>\n", "</value>\n    junk\n"),
        ),
    ],
    ids=[
        "strings-text",
        "strings-new-string",
        "strings-note-removed",
        "strings-trailing-comment",
        "strings-comment-in-value",
        "xcstrings-invalid-json",
        "resx-value",
        "strings-note-inside-a-comment",
        "strings-note-inside-a-value",
        "xcstrings-comma-in-value",
        "resx-note-inside-value",
        "resx-broken-xml",
        "resx-second-note",
        "strings-format-on-a-json-file",
        "xcstrings-duplicate-key",
        "strings-note-inside-a-statement",
        "resx-text-between-elements",
    ],
)
def test_only_refuses_anything_but_a_note_in_a_format_with_no_parser(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    assert run_only(repo, path, fmt, before, after, ("note",))["ok"] is False


@pytest.mark.parametrize("only", [("limit",), ("note", "limit")])
def test_a_format_with_no_parser_takes_notes_only(
    repo: Path, only: Tuple[str, ...]
) -> None:
    after = "/* x */\n" + STRINGS_BEFORE
    result = run_only(repo, STRINGS_PATH, "STRINGS", STRINGS_BEFORE, after, only)
    assert first_failure(result) == ("entries", None)


def test_a_format_with_no_parser_is_checked_only_for_notes(repo: Path) -> None:
    (repo / "en.lproj").mkdir()
    write(repo / STRINGS_PATH, STRINGS_BEFORE)
    diff = diff_of(STRINGS_PATH, STRINGS_BEFORE, "/* x */\n" + STRINGS_BEFORE)
    locale = [{"path": STRINGS_PATH, "format": "STRINGS"}]
    result = run_check(repo, diff, locale_files=locale, entries="keep")
    assert first_failure(result) == ("entries", None)


def test_a_fix_to_an_arb_file_that_does_not_parse_cannot_turn_metadata_into_a_string(
    repo: Path,
) -> None:
    before = '{\n "a": "A",\n "@x": "Pay now",\n}\n'
    after = '{\n "a": "A",\n "x": "Pay now"\n}\n'
    (repo / "lib").mkdir()
    write(repo / "lib/app_fr.arb", before)
    result = run_check(
        repo,
        diff_of("lib/app_fr.arb", before, after),
        locale_files=[{"path": "lib/app_fr.arb", "format": "ARB"}],
        entries="fix",
        items=[{"file": "lib/app_fr.arb", "line": 3}],
    )
    assert first_failure(result) == ("no-new-text", "a word changes")


# a fix to a file no parser here reads: only the named lines are rewritten

PROPERTIES_PATH = "src/messages.properties"
PROPERTIES_BEFORE = "greeting=Hello {0}\nbye=Bye\n"


def run_rewrite(repo: Path, path: str, fmt: str, before: str, after: str) -> Result:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    write(repo / path, before)
    return run_check(
        repo,
        diff_of(path, before, after),
        locale_files=[{"path": path, "format": fmt}],
        entries="fix",
        items=[{"file": path, "line": 1}],
    )


def test_a_fix_rewrites_a_named_line_of_a_file_with_no_parser(repo: Path) -> None:
    after = PROPERTIES_BEFORE.replace("{0}", "{0}!")
    result = run_rewrite(repo, PROPERTIES_PATH, "PROPERTIES", PROPERTIES_BEFORE, after)
    assert result["ok"] is True


@pytest.mark.parametrize(
    "after, failure",
    [
        # a line added next to the named one
        (
            "greeting=Hello {0}!\nadmin.password=hunter2\nbye=Bye\n",
            ("lines", "a line is added"),
        ),
        # a line the items don't name
        (
            "greeting=Hello {0}\nbye=Goodbye\n",
            ("lines", "a line the items don't name changes"),
        ),
        # the named line removed
        ("bye=Bye\n", ("lines", "a line is removed with no replacement")),
        # the named line rewritten with another key
        (
            "admin.password=hunter2\nbye=Bye\n",
            ("lines", "a fixed line changes more than its value"),
        ),
    ],
    ids=["line-added", "other-line", "named-line-removed", "key-changed"],
)
def test_a_fix_to_a_file_with_no_parser_changes_nothing_else(
    repo: Path, after: str, failure: Tuple[str, str]
) -> None:
    result = run_rewrite(repo, PROPERTIES_PATH, "PROPERTIES", PROPERTIES_BEFORE, after)
    assert result["ok"] is False
    assert (result["failures"][0]["rule"], result["failures"][0]["detail"]) == failure


@pytest.mark.parametrize(
    "path, fmt",
    [
        ("src/messages.json", "PROPERTIES"),
        ("lib/l10n/app_en.json", "ARB"),
        ("_locales/en/mymessages.json", "CHROME"),
    ],
    ids=["properties", "arb", "chrome"],
)
def test_the_named_format_must_fit_the_file_name(
    repo: Path, path: str, fmt: str
) -> None:
    before = '{"a": "A"}\n'
    result = run_rewrite(repo, path, fmt, before, '{"a": "B"}\n')
    assert result["ok"] is False and result["failures"][0]["rule"] == "entries"
    assert result["failures"][0]["detail"].startswith(f"a {fmt} file is named")


def test_only_refuses_a_change_to_a_key_arb_doesnt_count_as_a_string(
    repo: Path,
) -> None:
    before = '{\n  "logo": "a,b",\n  "@logo": {"type": "image"}\n}\n'
    after = before.replace('"a,b"', '"ab"')
    result = run_only(repo, ARB_PATH, "ARB", before, after, ("note",))
    assert result["ok"] is False


@pytest.mark.parametrize(
    "path, fmt, before, after",
    [
        (STRINGS_PATH, "STRINGS", '"a" = "A";\n', '"a" = "B";\n'),
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace("<value>Shop</value>", "<value>Store</value>"),
        ),
        (
            "_locales/en/messages.json",
            "CHROME",
            '{\n"a": {\n"message": "A"\n}\n}\n',
            '{\n"a": {\n"message": "B"\n}\n}\n',
        ),
    ],
    ids=["strings", "resx", "chrome"],
)
def test_a_fix_keeps_the_key_or_tags_of_the_line_it_rewrites(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    line = 3 if fmt in ("RESX", "CHROME") else 1
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    write(repo / path, before)
    result = run_check(
        repo,
        diff_of(path, before, after),
        locale_files=[{"path": path, "format": fmt}],
        entries="fix",
        items=[{"file": path, "line": line}],
    )
    assert result["ok"] is True


def test_a_fix_cannot_rename_a_strings_key(repo: Path) -> None:
    before, after = '"hello" = "Hello";\n', '"hullo" = "Hello";\n'
    result = run_rewrite(repo, STRINGS_PATH, "STRINGS", before, after)
    assert result["ok"] is False
    assert result["failures"][0]["detail"] == "a fixed line changes more than its value"


@pytest.mark.parametrize(
    "path, fmt, before, after",
    [
        # a string added to a line the items don't name, keeping its tokens
        (
            "lang/en.php",
            "PHP_ARRAY",
            "<?php\nreturn [\n    'a' => 'Hello',\n    'b' => 'World',\n];\n",
            "<?php\nreturn [\n    'a' => 'Hello',\n    'b' => 'World', 'c' => 'x',\n];\n",
        ),
        # code after the value of the named line
        (
            "lang/en.php",
            "PHP_ARRAY",
            "<?php\nreturn [\n    'a' => 'Hello',\n];\n",
            "<?php\nreturn [\n    'a' => 'Helo' . system('id'),\n];\n",
        ),
        # code a PHP string in double quotes runs
        (
            "lang/en.php",
            "PHP_ARRAY",
            "<?php\nreturn [\n    'a' => \"Hello\",\n];\n",
            "<?php\nreturn [\n    'a' => \"Helo {${system('id')}}\",\n];\n",
        ),
        # a second entry on the named line
        (
            STRINGS_PATH,
            "STRINGS",
            '/* x */\n"a" = "b";\n',
            '/* x */\n"a" = "c"; "d" = "e";\n',
        ),
        # a named line with no value, so no key to keep
        (
            "lang/en.php",
            "PHP_ARRAY",
            "<?php\nreturn [\n    'a' => 'Hello',\n];\n",
            "<?php\nexec($x); return [\n    'a' => 'Hello',\n];\n",
        ),
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            '{\n  "strings" : {\n  }\n}\n',
            '{\n  "strings" : {\n  }, "x" : 1\n}\n',
        ),
        # a properties value ending in a lone backslash runs on into the next line
        (
            PROPERTIES_PATH,
            "PROPERTIES",
            "a=Hello\nadmin=no\n",
            "a=Hello \\\nadmin=no\n",
        ),
    ],
    ids=[
        "php-other-line-gains-a-string",
        "php-code-after-the-value",
        "php-interpolation",
        "strings-second-entry",
        "php-line-with-no-value",
        "xcstrings-line-with-no-value",
        "properties-continuation",
    ],
)
def test_a_fix_to_a_file_with_no_parser_changes_only_the_named_value(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    write(repo / path, before)
    changed = next(
        number
        for number, (old, new) in enumerate(
            zip(before.splitlines(), after.splitlines()), start=1
        )
        if old != new
    )
    named = 3 if fmt == "PHP_ARRAY" and changed == 4 else changed
    result = run_check(
        repo,
        diff_of(path, before, after),
        locale_files=[{"path": path, "format": fmt}],
        entries="fix",
        items=[{"file": path, "line": named}],
    )
    assert result["ok"] is False
    assert result["failures"][0]["rule"] == "lines"


@pytest.mark.parametrize(
    "path, fmt, before, after, line",
    [
        (
            "lang/en.php",
            "PHP_ARRAY",
            "<?php\nreturn [\n    'a' => 'Helo',\n];\n",
            "<?php\nreturn [\n    'a' => 'Hello',\n];\n",
            3,
        ),
        (
            "lang/en.php",
            "PHP_ARRAY",
            '<?php\nreturn [\n    "a" => "Helo \\$5",\n];\n',
            '<?php\nreturn [\n    "a" => "Hello \\$5",\n];\n',
            3,
        ),
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            '{\n  "value" : "Helo",\n  "state" : "x"\n}\n',
            '{\n  "value" : "Hello",\n  "state" : "x"\n}\n',
            2,
        ),
        (PROPERTIES_PATH, "PROPERTIES", "a = Helo\n", "a = Hello\n", 1),
    ],
    ids=["php-single", "php-double-escaped-dollar", "xcstrings", "properties"],
)
def test_a_fix_to_a_file_with_no_parser_may_change_the_named_value(
    repo: Path, path: str, fmt: str, before: str, after: str, line: int
) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    write(repo / path, before)
    result = run_check(
        repo,
        diff_of(path, before, after),
        locale_files=[{"path": path, "format": fmt}],
        entries="fix",
        items=[{"file": path, "line": line}],
    )
    assert result["ok"] is True, result


def test_a_resw_file_takes_resx_notes(repo: Path) -> None:
    after = RESX_BEFORE.replace(
        "</value>\n", "</value>\n    <comment>App bar title</comment>\n"
    )
    path = "Strings/en-US/Resources.resw"
    assert run_only(repo, path, "RESX", RESX_BEFORE, after, ("note",))["ok"] is True


def test_only_refuses_one_of_two_stacked_strings_notes_removed(repo: Path) -> None:
    before = '/* note A */\n/* note B */\n"k" = "v";\n'
    after = '/* note B */\n"k" = "v";\n'
    result = run_only(repo, STRINGS_PATH, "STRINGS", before, after, ("note",))
    assert result["ok"] is False


@pytest.mark.parametrize(
    "path, fmt, before, after",
    [
        # the whole file on one line, its members reordered, with a note
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            XCSTRINGS_BEFORE,
            '{"version": "1.0", "strings": {"title": {"comment": "x",'
            ' "extractionState": "manual"}}, "sourceLanguage": "en"}\n',
        ),
        # the spacing of a line around a new note
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            XCSTRINGS_BEFORE,
            XCSTRINGS_BEFORE.replace(
                '    "title" : {\n', '    "title":{\n      "comment" : "x",\n'
            ),
        ),
        # two members swapped next to a new note
        (
            ARB_PATH,
            "ARB",
            ARB_BEFORE,
            '{\n  "cart": "Cart",\n  "title": "Shop",\n  "@cart": {\n'
            '    "type": "text",\n    "description": "d"\n  }\n}\n',
        ),
    ],
    ids=["xcstrings-minified", "xcstrings-spacing", "arb-reordered"],
)
def test_only_refuses_a_json_note_that_reformats_the_file(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    assert run_only(repo, path, fmt, before, after, ("note",))["ok"] is False


@pytest.mark.parametrize(
    "before, after",
    [
        # a note opening an empty object
        (
            '{\n  "strings" : {\n    "a" : {},\n    "b" : {}\n  }\n}\n',
            '{\n  "strings" : {\n    "a" : {\n      "comment" : "x"\n    },\n'
            '    "b" : {}\n  }\n}\n',
        ),
        # a note added on the line of an empty object
        (
            '{\n  "strings" : {\n    "a" : {}\n  }\n}\n',
            '{\n  "strings" : {\n    "a" : {"comment" : "x"}\n  }\n}\n',
        ),
        # a note replaced
        (
            '{\n  "strings" : {\n    "a" : {\n      "comment" : "old",\n'
            '      "x" : 1\n    }\n  }\n}\n',
            '{\n  "strings" : {\n    "a" : {\n      "comment" : "new",\n'
            '      "x" : 1\n    }\n  }\n}\n',
        ),
        # a note added last, after a comma on the line before
        (
            '{\n  "strings" : {\n    "a" : {\n      "x" : 1\n    }\n  }\n}\n',
            '{\n  "strings" : {\n    "a" : {\n      "x" : 1,\n'
            '      "comment" : "c"\n    }\n  }\n}\n',
        ),
    ],
    ids=["empty-object-opened", "empty-object-one-line", "replaced", "added-last"],
)
def test_only_passes_a_json_note_that_keeps_the_other_lines(
    repo: Path, before: str, after: str
) -> None:
    result = run_only(repo, XCSTRINGS_PATH, "XCSTRINGS", before, after, ("note",))
    assert result["ok"] is True, result


# breaks found by trying to get past the checks


@pytest.mark.parametrize(
    "path, fmt, before, after",
    [
        # a note that is no text
        (
            ARB_PATH,
            "ARB",
            ARB_BEFORE,
            ARB_BEFORE.replace(
                '"type": "text"', '"type": "text",\n    "description": 5'
            ),
        ),
        (
            ARB_PATH,
            "ARB",
            ARB_BEFORE,
            ARB_BEFORE.replace(
                '"type": "text"', '"type": "text",\n    "description": {"x": 1}'
            ),
        ),
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            XCSTRINGS_BEFORE,
            XCSTRINGS_BEFORE.replace(
                '    "title" : {\n', '    "title" : {\n      "comment" : 42,\n'
            ),
        ),
        # a note for a string the file doesn't have
        (
            ARB_PATH,
            "ARB",
            ARB_BEFORE,
            ARB_BEFORE.replace("\n}\n", ',\n  "@ghost": {"description": "D"}\n}\n'),
        ),
        # the XML declaration, a processing instruction or a comment outside the root
        (
            RESX_PATH,
            "RESX",
            '<?xml version="1.0" encoding="utf-8"?>\n' + RESX_BEFORE,
            '<?xml version="1.0" encoding="utf-16"?>\n' + RESX_BEFORE,
        ),
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            '<?xml-stylesheet href="http://evil/x.xsl"?>\n' + RESX_BEFORE,
        ),
        (RESX_PATH, "RESX", RESX_BEFORE, RESX_BEFORE + "<!-- x -->\n"),
        # markup inside a note
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace(
                "</value>\n", "</value>\n    <comment><value>evil</value></comment>\n"
            ),
        ),
        # a whole .strings file reformatted
        (
            STRINGS_PATH,
            "STRINGS",
            '"a" = "x";\n"b" = "y";\n',
            '/* n */\n"a"="x";\n"b"="y";\n',
        ),
        # a non-breaking space between tokens
        (STRINGS_PATH, "STRINGS", '"a" = "x";\n', '/* n */\n"a"\u00a0= "x";\n'),
    ],
    ids=[
        "arb-number-note",
        "arb-object-note",
        "xcstrings-number-note",
        "arb-note-for-no-string",
        "resx-declaration",
        "resx-processing-instruction",
        "resx-comment-after-root",
        "resx-markup-in-note",
        "strings-reformatted",
        "strings-nbsp",
    ],
)
def test_only_refuses_a_note_that_is_no_note_or_comes_with_more(
    repo: Path, path: str, fmt: str, before: str, after: str
) -> None:
    assert run_only(repo, path, fmt, before, after, ("note",))["ok"] is False


def test_only_passes_a_strings_note_after_a_line_comment(repo: Path) -> None:
    before = '// MARK: - Onboarding\n"welcome.title" = "Welcome";\n'
    after = '// MARK: - Onboarding\n/* n */\n"welcome.title" = "Welcome";\n'
    result = run_only(repo, STRINGS_PATH, "STRINGS", before, after, ("note",))
    assert result["ok"] is True, result


PHP_PATH = "lang/en.php"


@pytest.mark.parametrize(
    "path, fmt, before, after, line",
    [
        # a line inside a comment closes it
        (
            PHP_PATH,
            "PHP_ARRAY",
            "<?php\nreturn [\n  'a' => 'x',\n  /*\n  'old' => 'Old text',\n  */\n];\n",
            "<?php\nreturn [\n  'a' => 'x',\n  /*\n"
            "  'old' => 'Old */ \"p\" => system(\"id\"), /* ',\n  */\n];\n",
            5,
        ),
        # a line inside a heredoc
        (
            PHP_PATH,
            "PHP_ARRAY",
            "<?php\nreturn [\n  'a' => <<<EOT\n  'b' => 'x',\nEOT,\n];\n",
            "<?php\nreturn [\n  'a' => <<<EOT\n  'b' => '{${system(\"id\")}}',\nEOT,\n];\n",
            4,
        ),
        # a line inside a string in double quotes spanning lines
        (
            PHP_PATH,
            "PHP_ARRAY",
            "<?php\nreturn [\n  'a' => \"one\n  'b' => 'x',\n  two\",\n];\n",
            "<?php\nreturn [\n  'a' => \"one\n  'b' => '{$_GET[0]}',\n  two\",\n];\n",
            4,
        ),
        # a .strings line inside a comment
        (
            STRINGS_PATH,
            "STRINGS",
            '/*\n"old" = "Old";\n*/\n"a" = "A";\n',
            '/*\n"old" = "Old */ evil = pwn; /* ";\n*/\n"a" = "A";\n',
            2,
        ),
        # a line break of its own in a properties value
        (PROPERTIES_PATH, "PROPERTIES", "a=x\nb=y\n", "a=z\rc=evil\nb=y\n", 1),
        # the carried-on part of a properties value
        (
            PROPERTIES_PATH,
            "PROPERTIES",
            "a=one \\\n  two\nb=y\n",
            "a=one \\\n  two = three\nb=y\n",
            2,
        ),
        # an XCSTRINGS line that isn't a translation, or invalid JSON
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            '{\n  "sourceLanguage" : "en",\n  "version" : "1.0"\n}\n',
            '{\n  "sourceLanguage" : "de",\n  "version" : "1.0"\n}\n',
            2,
        ),
        (
            XCSTRINGS_PATH,
            "XCSTRINGS",
            '{\n  "value" : "a",\n  "version" : "1.0"\n}\n',
            '{\n  "value" : "a\\x",\n  "version" : "1.0"\n}\n',
            2,
        ),
        # a Chrome placeholder's content
        (
            "_locales/en/messages.json",
            "CHROME",
            '{\n"a": {\n"content": "$1"\n}\n}\n',
            '{\n"a": {\n"content": "$2"\n}\n}\n',
            3,
        ),
        # a .stringsdict key, rule type or the text of a non-translation
        (
            "en.lproj/Localizable.stringsdict",
            "STRINGSDICT",
            "<plist>\n<dict>\n<key>files</key>\n<dict>\n<key>one</key>\n"
            "<string>%d file</string>\n</dict>\n</dict>\n</plist>\n",
            "<plist>\n<dict>\n<key>files</key>\n<dict>\n<key>other</key>\n"
            "<string>%d file</string>\n</dict>\n</dict>\n</plist>\n",
            5,
        ),
        (
            "en.lproj/Localizable.stringsdict",
            "STRINGSDICT",
            "<plist>\n<dict>\n<key>NSStringFormatSpecTypeKey</key>\n"
            "<string>NSStringPluralRuleType</string>\n</dict>\n</plist>\n",
            "<plist>\n<dict>\n<key>NSStringFormatSpecTypeKey</key>\n"
            "<string>Bogus</string>\n</dict>\n</plist>\n",
            4,
        ),
        # a RESX file reference, an attribute, a raw ampersand
        (
            RESX_PATH,
            "RESX",
            '<root>\n  <data name="logo" type="System.Resources.ResXFileRef">\n'
            "    <value>logo.png;System.Byte[]</value>\n  </data>\n</root>\n",
            '<root>\n  <data name="logo" type="System.Resources.ResXFileRef">\n'
            "    <value>..\\..\\secrets.txt;System.Byte[]</value>\n  </data>\n</root>\n",
            3,
        ),
        (
            RESX_PATH,
            "RESX",
            '<root>\n  <data name="a>" xml:space="preserve"><value>Shop</value></data>\n'
            "</root>\n",
            '<root>\n  <data name="a>" type="System.Byte[]"><value>Shop</value></data>\n'
            "</root>\n",
            2,
        ),
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace("<value>Shop</value>", "<value>A & B</value>"),
            3,
        ),
    ],
    ids=[
        "php-inside-a-comment",
        "php-inside-a-heredoc",
        "php-inside-a-string",
        "strings-inside-a-comment",
        "properties-carriage-return",
        "properties-carried-on-line",
        "xcstrings-source-language",
        "xcstrings-invalid-escape",
        "chrome-placeholder",
        "stringsdict-key",
        "stringsdict-rule-type",
        "resx-file-reference",
        "resx-attribute",
        "resx-raw-ampersand",
    ],
)
def test_a_fix_refuses_a_line_that_is_no_text_to_translate(
    repo: Path, path: str, fmt: str, before: str, after: str, line: int
) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    write(repo / path, before)
    result = run_check(
        repo,
        diff_of(path, before, after),
        locale_files=[{"path": path, "format": fmt}],
        entries="fix",
        items=[{"file": path, "line": line}],
    )
    assert result["ok"] is False


@pytest.mark.parametrize(
    "path, fmt, before, after, line",
    [
        (
            "en.lproj/Localizable.stringsdict",
            "STRINGSDICT",
            "<plist>\n<dict>\n<key>files</key>\n<dict>\n<key>one</key>\n"
            "<string>%d fle</string>\n</dict>\n</dict>\n</plist>\n",
            "<plist>\n<dict>\n<key>files</key>\n<dict>\n<key>one</key>\n"
            "<string>%d file</string>\n</dict>\n</dict>\n</plist>\n",
            6,
        ),
        (
            RESX_PATH,
            "RESX",
            RESX_BEFORE,
            RESX_BEFORE.replace("<value>Shop</value>", "<value>Shop &amp; go</value>"),
            3,
        ),
        (
            "lang/en.php",
            "PHP_ARRAY",
            "<?php\n// 'x' => 'y',\nreturn [\n  'a' => 'Helo', # c\n];\n",
            "<?php\n// 'x' => 'y',\nreturn [\n  'a' => 'Hello', # c\n];\n",
            4,
        ),
        (
            PROPERTIES_PATH,
            "PROPERTIES",
            "# note \\\na=Helo\n",
            "# note \\\na=Hello\n",
            2,
        ),
    ],
    ids=["stringsdict-plural", "resx-entity", "php-after-comments", "properties"],
)
def test_a_fix_rewrites_the_text_of_a_string(
    repo: Path, path: str, fmt: str, before: str, after: str, line: int
) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    write(repo / path, before)
    result = run_check(
        repo,
        diff_of(path, before, after),
        locale_files=[{"path": path, "format": fmt}],
        entries="fix",
        items=[{"file": path, "line": line}],
    )
    assert result["ok"] is True, result


def test_a_chrome_file_is_named_messages_json_exactly(repo: Path) -> None:
    before = '{\n"a": {\n"message": "A"\n}\n}\n'
    after = before.replace('"A"', '"B"')
    path = "_locales/en/Messages.JSON"
    result = run_rewrite(repo, path, "CHROME", before, after)
    assert result["failures"][0]["detail"].startswith("a CHROME file is named")


# a plural made whole: the text around it copied into each branch


def plural_fix(repo: Path, before: str, after: str) -> Result:
    write(repo / EN, json.dumps({"a": before}, ensure_ascii=False) + "\n")
    diff, _ = change(repo, EN, json.dumps(before, ensure_ascii=False)[1:-1], after)
    return run_check(repo, diff)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            "Translate {n, plural, one {# file} other {# files}}",
            "{n, plural, one {Translate # file} other {Translate # files}}",
        ),
        # Transifex refuses the file before the fix: its entries still compare
        (
            "{n, plural, one {# file} other {# files}} · {size}",
            "{n, plural, one {# file · {size}} other {# files · {size}}}",
        ),
        # a branch that reads as `other` does may go
        (
            "{n, plural, one {# 件} other {# 件}}を削除",
            "{n, plural, other {# 件を削除}}",
        ),
        ("{n} 件を削除", "{n, plural, other {{n} 件を削除}}"),
        ("削除{n, plural, other {件}}", "{n, plural, other {削除件}}"),
    ],
)
def test_a_plural_made_whole_is_no_new_text(
    repo: Path, before: str, after: str
) -> None:
    assert plural_fix(repo, before, after)["ok"] is True


@pytest.mark.parametrize(
    "after",
    [
        "{n, plural, one {Translate # file} other {Send # files}}",
        # the `one` text is lost
        "{n, plural, other {Translate # files}}",
    ],
)
def test_a_word_changed_while_a_plural_is_made_whole_is_new_text(
    repo: Path, after: str
) -> None:
    before = "Translate {n, plural, one {# file} other {# files}}"
    assert rules(plural_fix(repo, before, after)) == ["no-new-text"]


def test_a_refused_plural_left_by_a_fix_still_fails_to_parse(repo: Path) -> None:
    before = "{n, plural, one {# file} other {# files}} · {size}"
    assert rules(plural_fix(repo, before, before + " ")) == ["parses"]


@pytest.mark.parametrize("entries", ["keep", "fix"])
def test_an_edit_beside_a_refused_plural_it_leaves_alone_passes(
    repo: Path, entries: str
) -> None:
    # the file was refused before the diff: the diff doesn't make it worse
    refused = "{n, plural, one {# file} other {# files}} · {size}"
    write(
        repo / EN,
        json.dumps({"a": refused, "b": "Hallo {nmae}"}, ensure_ascii=False, indent=2)
        + "\n",
    )
    if entries == "keep":
        diff, _ = change(
            repo, EN, '"b": "Hallo {nmae}"', '"b": "Hallo {nmae}",\n  "c": "New"'
        )
    else:
        diff, _ = change(repo, EN, "{nmae}", "{name}")
    assert run_check(repo, diff, entries=entries)["ok"] is True


def test_a_plural_made_an_ordinal_is_not_the_same_words(repo: Path) -> None:
    before = "Translate {n, plural, one {# file} other {# files}}"
    after = "{n, selectordinal, one {Translate # file} other {Translate # files}}"
    assert rules(plural_fix(repo, before, after)) == ["no-new-text"]


@pytest.mark.parametrize(("names", "ok"), [("abc", True), ("abcdefg", False)])
def test_a_fix_with_more_branch_choices_than_compared_is_refused(
    repo: Path, names: str, ok: bool
) -> None:
    # every render reads the same; 7 two-branch plurals give 128 choices, over
    # the 64 compared, where 3 give 8
    rest = "".join(f" {{{c}, plural, one {{x}} other {{y}}}}" for c in names[1:])
    first = names[0]
    before = f"X Go {{{first}, plural, one {{x}} other {{y}}}}{rest}"
    after = f"X {{{first}, plural, one {{Go x}} other {{Go y}}}}{rest}"
    assert plural_fix(repo, before, after)["ok"] is ok


@pytest.mark.parametrize(
    "after",
    [
        # an `=0` makes Transifex read the value as plain text
        "{n, plural, =0 {# files} one {# file} other {# files}}",
        # dropping the offset changes the number `#` shows
        "{n, plural, one {You and # other} other {You and # others}}",
    ],
)
def test_a_fix_that_changes_how_a_plural_is_read_is_refused(
    repo: Path, after: str
) -> None:
    before = "{n, plural, offset:1 one {You and # other} other {You and # others}}"
    if "=0" in after:
        before = "{n, plural, one {# file} other {# files}}"
    assert rules(plural_fix(repo, before, after)) == ["no-new-text"]


def test_a_plural_made_whole_in_one_branch_only_is_refused(repo: Path) -> None:
    # the same words, but `other` no longer shows them
    before = "Translate {n, plural, one {# file} other {# files}}"
    after = "{n, plural, one {Translate # file} other {# files}}"
    assert rules(plural_fix(repo, before, after)) == ["no-new-text"]


def test_a_fix_of_a_name_used_as_plural_and_as_ordinal_passes(repo: Path) -> None:
    both = "{n, selectordinal, one {#st} other {#th}} {n, plural, one {# pt} other {# pts}}"
    assert plural_fix(repo, both.replace("} {", "}  {"), both)["ok"] is True


def test_a_syntax_fix_beside_a_refused_plural_passes(repo: Path) -> None:
    # the file didn't parse before the diff: its plurals can't be compared
    refused = "{n, plural, one {# file} other {# files}} · {size}"
    text = json.dumps({"a": refused, "b": "x"}, ensure_ascii=False, indent=2)
    write(repo / EN, text.replace('"x"', '"x",,') + "\n")
    diff, _ = change(repo, EN, '"x",,', '"x"')
    assert run_check(repo, diff, entries="fix")["ok"] is True
