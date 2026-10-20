"""Shared pytest setup.

Puts the plugin's script folders on `sys.path` once, so tests import shipped
modules by file name, as the scripts themselves do.
"""

from __future__ import annotations

import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "plugin"

for folder in [PLUGIN / "scripts", *sorted((PLUGIN / "skills").glob("*/scripts"))]:
    if folder.is_dir() and str(folder) not in sys.path:
        sys.path.append(str(folder))
