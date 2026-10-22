"""Dev-only: write the plural table of `plugin/scripts/plural_rules.py`.

Reads saved pages of Transifex's `GET /languages` response and rewrites the block
between the `# BEGIN plural table` and `# END plural table` markers, with the
date. A language's `plural_rules` keys are its categories (their number is
`nplurals`) and `plural_equation` its formula; a bad category set fails and
leaves the file untouched. Nothing is fetched.

uv run python tools/plural_table.py <pages saved from the API>... [--date YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SCRIPTS = Path(__file__).resolve().parents[1] / "plugin" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from locale_entries import CATEGORIES  # noqa: E402
from script_result import ok, run  # noqa: E402

TARGET = _SCRIPTS / "plural_rules.py"
BEGIN, END = "# BEGIN plural table", "# END plural table"

Row = Tuple[Tuple[str, ...], str]


def table(pages: List[Dict[str, Any]]) -> Dict[str, Row]:
    rows: Dict[str, Row] = {}
    for page in pages:
        for item in page["data"]:
            attrs = item["attributes"]
            code = attrs["code"]
            rules = attrs["plural_rules"]
            equation = attrs["plural_equation"]
            if not isinstance(rules, dict) or not rules:
                raise ValueError(f"{code}: no plural rules")
            if not set(rules) <= set(CATEGORIES) or "other" not in rules:
                raise ValueError(f"{code}: unexpected rules {sorted(rules)}")
            if not isinstance(equation, str) or not equation.strip():
                raise ValueError(f"{code}: no plural equation")
            cats = tuple(c for c in CATEGORIES if c in rules)
            rows[attrs["code"]] = (cats, f"nplurals={len(cats)}; plural={equation};")
    return dict(sorted(rows.items()))


def write(paths: List[str], day: datetime.date, target: Path = TARGET) -> int:
    pages = [json.loads(Path(p).read_text(encoding="utf-8")) for p in paths]
    rows = table(pages)
    text = target.read_text(encoding="utf-8")
    if (
        text.count(BEGIN) != 1
        or text.count(END) != 1
        or text.index(BEGIN) > text.index(END)
    ):
        raise ValueError(f"{target.name} needs one BEGIN and one END marker")
    head, rest = text.split(BEGIN, 1)
    tail = rest.split(END, 1)[1]
    lines = [
        BEGIN,
        f"# Written by tools/plural_table.py on {day.isoformat()}.",
        "# fmt: off",
        "_TABLE: Dict[str, Tuple[Tuple[str, ...], str]] = {",
    ]
    lines += [
        f"    {code!r}: ({cats!r}, {forms!r})," for code, (cats, forms) in rows.items()
    ]
    lines += ["}", "# fmt: on", END]
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(head + "\n".join(lines) + tail)
    return len(rows)


def main(argv: Optional[List[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Write the plural table.")
    parser.add_argument("pages", nargs="+", help="saved pages of GET /languages")
    parser.add_argument("--target", default=str(TARGET))
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    args = parser.parse_args(argv)
    count = write(args.pages, datetime.date.fromisoformat(args.date), Path(args.target))
    ok({"languages": count})


if __name__ == "__main__":
    run(main)
