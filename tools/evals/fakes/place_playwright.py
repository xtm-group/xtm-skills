"""Put the fake `playwright` package on an import path. Dev tooling; never shipped."""

from __future__ import annotations

import shutil
from pathlib import Path

__all__ = ["place"]

FAKE = Path(__file__).resolve().parent / "fake_playwright"
TOOLS = Path(__file__).resolve().parents[2]


def place(dest: Path) -> None:
    """Copy the fake to `<dest>/playwright/`.

    A generated `_harness.py` names the `tools/` import root, from which the
    fake loads the record writer, so it runs under `-I` as well.
    """
    target = Path(dest) / "playwright"
    shutil.rmtree(target, ignore_errors=True)  # never mixed with another copy
    shutil.copytree(FAKE, target, ignore=shutil.ignore_patterns("__pycache__"))
    (target / "_harness.py").write_text(f"TOOLS = {str(TOOLS)!r}\n", encoding="utf-8")
