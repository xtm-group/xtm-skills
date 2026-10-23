"""Dev-only: record what Transifex stores for our format fixtures.

Runs the openformats parsers from a local checkout on `tests/fixtures/formats/`
and writes, per fixture, `tests/fixtures/stored/<format>/<file>.json` (`[key,
text or {category: text}]` rows; a context joins the key as `context\\x04key`)
and `SOURCE.json` with the tool, commit and date of each format. Only our
fixtures and recordings are committed, never openformats code (GPL).

Run it outside the project environment, with an interpreter that has the
checkout's own dependencies (nothing is installed for it):

<other python> tools/record_stored_strings.py --openformats <checkout>

A format whose handler cannot be imported is skipped and named.
"""

from __future__ import annotations

import argparse
import datetime
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[1]
_SCRIPTS = REPO / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from script_result import fail, ok, run  # noqa: E402

TOOL = "tools/record_stored_strings.py"
# fixture folder -> (module, handler class)
HANDLERS: Dict[str, Tuple[str, str]] = {
    "json": ("openformats.formats.json", "JsonHandler"),
    "structured_json": ("openformats.formats.json", "StructuredJsonHandler"),
    "yml": ("openformats.formats.yaml", "I18nYamlHandler"),
    "yaml": ("openformats.formats.yaml", "YamlHandler"),
    "po": ("openformats.formats.po", "PoHandler"),
    "android": ("openformats.formats.android", "AndroidHandler"),
}
RULE_NAMES = {0: "zero", 1: "one", 2: "two", 3: "few", 4: "many", 5: "other"}
# the plural rule numbers of the languages the Rails YAML fixtures use
LANGUAGE_RULES: Dict[str, Tuple[int, ...]] = {
    "en": (1, 5),
    "de": (1, 5),
    "fr": (1, 4, 5),
    "ru": (1, 3, 4, 5),
    "ja": (5,),
}


def _row(item: Any) -> List[Any]:
    key = item.key
    if item.context:
        key = f"{item.context}\x04{key}"
    if item.pluralized:
        forms = {RULE_NAMES[n]: text for n, text in sorted(item.strings.items())}
        return [key, forms]
    return [key, item.string]


def _language(content: str) -> str:
    for line in content.splitlines():
        if (
            line
            and not line.startswith(("#", " ", "-"))
            and line.rstrip().endswith(":")
        ):
            return line.rstrip()[:-1].strip("'\"")
    return ""


def _commit(checkout: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=checkout,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip()


def _record_file(handler: Any, fmt: str, path: Path) -> Any:
    try:
        # decode the bytes as they are: no newline translation
        content = path.read_bytes().decode("utf-8")
        if fmt == "yml":
            language = _language(content)
            handler.set_lang_code(language)
            handler.set_plural_rules(LANGUAGE_RULES[language])
        _, stringset = handler.parse(content)
    except Exception as exc:  # the handler refused the file
        return {"error": f"{type(exc).__name__}: {exc}"}
    return [_row(item) for item in stringset]


def record_all(
    checkout: Path,
    fixtures: Path,
    out: Path,
    day: datetime.date,
    formats: Optional[List[str]] = None,
) -> Dict[str, Any]:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(checkout))
    recorded: List[str] = []
    skipped: Dict[str, str] = {}
    for fmt in formats or sorted(HANDLERS):
        folder = fixtures / fmt
        module_name, class_name = HANDLERS[fmt]
        try:
            handler_class = getattr(importlib.import_module(module_name), class_name)
        except Exception as exc:
            skipped[fmt] = f"{type(exc).__name__}: {exc}"
            continue
        for path in sorted(folder.iterdir()):
            if path.name.startswith("."):
                continue
            rows = _record_file(handler_class(), fmt, path)
            target = out / fmt / f"{path.name}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        recorded.append(fmt)
    out.mkdir(parents=True, exist_ok=True)
    _write_source(out, _commit(checkout), day, recorded)
    return {"recorded": recorded, "skipped": skipped}


def _write_source(
    out: Path, commit: str, day: datetime.date, formats: List[str]
) -> None:
    path = out / "SOURCE.json"
    known: Dict[str, Any] = {}
    if path.is_file():
        try:
            known = dict(
                json.loads(path.read_text(encoding="utf-8")).get("formats", {})
            )
        except (ValueError, AttributeError, TypeError):
            known = {}
    for fmt in formats:
        known[fmt] = {"openformats_commit": commit, "recorded": day.isoformat()}
    source = {"tool": TOOL, "formats": dict(sorted(known.items()))}
    path.write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8")


def _in_project_environment() -> bool:
    prefix = Path(sys.prefix).resolve()
    return prefix == REPO or REPO in prefix.parents


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Record what Transifex stores.")
    parser.add_argument("--openformats", required=True, help="a local checkout")
    parser.add_argument("--fixtures", default=str(REPO / "tests/fixtures/formats"))
    parser.add_argument("--out", default=str(REPO / "tests/fixtures/stored"))
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    parser.add_argument("formats", nargs="*", help=", ".join(sorted(HANDLERS)))
    args = parser.parse_args(argv)
    if [name for name in args.formats if name not in HANDLERS]:
        fail("usage")
    if _in_project_environment():
        fail("run this tool outside the project environment, with the checkout's own")
    result = record_all(
        Path(args.openformats),
        Path(args.fixtures),
        Path(args.out),
        datetime.date.fromisoformat(args.date),
        args.formats or None,
    )
    ok(result)


if __name__ == "__main__":
    run(main)
