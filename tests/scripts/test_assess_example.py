"""Unit tests for the example string: a source locale file first, then the code."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import assess_example
import pytest
from assess_helpers import Content, write_files

Source = Tuple[str, str]


def find(
    root: Path,
    files: Dict[str, Content],
    sources: Optional[List[Source]] = None,
    code: Optional[List[str]] = None,
) -> Dict[str, Any]:
    write_files(root, files)
    return assess_example.find_example(root, sources or [], code or [])


def example_of(
    root: Path,
    files: Dict[str, Content],
    sources: Optional[List[Source]] = None,
    code: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    found = find(root, files, sources, code)["example"]
    assert found is None or isinstance(found, dict)
    return found


# -- from a source locale file -------------------------------------------------


def test_the_first_fitting_entry_of_a_source_json_file(tmp_path: Path) -> None:
    text = '{\n  "a": "Hi",\n  "b": "Welcome back",\n  "c": "Save your changes"\n}\n'
    result = example_of(
        tmp_path,
        {"src/locales/en.json": text},
        [("src/locales/en.json", "KEYVALUEJSON")],
    )
    assert result == {
        "text": "Welcome back",
        "file": "src/locales/en.json",
        "line": 3,
        "origin": "locale",
    }


def test_the_locale_file_wins_over_the_code(tmp_path: Path) -> None:
    result = example_of(
        tmp_path,
        {
            "en.json": json.dumps({"greeting": "Welcome back"}),
            "src/App.jsx": "export const A = () => <h1>Hello from code</h1>;\n",
        },
        [("en.json", "KEYVALUEJSON")],
        ["src/App.jsx"],
    )
    assert result is not None
    assert result["origin"] == "locale"
    assert result["text"] == "Welcome back"


@pytest.mark.parametrize(
    "value",
    [
        "Hi",
        "Hello {name}, welcome",
        "Hello {{name}} again",
        "You have %s items",
        "Hello %(name)s again",
        "Press <b>here</b> now",
        "Press <br/> now",
        "2 items left",
        "One two three four five six seven eight nine",
        "abcdefghij abcdefghij abcdefghij abcdefghij abcdefghij abcdefghij abcdefghij abcdefghij",
        "",
        "   ",
    ],
    ids=[
        "one-word",
        "icu-argument",
        "double-brace",
        "printf",
        "named-printf",
        "tag",
        "void-tag",
        "digit-first",
        "nine-words",
        "over-eighty",
        "empty",
        "blank",
    ],
)
def test_entries_that_do_not_fit_are_skipped(tmp_path: Path, value: str) -> None:
    text = json.dumps({"first": value, "second": "Save your changes"}, indent=2)
    result = example_of(
        tmp_path, {"en.json": text + "\n"}, [("en.json", "KEYVALUEJSON")]
    )
    assert result is not None
    assert result["text"] == "Save your changes"


def test_eight_words_and_eighty_characters_still_fit(tmp_path: Path) -> None:
    eight = "one two three four five six seven eight"
    text = json.dumps({"a": eight})
    result = example_of(tmp_path, {"en.json": text}, [("en.json", "KEYVALUEJSON")])
    assert result is not None and result["text"] == eight
    edge = "abcdefghi " * 7 + "abcdefghij"
    assert len(edge) == 80 and len(edge.split()) == 8
    result = example_of(
        tmp_path / "other",
        {"en.json": json.dumps({"a": edge})},
        [("en.json", "KEYVALUEJSON")],
    )
    assert result is not None and result["text"] == edge


def test_a_structured_json_source(tmp_path: Path) -> None:
    text = json.dumps({"greeting": {"string": "Welcome back"}})
    result = example_of(tmp_path, {"en.json": text}, [("en.json", "STRUCTURED_JSON")])
    assert result is not None and result["text"] == "Welcome back"
    assert result["origin"] == "locale"


def test_a_rails_yaml_source(tmp_path: Path) -> None:
    text = "en:\n  hi: Ok\n  greeting: Welcome back\n"
    result = example_of(
        tmp_path, {"config/locales/en.yml": text}, [("config/locales/en.yml", "YML")]
    )
    assert result == {
        "text": "Welcome back",
        "file": "config/locales/en.yml",
        "line": 3,
        "origin": "locale",
    }


def test_a_generic_yaml_source(tmp_path: Path) -> None:
    text = "greeting: Welcome back\n"
    result = example_of(
        tmp_path, {"i18n/en.yaml": text}, [("i18n/en.yaml", "YAML_GENERIC")]
    )
    assert result is not None and result["text"] == "Welcome back"


def test_a_po_source_uses_the_message_id(tmp_path: Path) -> None:
    text = (
        'msgid ""\n'
        'msgstr ""\n'
        '"Content-Type: text/plain; charset=UTF-8\\n"\n'
        "\n"
        'msgid "Sign in to continue"\n'
        'msgstr ""\n'
    )
    result = example_of(
        tmp_path, {"locale/messages.pot": text}, [("locale/messages.pot", "PO")]
    )
    assert result == {
        "text": "Sign in to continue",
        "file": "locale/messages.pot",
        "line": 5,
        "origin": "locale",
    }


def test_an_android_source_skips_plurals(tmp_path: Path) -> None:
    text = (
        "<resources>\n"
        '    <plurals name="items">\n'
        '        <item quantity="one">Open the one settings page</item>\n'
        '        <item quantity="other">Open the settings pages</item>\n'
        "    </plurals>\n"
        '    <string name="settings">Open settings</string>\n'
        "</resources>\n"
    )
    path = "app/src/main/res/values/strings.xml"
    result = example_of(tmp_path, {path: text}, [(path, "ANDROID")])
    assert result is not None
    assert result["text"] == "Open settings"
    assert result["line"] == 6


def test_an_xliff_source_uses_the_source_text(tmp_path: Path) -> None:
    text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">\n'
        '  <file source-language="en" target-language="fr" datatype="plaintext" original="x">\n'
        "    <body>\n"
        '      <trans-unit id="1"><source>Welcome back</source><target></target></trans-unit>\n'
        "    </body>\n"
        "  </file>\n"
        "</xliff>\n"
    )
    result = example_of(tmp_path, {"i18n/en.xlf": text}, [("i18n/en.xlf", "XLIFF")])
    assert result is not None
    assert result["text"] == "Welcome back"
    assert result["origin"] == "locale"


def test_the_next_source_file_is_tried_when_one_has_nothing(tmp_path: Path) -> None:
    files: Dict[str, Content] = {
        "a/en.json": json.dumps({"x": "Hi"}),
        "b/en.json": json.dumps({"x": "Welcome back"}),
    }
    result = example_of(
        tmp_path, files, [("a/en.json", "KEYVALUEJSON"), ("b/en.json", "KEYVALUEJSON")]
    )
    assert result is not None
    assert result["file"] == "b/en.json"


def test_a_generated_source_file_and_a_generated_code_file_are_skipped(
    tmp_path: Path,
) -> None:
    files: Dict[str, Content] = {
        "a/en.po": '# @generated by a tool\nmsgid "Welcome back"\nmsgstr ""\n',
        "src/gen.js": "// Code generated. DO NOT EDIT.\nconst a = <p>Generated text here</p>;\n",
        "src/app.js": "const a = <p>Hello from the app</p>;\n",
    }
    result = example_of(
        tmp_path, files, [("a/en.po", "PO")], ["src/gen.js", "src/app.js"]
    )
    assert result is not None
    assert result["file"] == "src/app.js"


def test_a_source_file_that_does_not_parse_is_skipped(tmp_path: Path) -> None:
    files: Dict[str, Content] = {
        "a/en.json": '{"x": "Welcome back",,}',
        "b/en.json": json.dumps({"x": "Save your changes"}),
    }
    result = example_of(
        tmp_path, files, [("a/en.json", "KEYVALUEJSON"), ("b/en.json", "KEYVALUEJSON")]
    )
    assert result is not None
    assert result["file"] == "b/en.json"


def _json_of_size(size: int) -> str:
    head = '{"a": "Welcome back", "pad": "'
    tail = '"}'
    text = head + "x" * (size - len(head) - len(tail)) + tail
    assert len(text.encode("utf-8")) == size
    return text


def test_a_source_file_of_exactly_2_mb_is_read(tmp_path: Path) -> None:
    text = _json_of_size(2 * 1024 * 1024)
    result = example_of(tmp_path, {"en.json": text}, [("en.json", "KEYVALUEJSON")])
    assert result is not None
    assert result["text"] == "Welcome back"


def test_a_source_file_just_over_2_mb_is_skipped(tmp_path: Path) -> None:
    text = _json_of_size(2 * 1024 * 1024 + 1)
    found = find(
        tmp_path,
        {"en.json": text, "src/a.js": "const a = 'From the code';\n"},
        [("en.json", "KEYVALUEJSON")],
        ["src/a.js"],
    )
    example = found["example"]
    assert example is not None
    assert example["origin"] == "code"


def test_a_source_file_that_does_not_parse_falls_back_to_the_code(
    tmp_path: Path,
) -> None:
    found = find(
        tmp_path,
        {"en.json": '{"x": "Welcome back",,}', "a.js": "const a = 'From the code';\n"},
        [("en.json", "KEYVALUEJSON")],
        ["a.js"],
    )
    assert found["example"]["origin"] == "code"


@pytest.mark.parametrize(
    ("name", "fmt", "text"),
    [
        ("en.yml", "YML", "en:\n  a: Welcome back\n  b: 'oops\n"),
        ("en.yaml", "YAML_GENERIC", "a: Welcome back\nb: 'oops\n"),
        ("en.pot", "PO", 'msgid "Welcome back"\nmsgstr ""\n\nmsgid "oops\nmsgstr ""\n'),
        (
            "strings.xml",
            "ANDROID",
            '<resources>\n<string name="a">Welcome back</string>\n'
            '<string name="b">oops</resources>\n',
        ),
        (
            "en.xlf",
            "XLIFF",
            '<xliff version="1.2"><file><body><trans-unit id="1">'
            "<source>Welcome back</source></trans-unit>"
            '<trans-unit id="2"><source>oops</body></file></xliff>',
        ),
    ],
    ids=["yml", "yaml", "po", "android", "xliff"],
)
def test_a_source_file_that_does_not_parse_in_any_format_falls_back_to_the_code(
    tmp_path: Path, name: str, fmt: str, text: str
) -> None:
    found = find(
        tmp_path,
        {name: text, "a.js": "const a = 'From the code';\n"},
        [(name, fmt)],
        ["a.js"],
    )
    assert found["example"]["origin"] == "code"
    assert found["example"]["text"] == "From the code"


PLURAL_SOURCES = {
    "keyvalue-json-array": (
        "en.json",
        "KEYVALUEJSON",
        '{\n  "list": ["Open the first page", "Open the second page"],\n'
        '  "plain": "Open settings"\n}\n',
    ),
    "structured-json-array": (
        "en.json",
        "STRUCTURED_JSON",
        '{\n  "list": {"string": ["Open the first page", "Open the second page"]},\n'
        '  "plain": {"string": "Open settings"}\n}\n',
    ),
    "yaml-plural": (
        "config/locales/en.yml",
        "YML",
        "en:\n  items:\n    one: Open the one page\n    other: Open the many pages\n"
        "  plain: Open settings\n",
    ),
    "yaml-array": (
        "i18n/en.yaml",
        "YAML_GENERIC",
        "list:\n  - Open the first page\n  - Open the second page\nplain: Open settings\n",
    ),
    "android-array": (
        "app/src/main/res/values/strings.xml",
        "ANDROID",
        "<resources>\n"
        '    <string-array name="pages">\n'
        "        <item>Open the first page</item>\n"
        "    </string-array>\n"
        '    <plurals name="items">\n'
        '        <item quantity="one">Open the one page</item>\n'
        '        <item quantity="other">Open the many pages</item>\n'
        "    </plurals>\n"
        '    <string name="plain">Open settings</string>\n'
        "</resources>\n",
    ),
    "po-plural": (
        "locale/messages.pot",
        "PO",
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "Open the one page"\nmsgid_plural "Open the many pages"\n'
        'msgstr[0] ""\nmsgstr[1] ""\n\n'
        'msgid "Open settings"\nmsgstr ""\n',
    ),
}


@pytest.mark.parametrize("case", sorted(PLURAL_SOURCES))
def test_plural_and_array_entries_before_a_plain_entry_give_the_plain_entry(
    tmp_path: Path, case: str
) -> None:
    name, fmt, text = PLURAL_SOURCES[case]
    result = example_of(tmp_path, {name: text}, [(name, fmt)])
    assert result is not None
    assert result["text"] == "Open settings"
    assert result["origin"] == "locale"


@pytest.mark.parametrize(
    "fmt", ["CHROME", "STRINGS", "XCSTRINGS", "ARB", "RESX", "PROPERTIES"]
)
def test_formats_this_step_does_not_read_are_skipped(tmp_path: Path, fmt: str) -> None:
    result = example_of(
        tmp_path, {"x/en.json": json.dumps({"a": "Welcome back"})}, [("x/en.json", fmt)]
    )
    assert result is None


def test_a_missing_source_file_is_skipped(tmp_path: Path) -> None:
    found = find(tmp_path, {}, [("gone/en.json", "KEYVALUEJSON")])
    assert found["example"] is None


@pytest.mark.skipif(
    os.name == "nt", reason="creating a symlink needs a privilege on Windows"
)
def test_a_source_file_that_links_outside_the_repo_is_not_read(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    repo = tmp_path / "repo"
    write_files(outside, {"en.json": json.dumps({"a": "Secret words here"})})
    repo.mkdir()
    os.symlink(outside / "en.json", repo / "en.json")
    found = assess_example.find_example(repo, [("en.json", "KEYVALUEJSON")], [])
    assert found["example"] is None


# -- from the code ---------------------------------------------------------------


def code_example(tmp_path: Path, name: str, text: str) -> Optional[Dict[str, Any]]:
    return example_of(tmp_path, {name: text}, code=[name])


def test_a_jsx_text_node(tmp_path: Path) -> None:
    text = "export const A = () => (\n  <div>\n    <h1>Welcome back to the app</h1>\n  </div>\n);\n"
    assert code_example(tmp_path, "src/A.jsx", text) == {
        "text": "Welcome back to the app",
        "file": "src/A.jsx",
        "line": 3,
        "origin": "code",
    }


def test_an_html_text_node(tmp_path: Path) -> None:
    text = '<html>\n<body>\n<p class="lead">Sign in to continue</p>\n</body>\n</html>\n'
    assert code_example(tmp_path, "index.html", text) == {
        "text": "Sign in to continue",
        "file": "index.html",
        "line": 3,
        "origin": "code",
    }


def test_a_quoted_literal(tmp_path: Path) -> None:
    text = "const a = 1;\nconst label = 'Save your changes';\n"
    assert code_example(tmp_path, "src/label.js", text) == {
        "text": "Save your changes",
        "file": "src/label.js",
        "line": 2,
        "origin": "code",
    }


def test_a_double_quoted_literal_in_python(tmp_path: Path) -> None:
    text = 'title = "Your account settings"\n'
    result = code_example(tmp_path, "app/views.py", text)
    assert result is not None
    assert result["text"] == "Your account settings"
    assert result["origin"] == "code"


def test_an_attribute_with_prose_counts(tmp_path: Path) -> None:
    text = 'const a = <input placeholder="Enter your name" />;\n'
    result = code_example(tmp_path, "src/a.jsx", text)
    assert result is not None
    assert result["text"] == "Enter your name"


@pytest.mark.parametrize(
    "line",
    [
        'const u = "Visit https://example.com/docs now";',
        'const u = "See www.example.com for more";',
        'const p = "src/components/Header file";',
        'const p = "../shared/utils helper";',
        'const c = <div className="flex items-center gap-2">x</div>;',
        'const c = <div class="btn btn-primary large">x</div>;',
        'const c = "flex items-center gap-2";',
        'const c = "text-sm font-bold";',
        'const c = "md:flex hover:bg-red w-1/2";',
        'import { thing } from "some package name";',
        'import x from "pkg other";',
        'const m = require("some other pkg");',
        'console.log("Something went wrong here");',
        'console.error("Could not load data");',
        'logger.info("Starting the server now");',
        'print("Starting the server now")',
        'logging.warning("Could not load data")',
        '"use strict";',
        "'use client';",
        'const one = "Hi";',
        'const t = "Hello {name}, welcome";',
        'const t = "Hello ${name} and welcome";',
        'const t = "Press <b>here</b> now";',
        'const t = "1 item left in cart";',
        'const t = "One two three four five six seven eight nine";',
    ],
    ids=[
        "url",
        "www",
        "path",
        "relative-path",
        "class-name-attribute",
        "class-attribute",
        "utility-classes",
        "two-utility-classes",
        "variants-and-fractions",
        "import",
        "import-default",
        "require",
        "console-log",
        "console-error",
        "logger",
        "print",
        "logging",
        "use-strict",
        "use-client",
        "one-word",
        "placeholder",
        "template-expression",
        "tag",
        "digit-first",
        "nine-words",
    ],
)
def test_strings_that_are_not_user_facing_are_skipped(
    tmp_path: Path, line: str
) -> None:
    text = f"{line}\nconst label = 'Save your changes';\n"
    result = code_example(tmp_path, "src/x.jsx", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 2


@pytest.mark.parametrize(
    "line",
    [
        '<a href="Read more here">x</a>',
        '<input type="Submit button" />',
        '<div id="Main content area">x</div>',
        '<img src="Company logo image" />',
        '<p style="Bold and large">x</p>',
        '<li key="Item number one">x</li>',
        '<link rel="Style sheet file" />',
        '<div class="Read more here">x</div>',
        '<div className="Read more here">x</div>',
        '<div :class="Read more here">x</div>',
        '<div ngClass="Read more here">x</div>',
        "const o = { type: 'Submit button' };",
    ],
    ids=[
        "href",
        "type",
        "id",
        "src",
        "style",
        "key",
        "rel",
        "class",
        "class-name",
        "vue-class",
        "ng-class",
        "object-type",
    ],
)
def test_the_value_of_a_non_text_attribute_is_never_the_example(
    tmp_path: Path, line: str
) -> None:
    text = f"{line}\nconst label = 'Save your changes';\n"
    result = code_example(tmp_path, "src/x.jsx", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 2


@pytest.mark.parametrize("value", ["e-mail address", "step 1 of 3", "Sign-in now"])
def test_prose_with_a_dash_or_digit_is_not_a_class_list(
    tmp_path: Path, value: str
) -> None:
    result = code_example(tmp_path, "src/x.js", f"const t = '{value}';\n")
    assert result is not None
    assert result["text"] == value


def test_a_prose_class_value_is_still_skipped_in_a_class_attribute(
    tmp_path: Path,
) -> None:
    text = '<div class="e-mail address">x</div>\nconst a = "Save your changes";\n'
    result = code_example(tmp_path, "src/x.jsx", text)
    assert result is not None
    assert result["line"] == 2


def test_the_first_match_of_a_file_by_position_wins(tmp_path: Path) -> None:
    text = "const a = 'First label here';\nconst b = <p>Second label here</p>;\n"
    result = code_example(tmp_path, "src/x.jsx", text)
    assert result is not None
    assert result["text"] == "First label here"


def test_a_comparison_is_not_a_text_node(tmp_path: Path) -> None:
    text = "if (a > b && c < d) { run(); }\nconst label = 'Save your changes';\n"
    result = code_example(tmp_path, "src/x.js", text)
    assert result is not None
    assert result["text"] == "Save your changes"


def test_code_files_are_read_in_sorted_order(tmp_path: Path) -> None:
    files: Dict[str, Content] = {
        "b.js": "const a = 'From file b';\n",
        "a.js": "const a = 'From file a';\n",
    }
    result = example_of(tmp_path, files, code=["b.js", "a.js"])
    assert result is not None
    assert result["file"] == "a.js"


def test_only_the_first_two_hundred_code_files_are_read(tmp_path: Path) -> None:
    names = [f"f{i:03d}.js" for i in range(201)]
    files: Dict[str, Content] = {name: "const a = 1;\n" for name in names}
    files[names[200]] = "const a = 'Hidden in the last';\n"
    assert example_of(tmp_path, files, code=names) is None
    files[names[199]] = "const a = 'Found in the two hundredth';\n"
    result = example_of(tmp_path, files, code=names)
    assert result is not None
    assert result["file"] == names[199]


def test_only_the_first_256_kb_of_a_code_file_is_read(tmp_path: Path) -> None:
    padding = "// " + "x" * 100 + "\n"
    head = padding * (256 * 1024 // len(padding) + 2)
    files: Dict[str, Content] = {
        "big.js": head + "const a = 'Beyond the limit';\n",
        "small.js": "// " + "y" * 200 + "\nconst a = 'Within the limit';\n",
    }
    result = example_of(tmp_path, files, code=["big.js"])
    assert result is None
    result = example_of(tmp_path, files, code=["small.js"])
    assert result is not None
    assert result["text"] == "Within the limit"


def _ending_at(size: int) -> str:
    """A file whose string literal ends, closing quote included, at byte `size`."""
    statement = "const a = 'Straddles the limit'"
    filler = "// " + "x" * (size - len(statement) - 4) + "\n"
    text = filler + statement + ";\n"
    assert text.index(statement) + len(statement) == size
    return text


def test_a_string_ending_at_exactly_256_kb_is_read(tmp_path: Path) -> None:
    result = example_of(tmp_path, {"edge.js": _ending_at(256 * 1024)}, code=["edge.js"])
    assert result is not None
    assert result["text"] == "Straddles the limit"


def test_a_string_ending_one_byte_past_256_kb_is_not_read(tmp_path: Path) -> None:
    result = example_of(
        tmp_path, {"edge.js": _ending_at(256 * 1024 + 1)}, code=["edge.js"]
    )
    assert result is None


def test_a_code_file_that_is_not_text_is_skipped(tmp_path: Path) -> None:
    files: Dict[str, Content] = {
        "bad.js": b"\xff\xfe\x00\x00\x80\x81 not text at all\n",
        "good.js": "const a = 'Hello there friend';\n",
    }
    result = example_of(tmp_path, files, code=["bad.js", "good.js"])
    assert result is not None
    assert result["file"] == "good.js"


def test_a_missing_code_file_is_skipped(tmp_path: Path) -> None:
    files: Dict[str, Content] = {"good.js": "const a = 'Hello there friend';\n"}
    result = example_of(tmp_path, files, code=["gone.js", "good.js"])
    assert result is not None
    assert result["file"] == "good.js"


@pytest.mark.skipif(
    os.name == "nt", reason="creating a symlink needs a privilege on Windows"
)
def test_a_code_file_that_links_outside_the_repo_is_not_read(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    repo = tmp_path / "repo"
    write_files(outside, {"x.js": "const a = 'Secret words here';\n"})
    repo.mkdir()
    os.symlink(outside / "x.js", repo / "x.js")
    assert assess_example.find_example(repo, [], ["x.js"])["example"] is None


# -- nothing found ---------------------------------------------------------------


def test_nothing_found_is_null_with_the_flag(tmp_path: Path) -> None:
    found = find(tmp_path, {"a.js": "const a = 1;\n"}, code=["a.js"])
    assert found == {"example": None, "flags": ["no-user-facing-string"]}


def test_no_files_at_all_is_null_with_the_flag(tmp_path: Path) -> None:
    found = assess_example.find_example(tmp_path, [], [])
    assert found == {"example": None, "flags": ["no-user-facing-string"]}


def test_a_found_example_has_no_flag(tmp_path: Path) -> None:
    found = find(tmp_path, {"a.js": "const a = 'Hello there';\n"}, code=["a.js"])
    assert found["flags"] == []


def test_the_inputs_are_left_alone(tmp_path: Path) -> None:
    write_files(tmp_path, {"a.js": "const a = 'Hello there';\n"})
    sources: List[Source] = []
    code = ["a.js"]
    assess_example.find_example(tmp_path, sources, code)
    assert sources == [] and code == ["a.js"]


# -- word boundaries of the attribute names ----------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        'const valid = "Invalid email address";',
        'const o = { invalid: "Something went wrong here" };',
        'const keyboard = "Press any key to continue";',
        '<Field subtype="Choose your plan" />',
        'const grid = "Show the full grid";',
        'const o = { subclass: "Pick your subclass now" };',
    ],
    ids=["valid", "invalid", "keyboard", "subtype", "grid", "subclass"],
)
def test_a_name_that_only_ends_like_a_skipped_attribute_is_not_skipped(
    tmp_path: Path, line: str
) -> None:
    result = code_example(tmp_path, "src/x.jsx", f"{line}\nconst z = 'Zzz later on';\n")
    assert result is not None
    assert result["line"] == 1


@pytest.mark.parametrize(
    "line",
    [
        '<div :class="Read more here">x</div>',
        '<div v-bind:class="Read more here">x</div>',
        '<div data-id="Main content area">x</div>',
        '<div classList="Read more here">x</div>',
        "const o = { classList: 'Read more here' };",
        'el.classList.add("btn-primary");',
    ],
    ids=[
        "vue-class",
        "vue-bind-class",
        "data-id",
        "class-list-attribute",
        "class-list-key",
        "class-list-call",
    ],
)
def test_prefixed_attribute_names_are_still_skipped(tmp_path: Path, line: str) -> None:
    text = f"{line}\nconst label = 'Save your changes';\n"
    result = code_example(tmp_path, "src/x.jsx", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 2


def test_a_class_list_needs_every_token_lowercase(tmp_path: Path) -> None:
    result = code_example(tmp_path, "src/x.js", "const t = 'Sign-in Log-out now';\n")
    assert result is not None
    assert result["text"] == "Sign-in Log-out now"


def test_a_braced_class_name_value_is_skipped(tmp_path: Path) -> None:
    text = '<div className={"Read more here"}>x</div>\nconst a = "Save changes now";\n'
    result = code_example(tmp_path, "src/x.jsx", text)
    assert result is not None
    assert result["line"] == 2


# -- backslashes inside a literal --------------------------------------------------


def test_an_escaped_quote_inside_a_literal_is_unescaped(tmp_path: Path) -> None:
    result = code_example(
        tmp_path, "src/x.js", 'const a = "Say \\"hello\\" to them";\n'
    )
    assert result is not None
    assert result["text"] == 'Say "hello" to them'


@pytest.mark.parametrize(
    "line",
    [
        'const a = "Open C:\\\\temp now";',
        'const a = "Line one\\nline two";',
    ],
    ids=["escaped-backslash", "escape-sequence"],
)
def test_a_literal_with_another_backslash_is_skipped(tmp_path: Path, line: str) -> None:
    result = code_example(
        tmp_path, "src/x.js", f"{line}\nconst b = 'Save changes now';\n"
    )
    assert result is not None
    assert result["line"] == 2


# -- file name suffixes ------------------------------------------------------------


@pytest.mark.parametrize("name", ["page.htm", "page.HTML", "page.Htm"])
def test_a_text_node_is_read_in_any_case_of_an_html_suffix(
    tmp_path: Path, name: str
) -> None:
    result = code_example(tmp_path, name, "<p>Welcome back friend</p>\n")
    assert result is not None
    assert result["text"] == "Welcome back friend"


@pytest.mark.parametrize(
    "line",
    [
        'classList.add("is-active open");',
        "classList.add('is-active open');",
        'el.classList.add("Read more here");',
        "el?.classList?.add('Read more here');",
        'this.$refs.box.classList.toggle("Read more here");',
        'el.classList.remove("Read more here");',
        "el.classList.remove('Read more here');",
        'el.classList.toggle("Read more here", force);',
        'el.classList.replace("Read more", "Read more here");',
        "el.classList.replace('Old text here', 'New text here');",
        'el.classList.add("a-b", "Read more");',
        'el.classList.add("Read more", "c d");',
        'el.classList.add("a-b", "c d");',
        'el.classList.add( "Read more here" );',
        'el.classList.add(label, "Read more here");',
    ],
)
def test_a_string_argument_of_a_class_list_call_is_never_an_example(
    tmp_path: Path, line: str
) -> None:
    text = f"{line}\nconst label = 'Save your changes';\n"
    result = code_example(tmp_path, "src/x.js", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 2


@pytest.mark.parametrize(
    "line",
    [
        'list.add("Read more here");',
        'myclassList.add("Read more here");',
        'el.myclassList.toggle("Read more here");',
        'classList.contains("Read more here");',
        'el.classList.add("a-b"); const t = "Read more here";',
    ],
    ids=[
        "list",
        "longer-name",
        "longer-name-toggle",
        "other-method",
        "after-closed-call",
    ],
)
def test_calls_that_are_not_class_list_calls_can_still_give_an_example(
    tmp_path: Path, line: str
) -> None:
    result = code_example(tmp_path, "src/x.js", f"{line}\nconst z = 'Zzz later on';\n")
    assert result is not None
    assert result["text"] == "Read more here"
    assert result["line"] == 1


# -- comments, docstrings and directives -------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        '# Use "the new flow" for this',
        '    # Use "the new flow" for this',
        '// Keep "the old behaviour" here',
        '/* Keep "the old behaviour" here */',
        ' * Keep "the old behaviour" here',
        '"""Return the user name."""',
        "'''Return the user name.'''",
        '    """Return the user name."""',
        'x = 1; """Return the user name."""',
        'function f() { "use strict"; }',
        "const g = () => { 'use client'; };",
        'x = 1; "use server";',
    ],
    ids=[
        "hash",
        "indented-hash",
        "slashes",
        "block-comment",
        "block-comment-star",
        "docstring",
        "single-quote-docstring",
        "indented-docstring",
        "docstring-after-code",
        "inline-use-strict",
        "inline-use-client",
        "inline-use-server",
    ],
)
def test_comments_docstrings_and_directives_are_skipped(
    tmp_path: Path, line: str
) -> None:
    text = f"{line}\nlabel = 'Save your changes'\n"
    result = code_example(tmp_path, "src/x.py", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 2


@pytest.mark.parametrize("quote", ['"""', "'''"])
def test_a_multi_line_docstring_is_skipped(tmp_path: Path, quote: str) -> None:
    text = (
        f"{quote}\n"
        'Shows "the main page" here.\n'
        "Read 'the user guide' too.\n"
        f"{quote}\n"
        "label = 'Save your changes'\n"
    )
    result = code_example(tmp_path, "app/views.py", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 5


def test_a_docstring_that_opens_and_closes_on_other_lines_is_skipped(
    tmp_path: Path,
) -> None:
    text = (
        'def f():\n    """Return the name.\n\n    See "the user guide" too."""\n'
        '    return "Save your changes"\n'
    )
    result = code_example(tmp_path, "app/views.py", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 5


def test_a_string_after_a_docstring_on_the_same_line_is_found(tmp_path: Path) -> None:
    text = 'def f(): """Return the name."""; return "Save your changes"\n'
    result = code_example(tmp_path, "app/views.py", text)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert result["line"] == 1


def test_the_default_django_manage_file_skips_its_docstrings(tmp_path: Path) -> None:
    text = (
        "#!/usr/bin/env python\n"
        '"""Django\'s command-line utility for administrative tasks."""\n'
        "import os\n\n\n"
        "def main():\n"
        '    """Run administrative tasks."""\n'
        "    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'mysite.settings')\n"
    )
    assert code_example(tmp_path, "manage.py", text) is None


def test_a_use_phrase_that_is_not_a_directive_is_found(tmp_path: Path) -> None:
    result = code_example(tmp_path, "src/x.js", 'const t = "use the new flow";\n')
    assert result is not None
    assert result["text"] == "use the new flow"


# -- long lines --------------------------------------------------------------------


class SearchSpy:
    """Wraps a compiled pattern and records how many characters each search reads."""

    def __init__(self, pattern: "re.Pattern[str]") -> None:
        self.pattern = pattern
        self.longest = 0
        self.calls = 0

    def search(
        self, string: str, pos: int = 0, endpos: int = sys.maxsize
    ) -> "Optional[re.Match[str]]":
        self.calls += 1
        self.longest = max(self.longest, min(endpos, len(string)) - pos)
        return self.pattern.search(string, pos, endpos)


CONTEXT_PATTERNS = ["_CLASS_ATTRIBUTE", "_WORD_ATTRIBUTE", "_CLASS_LIST_CALL"]


def spy_on_context(monkeypatch: pytest.MonkeyPatch) -> List[SearchSpy]:
    spies = [SearchSpy(getattr(assess_example, name)) for name in CONTEXT_PATTERNS]
    for name, spy in zip(CONTEXT_PATTERNS, spies):
        monkeypatch.setattr(assess_example, name, spy)
    return spies


def test_a_long_one_line_file_reads_a_bounded_context_per_literal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # About 200 KB on one line, like a minified data file: each literal looks
    # back a bounded number of characters, not the whole line before it.
    line = 'var e={"a_b":"x-y",' * 10000 + 'label:"Save your changes"};\n'
    spies = spy_on_context(monkeypatch)
    result = code_example(tmp_path, "src/emojis.js", line)
    assert result is not None
    assert result["text"] == "Save your changes"
    assert all(spy.calls > 20000 for spy in spies)
    assert max(spy.longest for spy in spies) <= 256


def test_the_attribute_before_a_literal_still_counts_at_the_end_of_a_long_line(
    tmp_path: Path,
) -> None:
    line = (
        '"x-y",' * 30000 + '<a href="Read more here">x</a>; t = "Save your changes";\n'
    )
    result = code_example(tmp_path, "src/x.js", line)
    assert result is not None
    assert result["text"] == "Save your changes"


def test_a_class_list_call_with_long_earlier_arguments_is_still_skipped(
    tmp_path: Path,
) -> None:
    earlier = ", ".join(f'"is-state-{n}"' for n in range(12))
    text = (
        f'el.classList.add({earlier}, "Read more here");\nconst z = "Zzz later on";\n'
    )
    result = code_example(tmp_path, "src/x.js", text)
    assert result is not None
    assert result["line"] == 2


def test_every_triple_quoted_part_of_a_long_line_is_blanked() -> None:
    line = '"""a""" ' * 25000 + '"Save your changes"'
    masked, quote = assess_example._mask_triple_quoted(line, None)
    assert quote is None
    assert len(masked) == len(line)
    assert masked.strip() == '"Save your changes"'


# -- strings that are not interface text ----------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        'password = "correct horse battery staple"',
        'const apiKey = "Bearer abcdefghij klmnopqr"',
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
    ],
    ids=["password", "apikey", "meta"],
)
def test_a_secret_or_a_non_text_value_is_not_the_example(
    tmp_path: Path, line: str
) -> None:
    result = code_example(tmp_path, "src/x.jsx", f"{line}\nconst z = 'Zzz later on';\n")
    assert result is not None
    assert result["line"] == 2


@pytest.mark.parametrize(
    "source",
    [
        "<!-- <p>Old welcome text here</p> -->\n",
        "/* start\n * <p>Old welcome text here</p>\n */\n",
        "/* <p>Old welcome text</p> */ const a = 1;\n",
    ],
    ids=["html", "block", "inline-block"],
)
def test_text_inside_a_block_comment_is_not_the_example(
    tmp_path: Path, source: str
) -> None:
    lines = source.count("\n")
    result = code_example(tmp_path, "src/x.jsx", source + "const z = 'Zzz later on';\n")
    assert result is not None
    assert result["line"] == lines + 1


def test_a_form_feed_does_not_shift_the_line_number(tmp_path: Path) -> None:
    result = code_example(
        tmp_path, "src/x.js", "a\x0cb\u2028c\nconst z = 'Zzz later on';\n"
    )
    assert result is not None
    assert result["line"] == 2


def test_a_typescript_generic_is_not_read_as_markup(tmp_path: Path) -> None:
    source = (
        "class UsersService extends BaseService<User> implements Resolve<User[]> {}\n"
    )
    assert code_example(tmp_path, "src/x.ts", source) is None


def test_a_json_file_with_a_lone_surrogate_gives_no_example(tmp_path: Path) -> None:
    # the parser refuses a lone surrogate, so the whole file is unreadable
    files: Dict[str, Content] = {
        "en.json": '{"a": "Welcome back \\ud83d friend", "b": "Another fine string"}'
    }
    assert example_of(tmp_path, files, [("en.json", "KEYVALUEJSON")]) is None


def test_a_code_string_with_a_lone_surrogate_is_not_the_example(tmp_path: Path) -> None:
    line = 'const a = "Welcome back \\ud83d friend"; const b = "Another fine string";\n'
    result = code_example(tmp_path, "src/x.js", line)
    assert result is not None
    assert result["text"] == "Another fine string"


@pytest.mark.parametrize(
    "line",
    [
        '{ bypass: "Welcome back to the app" }',
        '{ content: "Welcome back to the app" }',
        '{ name: "Welcome back to the app" }',
    ],
    ids=["bypass", "content", "name"],
)
def test_an_ordinary_property_name_does_not_hide_the_text(
    tmp_path: Path, line: str
) -> None:
    result = code_example(tmp_path, "src/x.js", line + "\n")
    assert result is not None
    assert result["text"] == "Welcome back to the app"


def test_a_block_opener_in_a_line_comment_hides_nothing(tmp_path: Path) -> None:
    source = '// routes under /api/*\nconst t = "Welcome back to the app";\n'
    result = code_example(tmp_path, "src/x.js", source)
    assert result is not None
    assert result["line"] == 2


def test_a_trailing_hash_comment_is_not_the_example(tmp_path: Path) -> None:
    source = 'x = 1  # "Save your work now"\ny = "Welcome back to the app"\n'
    result = code_example(tmp_path, "src/x.py", source)
    assert result is not None
    assert result["line"] == 2


def test_a_hash_inside_a_string_is_not_a_comment(tmp_path: Path) -> None:
    result = code_example(tmp_path, "src/x.py", 'y = "Press # to continue now"\n')
    assert result is not None
    assert result["text"] == "Press # to continue now"


def test_yaml_flow_lists_are_array_items_and_an_alias_is_not_an_entry(
    tmp_path: Path,
) -> None:
    text = (
        "en:\n  days: [Open the first page, Open the second page]\n"
        "  base: &b Open settings now\n  again: *b\n"
    )
    result = example_of(
        tmp_path, {"config/locales/en.yml": text}, [("config/locales/en.yml", "YML")]
    )
    assert result is not None
    assert (result["text"], result["line"]) == ("Open settings now", 3)


def test_an_invalid_locale_file_gives_no_example_from_it(tmp_path: Path) -> None:
    files: Dict[str, Content] = {"en.json": '{"a": "Open the first page",}'}
    assert example_of(tmp_path, files, [("en.json", "KEYVALUEJSON")]) is None
