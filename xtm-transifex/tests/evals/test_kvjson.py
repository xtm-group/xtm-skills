"""Tests for the eval fakes' KEYVALUEJSON reader and writer."""

from __future__ import annotations

from pathlib import Path

import pytest
from evals.fakes import kvjson

ROOT = Path(__file__).resolve().parents[2]
LINKED = ROOT / "evals" / "fixtures" / "shop-linked" / "src" / "locales"


def test_parse_gives_each_key_with_its_value_and_line() -> None:
    data = b'{\n  "a": "One",\n  "b.c": "Two {name}"\n}\n'
    assert kvjson.parse(data) == [("a", "One", 2), ("b.c", "Two {name}", 3)]


def test_parse_accepts_a_byte_order_mark() -> None:
    data = b'\xef\xbb\xbf{\n  "a": "One"\n}\n'
    assert kvjson.parse(data) == [("a", "One", 2)]


def test_parse_reads_escapes_in_keys_and_values() -> None:
    data = '{"k\\"q": "caf\\u00e9 \\n"}'.encode()
    assert kvjson.parse(data) == [('k"q', "café \n", 1)]


@pytest.mark.parametrize(
    "data",
    [b'{"a": {"b": "nested"}}', b'{"a": 1}', b'{"a": ["x"]}', b'{"a": null}', b'["a"]'],
)
def test_parse_rejects_what_is_not_a_flat_map_of_strings(data: bytes) -> None:
    with pytest.raises(kvjson.UnsupportedFormat):
        kvjson.parse(data)


def test_parse_gives_the_line_of_invalid_json() -> None:
    with pytest.raises(kvjson.ParseError) as raised:
        kvjson.parse(b'{\n  "a": "One",\n  "b" "Two"\n}\n')
    assert raised.value.line == 3
    assert raised.value.detail


def test_parse_rejects_bytes_that_are_not_utf8() -> None:
    with pytest.raises(kvjson.ParseError) as raised:
        kvjson.parse(b'{"a": "\xff"}')
    assert raised.value.line is None


def test_render_writes_the_fixture_style() -> None:
    out = kvjson.render([("a", "One"), ("b", "Zwei – drei")])
    assert out == '{\n  "a": "One",\n  "b": "Zwei – drei"\n}\n'.encode()


@pytest.mark.parametrize("name", ["en.json", "fr.json", "de.json"])
def test_the_linked_files_round_trip_byte_for_byte(name: str) -> None:
    data = (LINKED / name).read_bytes()
    pairs = [(key, value) for key, value, _ in kvjson.parse(data)]
    assert kvjson.render(pairs) == data


@pytest.mark.parametrize(
    "data", [b'{\n  "a": "x",\n  "a": "y"\n}\n', b'{\n  "a": 1,\n  "a": "x"\n}\n']
)
def test_a_duplicate_key_is_a_parse_error_with_its_line(data: bytes) -> None:
    with pytest.raises(kvjson.ParseError) as err:
        kvjson.parse(data)
    assert err.value.line == 3
    assert "a" in err.value.detail
