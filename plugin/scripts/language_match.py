"""Match a name to a Transifex language code.

One place for the rules every step shares: a name such as `pt-br`, `zh_Hans` or
`sr-Latn` against the list of codes in `language_codes`, always answering with the
list's own spelling. The list is passed in, so a test can use a small one.
Standard library only; no network access.
"""

from __future__ import annotations

import functools
import re
from typing import AbstractSet, Dict, FrozenSet, List, Optional

# What may follow a language in a name such as `pt-br`, `zh_Hans` or `es-419`: a region
# (two letters in any case, or three digits) or a script (capitalised, like `Latn`).
REGION_OR_SCRIPT = re.compile(r"[A-Za-z]{2}|[0-9]{3}|[A-Z][a-z]{3}")
_NAME_PARTS = re.compile(r"[-_]")
_SCRIPT = re.compile(r"[A-Z][a-z]{3}")
_SCRIPT_NAMES = {"latn": "latin"}


@functools.lru_cache(maxsize=4)
def _index(codes: FrozenSet[str]) -> Dict[str, List[str]]:
    """The language codes grouped by their name with `-` and `_` equal and case ignored."""
    index: Dict[str, List[str]] = {}
    for code in codes:
        index.setdefault(blind(code), []).append(code)
    return index


def blind(name: str) -> str:
    """A name with `-` read as `_` and case ignored."""
    return name.replace("-", "_").lower()


def match(name: str, codes: AbstractSet[str]) -> Optional[str]:
    """The language code a name stands for, in the list's own spelling, or None.

    An exact match on the name as written wins. Otherwise `-` and `_` count as
    equal and case is ignored, and the match is used only when exactly one code
    fits (`pt-BR` gives `pt_BR`, `az@arab` gives `az@Arab`); two or more fit
    gives no match.
    """
    if name in codes:
        return name
    found = _index(frozenset(codes)).get(blind(name), [])
    return found[0] if len(found) == 1 else None


def split(name: str, codes: AbstractSet[str]) -> Optional[str]:
    """The language of a name split into language plus region or script, or None.

    The region or script must have the shape of one (`fr-CA`, `sr-Latn`, `es-419`).
    A script that the list holds with the language gives that code (`sr-Latn` is
    `sr@latin`, `az-Arab` is `az@Arab`, `zh-Hant-TW` is `zh-Hant`); otherwise only
    the language part is looked up.
    """
    parts = _NAME_PARTS.split(name)
    if len(parts) > 1 and all(REGION_OR_SCRIPT.fullmatch(part) for part in parts[1:]):
        script = parts[1]
        if _SCRIPT.fullmatch(script):
            for candidate in (
                f"{parts[0]}-{script}",
                f"{parts[0]}@{_SCRIPT_NAMES.get(script.lower(), script)}",
                f"{parts[0]}@{script}",
            ):
                code = match(candidate, codes)
                if code is not None:
                    return code
        return match(parts[0], codes)
    return None


def language(name: str, codes: AbstractSet[str]) -> Optional[str]:
    """The list code a name stands for, whole first, else split; None when none.

    Whole means the name matches a listed code exactly, or with `-` and `_` equal
    and case ignored when exactly one code fits. The result is always a listed code.
    """
    return match(name, codes) or split(name, codes)
