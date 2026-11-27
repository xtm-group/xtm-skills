"""Tests for `languages.py` (codes, plural rules, `key` and `match`) and its generator."""

from __future__ import annotations

import ast
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import gen_languages as gen
import languages
import pytest
from checks.layout import check_layout
from languages import categories, plural_forms

REPO = Path(__file__).resolve().parents[2]
MODULE = REPO / "plugin" / "scripts" / "languages.py"
FAKE_TOKEN = "fake-token-value"
DATE = "2026-01-02"
TYPING = "from typing import Dict, FrozenSet, Tuple\n"
TEMPLATE = "top\n" + gen.BEGIN + "\nold\n" + gen.END + "\n"
PLURALS = languages.PLURAL_CATEGORIES
PLURAL_FORMS: Dict[str, str] = {
    code: form
    for code in languages.PLURAL_EQUATIONS
    for form in [plural_forms(code)]
    if form is not None
}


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
        self.out_path = tmp_path / "out" / "languages.py"
        self.out_path.parent.mkdir()
        self.out_path.write_text(TEMPLATE, encoding="utf-8")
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
    exec(compile(TYPING + text, "languages.py", "exec"), namespace)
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
    exec(compile(TYPING + text, "languages.py", "exec"), namespace)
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
    assert run.out_path.read_text("utf-8") == gen.splice(
        TEMPLATE, gen.render(["en", "fr"], DATE, plurals)
    )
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
    assert run.out_path.read_text("utf-8") == TEMPLATE


@pytest.mark.parametrize("flag", ["--token", "--token=" + FAKE_TOKEN, "--api-token"])
def test_no_token_argument_is_accepted(tmp_path: Path, flag: str) -> None:
    out = tmp_path / "languages.py"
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
    assert run.out_path.read_text("utf-8") == TEMPLATE
    assert list(run.out_path.parent.iterdir()) == [run.out_path]
    assert FAKE_TOKEN not in run.everything()


def test_links_next_keeps_an_existing_file_untouched(tmp_path: Path) -> None:
    opener = FakeOpener(_payload(["en"], {"next": "x"}))
    out = tmp_path / "languages.py"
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
    assert [p.name for p in tmp_path.iterdir()] == ["languages.py"]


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
    assert run.out_path.read_text("utf-8") == TEMPLATE


def test_network_error_writes_nothing_and_hides_the_token(tmp_path: Path) -> None:
    run = Run(tmp_path, opener=FakeOpener(error=urllib.error.URLError(FAKE_TOKEN)))
    assert run.code != 0
    assert FAKE_TOKEN not in run.everything()
    assert run.out_path.read_text("utf-8") == TEMPLATE


def test_invalid_json_writes_nothing(tmp_path: Path) -> None:
    class BadOpener(FakeOpener):
        def __call__(self, request: urllib.request.Request, timeout: float = 0) -> Any:
            self.requests.append(request)
            return FakeResponse(b"not json " + FAKE_TOKEN.encode())

    run = Run(tmp_path, opener=BadOpener())
    assert run.code != 0
    assert FAKE_TOKEN not in run.everything()
    assert run.out_path.read_text("utf-8") == TEMPLATE


def test_write_atomic_replaces_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "languages.py"
    target.write_text("old", encoding="utf-8")
    gen.write_atomic(target, "new\n")
    assert target.read_text("utf-8") == "new\n"
    assert [p.name for p in tmp_path.iterdir()] == ["languages.py"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_write_atomic_makes_a_world_readable_file(tmp_path: Path) -> None:
    target = tmp_path / "out.py"
    gen.write_atomic(target, "new\n")
    assert target.stat().st_mode & 0o777 == 0o644


def test_write_atomic_failure_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "languages.py"
    target.write_text("old", encoding="utf-8")

    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        gen.write_atomic(target, "new\n")
    assert target.read_text("utf-8") == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["languages.py"]


def test_main_reports_a_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(src: Any, dst: Any) -> None:
        raise OSError("disk " + FAKE_TOKEN)

    monkeypatch.setattr(os, "replace", boom)
    run = Run(tmp_path)
    assert run.code != 0
    assert run.out_path.read_text("utf-8") == TEMPLATE
    assert FAKE_TOKEN not in run.everything()


# --- generator: placement -----------------------------------------------------


def test_generator_is_dev_only() -> None:
    assert (REPO / "tools" / "gen_languages.py").is_file()
    assert not list((REPO / "plugin").rglob("gen_languages*"))
    for path in (REPO / "plugin").rglob("*.py"):
        assert "gen_languages" not in path.read_text("utf-8"), path
    assert check_layout(REPO / "plugin") == {"findings": []}


# --- the generated block of languages.py ---------------------------------------


def _block() -> str:
    text = MODULE.read_text("utf-8")
    start = text.index(gen.BEGIN + "\n") + len(gen.BEGIN) + 1
    return text[start : text.index(gen.END, start)]


def test_every_plural_key_is_a_language_code() -> None:
    missing = sorted(set(languages.PLURAL_CATEGORIES) - set(languages.LANGUAGE_CODES))
    assert missing == []


def test_codes_with_at_are_held_as_returned() -> None:
    for code in ("az@Arab", "sr@latin"):
        assert code in languages.LANGUAGE_CODES
    assert "az@arab" not in languages.LANGUAGE_CODES


def test_codes_are_a_sorted_tuple_matching_the_set() -> None:
    assert isinstance(languages.CODES, tuple)
    assert list(languages.CODES) == sorted(set(languages.CODES))
    assert languages.LANGUAGE_CODES == frozenset(languages.CODES)


def test_the_block_header_names_the_source_and_a_date() -> None:
    header = []
    for line in _block().splitlines():
        if not line.startswith("#"):
            break
        header.append(line)
    joined = "\n".join(header)
    assert "the Transifex API language list" in joined
    assert re.search(r"\b20\d\d-\d\d-\d\d\b", joined)


def test_module_imports_no_network_module() -> None:
    tree = ast.parse(MODULE.read_text("utf-8"))
    imported: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= {"__future__", "functools", "re", "typing"}, imported


def test_the_generated_block_is_what_the_generator_renders() -> None:
    block = _block()
    date = re.search(r"\b(20\d\d-\d\d-\d\d)\b", block)
    assert date is not None
    plurals = {
        code: (languages.PLURAL_CATEGORIES[code], languages.PLURAL_EQUATIONS[code])
        for code in languages.PLURAL_CATEGORIES
    }
    assert block == gen.render(list(languages.CODES), date.group(1), plurals)


def test_splice_replaces_only_the_generated_block() -> None:
    text = "top\n" + gen.BEGIN + "\nold\n" + gen.END + "\nbottom\n"
    assert gen.splice(text, "new\n") == (
        "top\n" + gen.BEGIN + "\nnew\n" + gen.END + "\nbottom\n"
    )


@pytest.mark.parametrize("text", ["", "no markers\n", gen.BEGIN + "\nonly the start\n"])
def test_splice_without_both_markers_fails(text: str) -> None:
    with pytest.raises(gen.GeneratorError):
        gen.splice(text, "new\n")


def test_main_writes_nothing_into_a_file_without_markers(tmp_path: Path) -> None:
    out = tmp_path / "languages.py"
    out.write_text("no markers\n", encoding="utf-8")
    stderr = io.StringIO()
    code = gen.main(
        ["--output", str(out)],
        env={"TRANSIFEX_API_TOKEN": FAKE_TOKEN},
        opener=FakeOpener(_payload(["en"])),
        stdout=io.StringIO(),
        stderr=stderr,
        today=DATE,
    )
    assert code != 0
    assert out.read_text("utf-8") == "no markers\n"
    assert FAKE_TOKEN not in stderr.getvalue()


# --- key and match ---------------------------------------------------------------


def test_key_reads_dash_as_underscore_and_ignores_case() -> None:
    assert languages.key("pt-br") == languages.key("pt_BR") == languages.key("PT-BR")
    assert languages.key("ptbr") != languages.key("pt_BR")
    assert languages.key("pt") != languages.key("pt_BR")


SMALL = frozenset(
    {"en", "fr", "pt_BR", "zh-Hans", "zh-Hant", "az", "az@Arab", "sr@latin"}
)


def test_match_an_exact_code_wins_then_a_unique_key() -> None:
    assert languages.match("pt_BR") == "pt_BR"
    assert languages.match("pt-br") == "pt_BR"
    assert languages.match("zh_Hans") == "zh-Hans"
    assert languages.match("az@arab") == "az@Arab"
    assert languages.match("ptbr") is None
    assert languages.match("pt-br", SMALL) == "pt_BR"
    assert languages.match("de", SMALL) is None


def test_match_two_codes_with_one_key_give_no_match_but_the_exact_one() -> None:
    codes = frozenset({"xx_YY", "xx_Yy"})
    assert languages.match("xx_yy", codes) is None
    assert languages.match("xx_YY", codes) == "xx_YY"


def test_plural_rules_use_the_same_names() -> None:
    assert categories("pt-br") == categories("pt_BR")
    assert categories("fr-CA") == categories("fr")
    assert plural_forms("sr-Latn") == plural_forms("sr")


def test_a_script_subtag_finds_the_code_holding_that_script() -> None:
    # `ug` has `one`; its script codes have only `other`
    assert categories("ug") == ("one", "other")
    assert categories("ug-Arab") == categories("ug@Arab") == ("other",)
    assert categories("ug_Cyrl") == categories("ug@Cyrl")
    # `Latn` is written `latin` in some codes
    assert categories("ug-Latn") == categories("ug@Latin")
    assert plural_forms("ug-Arab") == plural_forms("ug@Arab")
    # a script with no code of its own falls back to the language
    assert categories("ug-Grek") == categories("ug")


# --- plural categories and forms ---------------------------------------------------

ORDER = ("zero", "one", "two", "few", "many", "other")

ONE_MANY_OTHER = ("one", "many", "other")


def _top_level(text: str, char: str) -> Optional[int]:
    depth = 0
    for index, current in enumerate(text):
        if current == "(":
            depth += 1
        elif current == ")":
            depth -= 1
        elif current == char and depth == 0:
            return index
    return None


def _wrapped(text: str) -> bool:
    depth = 0
    for index, current in enumerate(text):
        depth += (current == "(") - (current == ")")
        if depth == 0:
            return index == len(text) - 1
    return False


def plural_index(equation: str, n: int) -> int:
    """Evaluate a gettext plural expression (C operators) for `n`."""
    text = equation.strip()
    while text.startswith("(") and _wrapped(text):
        text = text[1:-1].strip()
    question = _top_level(text, "?")
    if question is None:
        python = text.replace("&&", " and ").replace("||", " or ")
        return int(eval(python, {"__builtins__": {}}, {"n": n}))
    rest = text[question + 1 :]
    pending = 0
    depth = 0
    for index, current in enumerate(rest):
        depth += (current == "(") - (current == ")")
        if depth:
            continue
        if current == "?":
            pending += 1
        elif current == ":":
            if pending == 0:
                condition = text[:question].replace("&&", " and ").replace("||", " or ")
                test = eval(condition, {"__builtins__": {}}, {"n": n})
                return plural_index(rest[:index] if test else rest[index + 1 :], n)
            pending -= 1
    raise AssertionError(equation)


def equation_of(lang: str) -> str:
    formula = plural_forms(lang)
    assert formula is not None, lang
    return formula.split("plural=", 1)[1].rstrip(";")


# n -> index of the form, from the rules Transifex publishes for each language.
SAMPLES: Dict[str, Dict[int, int]] = {
    "ja": {0: 0, 1: 0, 5: 0},
    "uz": {0: 0, 1: 0, 2: 0},
    "ky": {0: 0, 1: 0, 2: 0},
    "en": {0: 1, 1: 0, 2: 1},
    "fa": {0: 0, 1: 0, 2: 1},
    "tr": {0: 0, 1: 0, 2: 1},
    "kn": {0: 0, 1: 0, 2: 1},
    "pt": {0: 0, 1: 0, 2: 2, 1000000: 1},
    "pt_BR": {0: 0, 1: 0, 2: 2, 1000000: 1},
    "fr": {0: 0, 1: 0, 2: 2, 1000000: 1},
    "es": {0: 2, 1: 0, 2: 2, 1000000: 1},
    "it": {0: 2, 1: 0, 2: 2, 1000000: 1},
    "ru": {1: 0, 2: 1, 5: 2, 11: 2, 12: 2, 21: 0, 22: 1, 25: 2, 111: 2},
    "be": {1: 0, 2: 1, 5: 2, 11: 2, 21: 0, 24: 1},
    "uk": {1: 0, 2: 1, 5: 2, 11: 2, 21: 0, 22: 1},
    "pl": {1: 0, 2: 1, 5: 2, 12: 2, 22: 1, 100: 2},
    "cs": {1: 0, 2: 1, 4: 1, 5: 3, 0: 3},
    "sk": {1: 0, 3: 1, 5: 3, 0: 3},
    "lt": {1: 0, 2: 1, 9: 1, 10: 3, 11: 3, 21: 0},
    "ro": {0: 1, 1: 0, 2: 1, 19: 1, 20: 2, 100: 2},
    "hr": {1: 0, 2: 1, 5: 2, 11: 2, 21: 0},
    "sr": {1: 0, 3: 1, 10: 2, 21: 0, 24: 1},
    "lv": {0: 2, 1: 0, 2: 1, 11: 1, 21: 0},
    "sl": {1: 0, 2: 1, 3: 2, 4: 2, 5: 3, 101: 0},
    "he": {1: 0, 2: 1, 3: 2, 0: 2},
    "ga": {1: 0, 2: 1, 3: 2, 7: 3, 11: 4},
    "mk": {1: 0, 2: 1, 11: 1, 21: 0},
    "is": {1: 0, 2: 1, 11: 1, 21: 0},
    "cy": {0: 2, 1: 0, 2: 1, 3: 2, 8: 3, 11: 3, 12: 2},
    "ar": {0: 0, 1: 1, 2: 2, 3: 3, 10: 3, 11: 4, 99: 4, 100: 5, 101: 5},
}


@pytest.mark.parametrize("lang", ["fr", "es", "it", "pt", "pt_BR", "pt_PT"])
def test_romance_languages_have_one_many_other(lang: str) -> None:
    assert categories(lang) == ONE_MANY_OTHER


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("ca", ("one", "other")),
        ("ru", ("one", "few", "many", "other")),
        ("ar", ORDER),
        ("en", ("one", "other")),
        ("ja", ("other",)),
    ],
)
def test_other_languages(lang: str, expected: Tuple[str, ...]) -> None:
    assert categories(lang) == expected


def test_every_value_is_in_the_fixed_order_with_only_the_six_names() -> None:
    assert PLURALS
    for lang, cats in PLURALS.items():
        assert cats, lang
        assert set(cats) <= set(ORDER), lang
        assert len(set(cats)) == len(cats), lang
        assert list(cats) == sorted(cats, key=ORDER.index), lang
        assert "other" in cats, lang


def test_a_dash_is_read_as_an_underscore() -> None:
    assert categories("pt-BR") == categories("pt_BR") == ONE_MANY_OTHER


def test_a_region_falls_back_to_the_language() -> None:
    assert categories("fr_CA") == categories("fr")
    assert categories("fr-CA") == categories("fr")


def test_unknown_language_is_none() -> None:
    assert categories("xx") is None
    assert categories("xx_YY") is None
    assert categories("") is None


def test_forms_nplurals_matches_the_category_count() -> None:
    assert PLURAL_FORMS
    for lang, formula in PLURAL_FORMS.items():
        match = re.match(r"nplurals=(\d+); plural=.+;$", formula)
        assert match, lang
        assert lang in PLURALS, lang
        assert int(match.group(1)) == len(PLURALS[lang]), lang


@pytest.mark.parametrize("lang", sorted(SAMPLES))
def test_each_formula_gives_the_documented_form(lang: str) -> None:
    for n, expected in SAMPLES[lang].items():
        assert plural_index(equation_of(lang), n) == expected, (lang, n)


def test_every_formula_stays_within_its_forms() -> None:
    for lang in PLURAL_FORMS:
        forms = len(PLURALS[lang])
        for n in list(range(0, 130)) + [1000, 1000000]:
            assert 0 <= plural_index(equation_of(lang), n) < forms, (lang, n)


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("uz", ("other",)),
        ("ky", ("other",)),
        ("cy", ("one", "two", "many", "other")),
        ("he", ("one", "two", "other")),
        ("ga", ("one", "two", "few", "many", "other")),
        ("pl", ("one", "few", "many", "other")),
    ],
)
def test_categories_that_differ_from_cldr(lang: str, expected: Tuple[str, ...]) -> None:
    assert categories(lang) == expected


def test_plural_forms_lookup_and_fallback() -> None:
    assert plural_forms("ja") == "nplurals=1; plural=0;"
    assert plural_forms("en") == "nplurals=2; plural=(n != 1);"
    assert plural_forms("pt-BR") == plural_forms("pt_BR")
    assert plural_forms("fr_CA") == plural_forms("fr")


def test_a_language_without_a_formula_or_table_entry_is_none() -> None:
    assert plural_forms("xx") is None
    missing = [lang for lang in PLURALS if lang not in PLURAL_FORMS]
    if missing:
        assert plural_forms(missing[0]) is None


def test_module_exposes_the_documented_names() -> None:
    for name in ("key", "match", "categories", "plural_forms", "CODES"):
        assert hasattr(languages, name)


# the generated table and its lookup


def test_lookup_falls_back_on_the_variant_then_the_language() -> None:
    assert categories("sr@latin") == categories("sr") == ("one", "few", "other")
    assert categories("ca@valencia") == categories("ca") == ("one", "other")
    assert categories("sr_RS@latin") == categories("sr")
    assert plural_forms("sr@latin") == plural_forms("sr")
    assert plural_forms("ca-ES@valencia") == plural_forms("ca")


def test_an_exact_code_wins_over_its_fallback() -> None:
    assert categories("pt_BR") is PLURALS["pt_BR"]
    assert languages._lookup(PLURALS, "pt-BR") is PLURALS["pt_BR"]
    assert languages._lookup(PLURALS, "xx@yy") is None


def test_categories_and_plural_forms_share_one_lookup() -> None:
    source = MODULE.read_text(encoding="utf-8")
    assert source.count("def _lookup") == 1
    assert "_lookup(PLURAL_CATEGORIES" in source and "_lookup(_plural_forms()" in source


@pytest.mark.parametrize(
    "lang, same_as",
    [
        ("EN", "en"),
        ("Fr", "fr"),
        ("PT_BR", "pt_BR"),
        ("pt-br", "pt_BR"),
        ("pt-BR", "pt_BR"),
        ("ZH-cn", "zh_CN"),
        ("SR@latin", "sr"),
        ("Sr_RS@Latin", "sr"),
        ("fr_ca", "fr"),
    ],
)
def test_the_language_part_is_case_insensitive(lang: str, same_as: str) -> None:
    assert categories(lang) == categories(same_as) is not None
    assert plural_forms(lang) == plural_forms(same_as)


@pytest.mark.parametrize(
    ("name", "expected"),
    [("EN-us", "en"), ("pt_BR", "pt"), ("sr@latin", "sr"), (" fr ", "fr")],
)
def test_base_is_the_language_of_a_name(name: str, expected: str) -> None:
    assert languages.base(name) == expected


def test_the_django_references_plural_forms_are_the_transifex_ones() -> None:
    reference = REPO / "plugin/skills/localization-checks/references/django-gettext.md"
    line = next(
        line
        for line in reference.read_text("utf-8").splitlines()
        if line.startswith("`<formula>`")
    )
    table = re.findall(r"((?:`[a-z]+`, )*`[a-z]+`): `(nplurals=[^`]+)`", line)
    pairs = [
        (code, form) for names, form in table for code in names[1:-1].split("`, `")
    ]
    assert len(pairs) == 11
    for code, form in pairs:
        assert plural_forms(code) == form, code
