"""Tests for the language-code list and the dev-only generator that writes it."""

from __future__ import annotations

import ast
import importlib
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Optional, Set

import gen_language_codes as gen
import plural_rules
import pytest
from checks.layout import check_layout

REPO = Path(__file__).resolve().parents[2]
MODULE = REPO / "plugin" / "scripts" / "language_codes.py"
FAKE_TOKEN = "fake-token-value"
NOT_GENERATED = (
    "language_codes.py has not been generated yet: run tools/gen_language_codes.py"
)
DATE = "2026-01-02"


def _entry(code: str) -> Dict[str, Any]:
    return {
        "type": "languages",
        "id": "l:" + code,
        "attributes": {
            "code": code,
            "name": "Fake " + code,
            "plural_equation": "(n != 1)",
            "plural_rules": {"one": "n is 1", "other": ""},
            "rtl": False,
        },
        "links": {"self": "https://rest.api.example/languages/l:" + code},
    }


def _payload(
    codes: List[str], links: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    body: Dict[str, Any] = {"data": [_entry(code) for code in codes]}
    if links is not None:
        body["links"] = links
    return body


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        pass


class FakeOpener:
    """Records requests; never opens a socket."""

    def __init__(self, payload: Any = None, error: Optional[Exception] = None) -> None:
        self.payload = payload
        self.error = error
        self.requests: List[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float = 0) -> Any:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return FakeResponse(json.dumps(self.payload).encode("utf-8"))


class Run:
    def __init__(
        self,
        tmp_path: Path,
        argv: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
        opener: Optional[FakeOpener] = None,
    ) -> None:
        self.out_path = tmp_path / "out" / "language_codes.py"
        self.out_path.parent.mkdir()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.opener = (
            opener if opener is not None else FakeOpener(_payload(["fr", "en"]))
        )
        args = ["--output", str(self.out_path)] if argv is None else argv
        self.code = gen.main(
            args,
            env={"TRANSIFEX_API_TOKEN": FAKE_TOKEN} if env is None else env,
            opener=self.opener,
            stdout=self.stdout,
            stderr=self.stderr,
            today=DATE,
        )

    def everything(self) -> str:
        written = self.out_path.read_text("utf-8") if self.out_path.exists() else ""
        return self.stdout.getvalue() + self.stderr.getvalue() + written


# --- generator: pure functions -------------------------------------------------


def test_parse_codes_reads_only_the_code_and_sorts() -> None:
    codes = gen.parse_codes(_payload(["fr", "en", "az@Arab", "sr@latin", "de_DE"]))
    assert codes == sorted(["fr", "en", "az@Arab", "sr@latin", "de_DE"])


def test_parse_codes_keeps_at_and_dot_codes_as_returned() -> None:
    codes = gen.parse_codes(_payload(["az@Arab", "sr@latin", "xx.yy", "pt_BR"]))
    assert {"az@Arab", "sr@latin", "xx.yy", "pt_BR"} <= set(codes)
    assert "az" not in codes and "az@arab" not in codes


def test_parse_codes_drops_duplicates() -> None:
    assert gen.parse_codes(_payload(["en", "en", "fr"])) == ["en", "fr"]


def test_parse_codes_ignores_plural_data() -> None:
    codes = gen.parse_codes(_payload(["en"]))
    assert codes == ["en"]
    assert gen.render(codes, DATE).count("n != 1") == 0


@pytest.mark.parametrize(
    "links",
    [{"next": "https://rest.api.example/languages?page=2"}, {"next": "x"}],
)
def test_parse_codes_fails_on_links_next(links: Dict[str, Any]) -> None:
    with pytest.raises(gen.GeneratorError) as raised:
        gen.parse_codes(_payload(["en"], links))
    assert "links.next" in str(raised.value)


def test_links_next_null_is_fine() -> None:
    assert gen.parse_codes(_payload(["en"], {"next": None, "self": "s"})) == ["en"]


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"data": "x"},
        {"data": [{"attributes": {}}]},
        {"data": [{"attributes": {"code": 3}}]},
        {"data": [{"attributes": {"code": ""}}]},
        {"data": []},
    ],
)
def test_parse_codes_rejects_a_bad_shape(payload: Any) -> None:
    with pytest.raises(gen.GeneratorError):
        gen.parse_codes(payload)


# --- generator: output file layout --------------------------------------------


def test_render_layout() -> None:
    text = gen.render(["fr", "az@Arab", "en"], DATE)
    lines = text.splitlines()
    header = [line for line in lines if line.startswith("#")]
    assert lines[0].startswith("#")
    joined = "\n".join(header)
    assert "the Transifex API language list" in joined
    assert DATE in joined
    assert text.endswith("\n") and not text.endswith("\n\n")
    namespace: Dict[str, Any] = {}
    exec(compile(text, "language_codes.py", "exec"), namespace)
    assert namespace["CODES"] == ("az@Arab", "en", "fr")
    assert namespace["LANGUAGE_CODES"] == frozenset({"az@Arab", "en", "fr"})


def test_parse_plurals_gives_categories_in_order_and_the_equation() -> None:
    payload = _payload(["fr"])
    attributes = payload["data"][0]["attributes"]
    attributes["plural_rules"] = {"other": "", "many": "", "one": "n is 1"}
    attributes["plural_equation"] = " (n != 1) "
    assert gen.parse_plurals(payload) == {"fr": (("one", "many", "other"), "(n != 1)")}


def test_parse_plurals_leaves_out_a_language_with_odd_plural_data() -> None:
    odd = _payload(["a", "b", "c", "d"])
    rules = [{"one": ""}, {"other": "", "tiny": ""}, {"other": ""}, {"other": ""}]
    equations = ["(n != 1)", "(n != 1)", "", None]
    for entry, rule, equation in zip(odd["data"], rules, equations):
        entry["attributes"]["plural_rules"] = rule
        entry["attributes"]["plural_equation"] = equation
    assert gen.parse_plurals(odd) == {}


@pytest.mark.parametrize(
    "equation",
    [
        "n != 1)",
        "(n == 1) ? 0 : (n >= 2 && n <= 10) ? 1 : 2)",
        "(n == 0 || n == 1 || (n > 10 && n < 100) ? 0 : 1",
        "n % 100000 in 1000..20000 ? 1 : 0",
        "__import__('os')",
        "",
    ],
)
def test_parse_plurals_leaves_out_an_equation_that_is_not_gettext(
    equation: str,
) -> None:
    payload = _payload(["fr"])
    payload["data"][0]["attributes"]["plural_equation"] = equation
    assert gen.parse_plurals(payload) == {}


def test_a_gettext_equation_is_accepted() -> None:
    assert gen.valid_equation("(n % 10 == 1 && n % 100 != 11) ? 0 : n != 0 ? 1 : 2")
    assert gen.valid_equation("0")


def test_render_writes_the_plural_tables_sorted() -> None:
    text = gen.render(
        ["fr", "en"],
        DATE,
        {"fr": (("one", "other"), "(n > 1)"), "en": (("other",), "0")},
    )
    namespace: Dict[str, Any] = {}
    exec(compile(text, "language_codes.py", "exec"), namespace)
    assert namespace["PLURAL_CATEGORIES"] == {"en": ("other",), "fr": ("one", "other")}
    assert namespace["PLURAL_EQUATIONS"] == {"en": "0", "fr": "(n > 1)"}
    assert text.index('"en": ("other",)') < text.index('"fr": ("one", "other")')


def test_render_is_sorted_and_idempotent() -> None:
    once = gen.render(["b", "a", "c"], DATE)
    assert once == gen.render(["c", "a", "b"], DATE)
    assert once == gen.render(gen.parse_codes(_payload(["c", "b", "a"])), DATE)


def test_render_has_no_url_with_credentials_or_token() -> None:
    assert FAKE_TOKEN not in gen.render(["en"], DATE)


# --- generator: main ----------------------------------------------------------


def test_main_writes_the_file(tmp_path: Path) -> None:
    run = Run(tmp_path)
    assert run.code == 0
    plurals = gen.parse_plurals(_payload(["en", "fr"]))
    assert run.out_path.read_text("utf-8") == gen.render(["en", "fr"], DATE, plurals)
    assert len(run.opener.requests) == 1
    request = run.opener.requests[0]
    assert request.full_url == "https://rest.api.transifex.com/languages"
    assert request.get_method() == "GET"
    assert request.get_header("Authorization") == "Bearer " + FAKE_TOKEN


def test_main_is_idempotent(tmp_path: Path) -> None:
    first = Run(tmp_path)
    before = first.out_path.read_text("utf-8")
    again = gen.main(
        ["--output", str(first.out_path)],
        env={"TRANSIFEX_API_TOKEN": FAKE_TOKEN},
        opener=first.opener,
        stdout=io.StringIO(),
        stderr=io.StringIO(),
        today=DATE,
    )
    assert again == 0
    assert first.out_path.read_text("utf-8") == before


def test_token_never_reaches_output_stdout_or_stderr(tmp_path: Path) -> None:
    run = Run(tmp_path)
    assert FAKE_TOKEN not in run.everything()


@pytest.mark.parametrize(
    "env", [{}, {"TRANSIFEX_API_TOKEN": ""}, {"TRANSIFEX_API_TOKEN": "  "}]
)
def test_unset_or_empty_token_stops_naming_the_variable(
    tmp_path: Path, env: Dict[str, str]
) -> None:
    run = Run(tmp_path, env=env)
    assert run.code != 0
    assert "TRANSIFEX_API_TOKEN" in run.stderr.getvalue()
    assert run.opener.requests == []
    assert not run.out_path.exists()


@pytest.mark.parametrize("flag", ["--token", "--token=" + FAKE_TOKEN, "--api-token"])
def test_no_token_argument_is_accepted(tmp_path: Path, flag: str) -> None:
    out = tmp_path / "language_codes.py"
    stderr = io.StringIO()
    argv = [flag, FAKE_TOKEN, "--output", str(out)]
    with pytest.raises(SystemExit) as raised:
        gen.main(
            argv,
            env={"TRANSIFEX_API_TOKEN": FAKE_TOKEN},
            opener=FakeOpener(_payload(["en"])),
            stdout=io.StringIO(),
            stderr=stderr,
            today=DATE,
        )
    assert raised.value.code != 0
    assert FAKE_TOKEN not in stderr.getvalue()
    assert not out.exists()


def test_links_next_fails_loudly_and_writes_nothing(tmp_path: Path) -> None:
    opener = FakeOpener(_payload(["en"], {"next": "https://rest.api.example/x?p=2"}))
    run = Run(tmp_path, opener=opener)
    assert run.code != 0
    assert "links.next" in run.stderr.getvalue()
    assert not run.out_path.exists()
    assert list(run.out_path.parent.iterdir()) == []
    assert FAKE_TOKEN not in run.everything()


def test_links_next_keeps_an_existing_file_untouched(tmp_path: Path) -> None:
    opener = FakeOpener(_payload(["en"], {"next": "x"}))
    out = tmp_path / "language_codes.py"
    out.write_text("OLD\n", encoding="utf-8")
    code = gen.main(
        ["--output", str(out)],
        env={"TRANSIFEX_API_TOKEN": FAKE_TOKEN},
        opener=opener,
        stdout=io.StringIO(),
        stderr=io.StringIO(),
        today=DATE,
    )
    assert code != 0
    assert out.read_text("utf-8") == "OLD\n"
    assert [p.name for p in tmp_path.iterdir()] == ["language_codes.py"]


def test_http_error_reports_the_status_only(tmp_path: Path) -> None:
    error = urllib.error.HTTPError(
        "https://rest.api.transifex.com/languages",
        401,
        "Unauthorized " + FAKE_TOKEN,
        {},  # type: ignore[arg-type]
        io.BytesIO(("body " + FAKE_TOKEN).encode()),
    )
    run = Run(tmp_path, opener=FakeOpener(error=error))
    assert run.code != 0
    assert "401" in run.stderr.getvalue()
    assert FAKE_TOKEN not in run.everything()
    assert "Unauthorized" not in run.stderr.getvalue()
    assert not run.out_path.exists()


def test_network_error_writes_nothing_and_hides_the_token(tmp_path: Path) -> None:
    run = Run(tmp_path, opener=FakeOpener(error=urllib.error.URLError(FAKE_TOKEN)))
    assert run.code != 0
    assert FAKE_TOKEN not in run.everything()
    assert not run.out_path.exists()


def test_invalid_json_writes_nothing(tmp_path: Path) -> None:
    class BadOpener(FakeOpener):
        def __call__(self, request: urllib.request.Request, timeout: float = 0) -> Any:
            self.requests.append(request)
            return FakeResponse(b"not json " + FAKE_TOKEN.encode())

    run = Run(tmp_path, opener=BadOpener())
    assert run.code != 0
    assert FAKE_TOKEN not in run.everything()
    assert not run.out_path.exists()


def test_write_atomic_replaces_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "language_codes.py"
    target.write_text("old", encoding="utf-8")
    gen.write_atomic(target, "new\n")
    assert target.read_text("utf-8") == "new\n"
    assert [p.name for p in tmp_path.iterdir()] == ["language_codes.py"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_write_atomic_makes_a_world_readable_file(tmp_path: Path) -> None:
    target = tmp_path / "out.py"
    gen.write_atomic(target, "new\n")
    assert target.stat().st_mode & 0o777 == 0o644


def test_write_atomic_failure_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "language_codes.py"
    target.write_text("old", encoding="utf-8")

    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        gen.write_atomic(target, "new\n")
    assert target.read_text("utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["language_codes.py"]


def test_main_reports_a_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk " + FAKE_TOKEN)

    monkeypatch.setattr(os, "replace", boom)
    run = Run(tmp_path)
    assert run.code != 0
    assert not run.out_path.exists()
    assert FAKE_TOKEN not in run.everything()


# --- generator: placement -----------------------------------------------------


def test_generator_is_dev_only() -> None:
    assert (REPO / "tools" / "gen_language_codes.py").is_file()
    assert not list((REPO / "plugin").rglob("gen_language_codes*"))
    for path in (REPO / "plugin").rglob("*.py"):
        assert "gen_language_codes" not in path.read_text("utf-8"), path
    assert check_layout(REPO / "plugin") == {"findings": []}


# --- the generated module (needs the real file) -------------------------------


def _real() -> ModuleType:
    if not MODULE.is_file():
        pytest.fail(NOT_GENERATED)
    sys.path.insert(0, str(MODULE.parent))
    try:
        return importlib.import_module("language_codes")
    finally:
        sys.path.remove(str(MODULE.parent))


def test_every_plural_key_is_a_language_code() -> None:
    codes = _real().LANGUAGE_CODES
    missing = sorted(set(plural_rules.PLURALS) - set(codes))
    assert missing == []


def test_codes_with_at_are_held_as_returned() -> None:
    module = _real()
    for code in ("az@Arab", "sr@latin"):
        assert code in module.LANGUAGE_CODES
    assert "az@arab" not in module.LANGUAGE_CODES


def test_codes_are_a_sorted_tuple_matching_the_set() -> None:
    module = _real()
    assert isinstance(module.CODES, tuple)
    assert list(module.CODES) == sorted(set(module.CODES))
    assert module.LANGUAGE_CODES == frozenset(module.CODES)


def test_header_names_the_source_and_a_date() -> None:
    _real()
    header = []
    for line in MODULE.read_text("utf-8").splitlines():
        if not line.startswith("#"):
            break
        header.append(line)
    joined = "\n".join(header)
    assert "the Transifex API language list" in joined
    assert re.search(r"\b20\d\d-\d\d-\d\d\b", joined)


def test_module_imports_no_network_module() -> None:
    _real()
    tree = ast.parse(MODULE.read_text("utf-8"))
    imported: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "typing"}, imported


def test_generated_file_is_what_the_generator_renders() -> None:
    module = _real()
    text = MODULE.read_text("utf-8")
    date = re.search(r"\b(20\d\d-\d\d-\d\d)\b", text)
    assert date is not None
    plurals = {
        code: (module.PLURAL_CATEGORIES[code], module.PLURAL_EQUATIONS[code])
        for code in module.PLURAL_CATEGORIES
    }
    assert text == gen.render(list(module.CODES), date.group(1), plurals)
