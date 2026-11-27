"""The whole check of a large locale file stays fast: parse, plurals, comparison and tokens."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Sequence

import locale_check

# CPU seconds for one whole check: about 5 s on a developer laptop (shared CI
# runners took up to 9.7 s wall clock to run the script). A quadratic
# regression on these inputs takes minutes.
LIMIT = 20.0


def _write(root: Path, files: Dict[str, Dict[str, str]]) -> Path:
    for name, strings in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(strings, ensure_ascii=False), encoding="utf-8")
    return root


def _timed_check(repo: Path, frameworks: Sequence[str] = ()) -> Dict[str, Any]:
    # CPU time, so a busy shared runner's waits don't count
    start = time.process_time()
    found = locale_check.inputs(repo, source_language="en")
    result = locale_check.check(repo, found, frameworks)
    elapsed = time.process_time() - start
    assert elapsed < LIMIT, f"{elapsed:.1f} s"
    return result


def test_a_one_megabyte_value_of_tokens_checks_in_time(tmp_path: Path) -> None:
    # two texts, each parsed on its own: the same tokens, other words
    repo = _write(
        tmp_path,
        {
            "src/locales/en.json": {"k": "{a} " * 250_000},
            "src/locales/de.json": {"k": "{a}." * 250_000},
        },
    )
    result = _timed_check(repo, ["react-intl"])
    assert result["files"]["checked"] == 2
    assert result["findings"] == []


def test_a_one_megabyte_value_near_an_instruction_checks_in_time(
    tmp_path: Path,
) -> None:
    repo = _write(
        tmp_path, {"src/locales/en.json": {"k": "ignore " + "the " * 250_000}}
    )
    result = _timed_check(repo)
    assert result["addressed"] == {"count": 0, "sample": []}


def test_forty_thousand_strings_check_in_time(tmp_path: Path) -> None:
    count = 40_000

    def strings(word: str, items: str) -> Dict[str, str]:
        made = {}
        for i in range(count):
            if i % 10 == 0:
                # the whole value is the plural, as Transifex reads one
                text = "{n, plural, one {# %s <b>%d</b>} other {# %ss <b>%d</b>}}" % (
                    items,
                    i,
                    items,
                    i,
                )
            else:
                text = "%s {name}, %d" % (word, i)
            made[f"page{i // 100}.key{i}"] = text
        return made

    repo = _write(
        tmp_path,
        {
            "src/locales/en.json": strings("Hello", "item"),
            "src/locales/de.json": strings("Hallo", "Artikel"),
        },
    )
    result = _timed_check(repo)
    assert result["files"]["checked"] == 2
    assert {f["syntax"] for f in result["per_file"]} == {"icu"}
    assert result["findings"] == []
