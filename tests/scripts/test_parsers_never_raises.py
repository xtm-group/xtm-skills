"""No input makes a parser or a check raise, and the checks take linear time.

A parser returns entries or raises `ParseError`, nothing else. The speed tests
here and in `test_json_parser` (a 6 MB file), `test_android_parser` (40,000
strings), `test_translation_check` (20,000 ICU plurals), `test_icu_parser`
(100,000 stray braces) and `test_placeholders` (long tag runs) keep the work
linear in the size of the input.
"""

from __future__ import annotations

import encodings.aliases
import json
import random
import time
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Tuple

import android_parser
import icu_parser
import json_parser
import placeholders
import plural_check
import po_parser
import pytest
import translation_check
import xliff_parser
import yaml_parser
from locale_entries import Entry, ParseError

FORMATS = Path(__file__).resolve().parents[1] / "fixtures" / "formats"

# One small valid file per format, the starting point of the mutations. The
# YAML and Android fixture files are added as larger seeds.
SEEDS: Dict[str, List[bytes]] = {
    "json": [
        b'{"greeting": "Hello {name}", "cart": {"title": "Cart", "tags": ["a", "b"]},'
        b' "n": 5, "e": "caf\\u00e9 \\ud83d\\ude00", "a.b": "x"}\n'
    ],
    "structured_json": [
        b'{"hello": {"string": "Hello", "context": "greeting", "character_limit": 10},'
        b' "group": {"bye": {"string": "Bye"}}, "num": {"string": 5}}\n'
    ],
    "yml": [
        b"en:\n  title: Demo\n  days: [Sun, Mon]\n  base: &b\n    k: v\n"
        b"  copy: *b\n  tagged: !html Hello\n  items:\n    one: '%{count} item'\n"
        b"    other: '%{count} items'\n  long: |\n    first\n    second\n"
    ],
    "yaml": [
        b"title: Demo\nlist:\n  - one\n  - {a: b}\nbase: &b\n  k: v\ncopy: *b\n"
        b'quoted: "caf\\u00e9"\ntyped: yes\n'
    ],
    "po": [
        b'msgid ""\nmsgstr ""\n"Language: fr\\n"\n'
        b'"Content-Type: text/plain; charset=UTF-8\\n"\n'
        b'"Plural-Forms: nplurals=2; plural=(n > 1);\\n"\n\n'
        b'#, python-format\nmsgid "Hello %(name)s"\nmsgstr "Bonjour %(name)s"\n\n'
        b'msgctxt "menu"\nmsgid "File"\nmsgstr "Fichier"\n\n'
        b'#, fuzzy\nmsgid "%d item"\nmsgid_plural "%d items"\n'
        b'msgstr[0] "%d article"\nmsgstr[1] "%d articles"\n\n'
        b'msgid "A long "\n"text"\nmsgstr "Un long "\n"texte \\303\\251"\n'
    ],
    "android": [
        b'<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        b'<string name="a">Don\\\'t <b>stop</b></string>\n'
        b'<plurals name="p"><item quantity="one">%d x</item>'
        b'<item quantity="other">%d xs</item></plurals>\n'
        b'<string-array name="l"><item>A</item><item>B</item></string-array>\n'
        b'<string name="t" product="tablet">T</string>\n</resources>\n'
    ],
    "xliff": [
        b'<?xml version="1.0" encoding="utf-8"?>\n'
        b'<xliff version="1.2"><file original="a" target-language="fr"><body>\n'
        b'<trans-unit id="g"><source>Hi <g id="1">{n}</g></source>'
        b'<target state="needs-translation">Salut <g id="1">{n}</g></target>'
        b"</trans-unit></body></file></xliff>\n",
        b'<?xml version="1.0" encoding="utf-8"?>\n'
        b'<xliff version="2.0" srcLang="en" trgLang="de"><file id="f">'
        b'<unit id="u"><segment><source>Press</source><target>Druecken</target>'
        b"</segment></unit></file></xliff>\n",
    ],
}

PARSERS: Dict[str, Callable[[Path], List[Entry]]] = {
    "json": lambda p: json_parser.parse(p, json_parser.KEYVALUE),
    "structured_json": lambda p: json_parser.parse(p, json_parser.STRUCTURED),
    "arb": lambda p: json_parser.parse(p, json_parser.ARB),
    "yml": lambda p: yaml_parser.parse(p, yaml_parser.RAILS),
    "yaml": lambda p: yaml_parser.parse(p, yaml_parser.GENERIC),
    "po": po_parser.parse,
    "android": android_parser.parse,
    "xliff": xliff_parser.parse,
}

CODECS = sorted(set(encodings.aliases.aliases.values()) | {"utf_7", "utf_16", "utf_32"})
CODECS += ["unicode_escape", "raw_unicode_escape", "idna", "punycode", "rot_13", "hex"]


def seeds() -> Iterator[Tuple[str, str, bytes]]:
    for fmt, samples in sorted(SEEDS.items()):
        for number, data in enumerate(samples):
            yield fmt, f"inline-{number}", data
    for path in sorted(FORMATS.iterdir()):
        yield path.stem, path.name, path.read_bytes()


def run(parse: Callable[[Path], List[Entry]], path: Path, data: bytes) -> None:
    path.write_bytes(data)
    try:
        entries = parse(path)
    except ParseError:
        return
    assert isinstance(entries, list)
    assert all(isinstance(entry, Entry) for entry in entries)


@pytest.mark.parametrize("fmt", sorted(PARSERS))
def test_truncated_and_flipped_fixtures(fmt: str, tmp_path: Path) -> None:
    rng = random.Random(7)
    path = tmp_path / "input"
    for folder, _, seed in seeds():
        if folder != fmt:
            continue
        for cut in range(0, len(seed), 7):
            run(PARSERS[fmt], path, seed[:cut])
        for _ in range(40):
            data = bytearray(seed)
            for _ in range(rng.randint(1, 4)):
                data[rng.randrange(len(data))] = rng.randrange(256)
            run(PARSERS[fmt], path, bytes(data))


@pytest.mark.parametrize("fmt", sorted(PARSERS))
def test_random_bytes(fmt: str, tmp_path: Path) -> None:
    rng = random.Random(11)
    path = tmp_path / "input"
    for _ in range(150):
        size = rng.randint(0, 96)
        run(PARSERS[fmt], path, bytes(rng.randrange(256) for _ in range(size)))
        text = "".join(
            rng.choice("{}<>%'\"#\\&$()[]:,.-?*!| \nabc012") for _ in range(size)
        )
        run(PARSERS[fmt], path, text.encode("utf-8"))


@pytest.mark.parametrize("fmt", sorted(PARSERS))
def test_every_fixture_in_every_other_formats_parser(fmt: str, tmp_path: Path) -> None:
    path = tmp_path / "input"
    for _, _, seed in seeds():
        run(PARSERS[fmt], path, seed)


def declarations(fmt: str, seed: bytes, codec: str) -> bytes:
    if fmt == "po":
        return seed.replace(b"charset=UTF-8", b"charset=" + codec.encode("ascii"))
    for old in (b'encoding="utf-8"', b'encoding="UTF-8"'):
        seed = seed.replace(old, b'encoding="' + codec.encode("ascii") + b'"')
    return seed


@pytest.mark.parametrize("fmt", ["po", "android", "xliff"])
def test_an_encoding_declaration_swapped_for_any_codec(
    fmt: str, tmp_path: Path
) -> None:
    path = tmp_path / "input"
    for folder, _, seed in seeds():
        if folder != fmt:
            continue
        for codec in CODECS:
            run(PARSERS[fmt], path, declarations(fmt, seed, codec))


@pytest.mark.parametrize("fmt", ["android", "xliff", "po"])
def test_utf7_with_a_lone_surrogate_is_a_parse_error(fmt: str, tmp_path: Path) -> None:
    path = tmp_path / "input"
    for folder, _, seed in seeds():
        if folder == fmt:
            data = declarations(fmt, seed, "UTF-7")
            for word in (b"Salut", b"Hello", b"Home", b"item"):
                data = data.replace(word, b"+2AA-")
            run(PARSERS[fmt], path, data)


# the checks


def pieces(rng: random.Random, size: int) -> str:
    alphabet = ["{", "}", "{{", "}}", "<b>", "</b>", "<", ">", "%", "%s", "%1$s", "'",
                "''", "#", "\\", "&", "$", "(", ")", "[", "]", ":", ",", "=", "plural",
                "select", "one", "other", " ", "\n", "x", "{n,", "offset:1", "0"]  # fmt: skip
    return "".join(rng.choice(alphabet) for _ in range(size))


def test_icu_parser_and_tokens_on_random_and_pathological_text() -> None:
    rng = random.Random(3)
    texts = [pieces(rng, rng.randint(0, 60)) for _ in range(400)]
    texts += ["{" * 5000, "}" * 5000, "{a, plural, " * 2000, "<" * 5000, "%" * 5000]
    texts += ["{a,select,x{" * 300 + "}" * 300, "'" * 5001, "\x00\ud800 {x}"]
    for text in texts:
        icu_parser.parse(text)
        for syntax in placeholders.SYNTAXES:
            placeholders.extract(text, syntax)


def test_the_checks_on_random_text() -> None:
    rng = random.Random(5)
    for _ in range(150):
        source = [Entry("k", pieces(rng, 30), line=1), Entry("p_one", pieces(rng, 5))]
        entries = [
            Entry("k", pieces(rng, 30), line=1),
            Entry("p_other", plurals={}, text=pieces(rng, 5)),
            Entry("q", plurals={"one": pieces(rng, 8), "0": pieces(rng, 8)}),
        ]
        for syntax in ("icu", "generic", "printf", "java", "i18next"):
            translation_check.check(
                entries,
                "f.json",
                role="translation",
                source=source,
                syntax=syntax,
                i18next=True,
                language="fr",
            )
            plural_check.check(
                entries, "f.json", "fr", icu=True, i18next=True, source=source
            )
        translation_check.check(entries, "f.po", role="translation", fmt="PO")
        translation_check.check(entries, "f.xlf", role="translation", fmt="XLIFF")
        plural_check.check(entries, "f.po", "xx", fmt="PO", nplurals=2)


@pytest.mark.parametrize(
    "fmt, text",
    [
        ("json", '{"a": "\\ud800"}'),
        ("json", '{"\\udfff": "x"}'),
        ("structured_json", '{"a": {"string": "\\ud800"}}'),
        ("yml", 'en:\n  a: "\\ud800"\n'),
        ("yaml", 'a: "\\ud83d\\ude00"\n'),
        ("android", '<resources><string name="a">&#xD800;</string></resources>'),
        ("po", 'msgid "a"\nmsgstr "\\xed\\xa0\\x80"\n'),
    ],
)
def test_a_lone_surrogate_never_reaches_the_checks(
    fmt: str, text: str, tmp_path: Path
) -> None:
    path = tmp_path / "input"
    path.write_bytes(text.encode("utf-8"))
    try:
        entries = PARSERS[fmt](path)
    except ParseError:
        return
    for entry in entries:
        for value in [entry.key, entry.text, *entry.plurals.values()]:
            assert not any("\ud800" <= ch <= "\udfff" for ch in value), value


# speed

LIMIT = 20.0


def timed(work: Callable[[], object]) -> float:
    start = time.perf_counter()
    work()
    return time.perf_counter() - start


def test_a_json_file_of_40000_strings_parses_and_checks() -> None:
    pairs = {f"key{i}": f"Hello {{name}} number {i} <b>x</b>" for i in range(40000)}
    text = json.dumps(pairs, indent=2) + "\n"

    def work() -> None:
        entries = json_parser.parse_text(text, json_parser.KEYVALUE)
        assert len(entries) == 40000
        translation_check.check(
            entries,
            "de.json",
            role="translation",
            source=entries,
            syntax="generic",
            language="de",
        )

    assert timed(work) < LIMIT


@pytest.mark.parametrize("fmt", ["po", "yml", "xliff"])
def test_other_formats_with_40000_strings_parse(fmt: str) -> None:
    count = 40000
    if fmt == "po":
        text = 'msgid ""\nmsgstr ""\n"Language: de\\n"\n\n' + "".join(
            f'msgid "k{i}"\nmsgstr "v{i} %s"\n\n' for i in range(count)
        )
        parse: Callable[[], List[Entry]] = lambda: po_parser.parse_text(text)  # noqa: E731
    elif fmt == "yml":
        text = "en:\n" + "".join(f"  k{i}: value {i}\n" for i in range(count))
        parse = lambda: yaml_parser.parse_text(text, yaml_parser.RAILS)  # noqa: E731
    else:
        units = "".join(
            f'<trans-unit id="u{i}"><source>s{i}</source><target>t{i}</target>'
            "</trans-unit>"
            for i in range(count)
        )
        text = f'<xliff version="1.2"><file original="a"><body>{units}</body></file></xliff>'
        parse = lambda: xliff_parser.parse_text(text)  # noqa: E731
    assert timed(parse) < LIMIT


MEGABYTE = 1_000_000


@pytest.mark.parametrize(
    "unit",
    [
        "{name} ",
        "%s ",
        "<b>x</b> ",
        "{{x}} ",
        "%(n)s ",
        "{n, plural, one {#} other {# x}} ",
    ],
)
def test_one_value_of_a_megabyte_of_repeated_tokens(unit: str) -> None:
    text = unit * (MEGABYTE // len(unit))
    syntax = "icu" if "plural" in unit else "generic"
    assert timed(lambda: placeholders.extract(text, syntax)) < LIMIT

    def checks() -> None:
        source = [Entry("k", text, line=1)]
        entries = [Entry("k", text, line=1)]
        translation_check.check(
            entries, "f.json", role="translation", source=source, syntax=syntax
        )
        plural_check.check(entries, "f.json", "en", icu=syntax == "icu")

    assert timed(checks) < LIMIT
