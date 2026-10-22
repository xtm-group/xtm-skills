"""Transifex plural categories and gettext plural formulas per language.

A hand-written, static table. It lists the plural categories and the gettext
formula per language as Transifex defines them, which differ from CLDR in places
(Catalan has only `one` and `other`; Welsh has no `zero` or `few`; French,
Spanish, Italian and Portuguese have `one`, `many` and `other`). Checked on
2026-10-20 against the plural rules the Transifex API returns for each language.
A language that is not confirmed is left out on purpose, so `categories` returns
None for it. Update the table by hand when Transifex changes a language. No
network access at run time, no generated data.

`PLURALS` maps a Transifex language code to its categories in the order `zero`,
`one`, `two`, `few`, `many`, `other`. `PLURAL_FORMS` maps a language to its
gettext `Plural-Forms` value.
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

_ONE_OTHER = ("one", "other")
_ONE_MANY_OTHER = ("one", "many", "other")
_SLAVIC = ("one", "few", "many", "other")
_ONE_FEW_OTHER = ("one", "few", "other")
_ALL = ("zero", "one", "two", "few", "many", "other")


def _formula(nplurals: int, equation: str) -> str:
    return f"nplurals={nplurals}; plural={equation};"


_F_ONE = _formula(1, "0")
_F_TWO = _formula(2, "(n != 1)")
_F_GT_ONE = _formula(2, "(n > 1)")
_F_IS = _formula(2, "(n % 10 != 1 || n % 100 == 11)")
_F_MK = _formula(2, "(n % 10 == 1 && n % 100 != 11) ? 0 : 1")
_F_FR = _formula(3, "(n == 0 || n == 1) ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2")
_F_ES = _formula(3, "n == 1 ? 0 : n != 0 && n % 1000000 == 0 ? 1 : 2")
_F_RU = _formula(
    4,
    "(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<12 || n%100>14) ? 1 : "
    "n%10==0 || (n%10>=5 && n%10<=9) || (n%100>=11 && n%100<=14)? 2 : 3)",
)
_F_UK = _formula(
    4,
    "(n % 1 == 0 && n % 10 == 1 && n % 100 != 11 ? 0 : "
    "n % 1 == 0 && n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? 1 : "
    "n % 1 == 0 && (n % 10 ==0 || (n % 10 >=5 && n % 10 <=9) || "
    "(n % 100 >=11 && n % 100 <=14 )) ? 2: 3)",
)
_F_PL = _formula(
    4,
    "(n==1 ? 0 : (n%10>=2 && n%10<=4) && (n%100<12 || n%100>14) ? 1 : "
    "n!=1 && (n%10>=0 && n%10<=1) || (n%10>=5 && n%10<=9) || "
    "(n%100>=12 && n%100<=14) ? 2 : 3)",
)
_F_CS = _formula(
    4,
    "(n == 1 && n % 1 == 0) ? 0 : (n >= 2 && n <= 4 && n % 1 == 0) ? 1: "
    "(n % 1 != 0 ) ? 2 : 3",
)
_F_SK = _formula(
    4,
    "(n % 1 == 0 && n == 1 ? 0 : n % 1 == 0 && n >= 2 && n <= 4 ? 1 : "
    "n % 1 != 0 ? 2: 3)",
)
_F_LT = _formula(
    4,
    "(n % 10 == 1 && (n % 100 > 19 || n % 100 < 11) ? 0 : "
    "(n % 10 >= 2 && n % 10 <=9) && (n % 100 > 19 || n % 100 < 11) ? 1 : "
    "n % 1 != 0 ? 2: 3)",
)
_F_RO = _formula(3, "(n==1?0:(((n%100>19)||((n%100==0)&&(n!=0)))?2:1))")
_F_HR = _formula(
    3,
    "(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2)",
)
_F_LV = _formula(3, "(n%10==1 && n%100!=11 ? 0 : n != 0 ? 1 : 2)")
_F_SL = _formula(4, "(n%100==1 ? 0 : n%100==2 ? 1 : n%100==3 || n%100==4 ? 2 : 3)")
_F_HE = _formula(3, "(n == 1 && n % 1 == 0) ? 0 : (n == 2 && n % 1 == 0) ? 1: 2")
_F_GA = _formula(5, "(n==1 ? 0 : n==2 ? 1 : n<7 ? 2 : n<11 ? 3 : 4)")
_F_AR = _formula(
    6,
    "n==0 ? 0 : n==1 ? 1 : n==2 ? 2 : n%100>=3 && n%100<=10 ? 3 : "
    "n%100>=11 && n%100<=99 ? 4 : 5",
)
_F_CY = _formula(4, "(n==1) ? 0 : (n==2) ? 1 : (n != 8 && n != 11) ? 2 : 3")

# (categories, formula, language codes)
_GROUPS: Tuple[Tuple[Tuple[str, ...], str, Tuple[str, ...]], ...] = (
    (
        ("other",),
        _F_ONE,
        (
            "id",
            "ja",
            "jv",
            "km",
            "ko",
            "ky",
            "lo",
            "ms",
            "my",
            "th",
            "uz",
            "vi",
            "zh",
            "zh_CN",
            "zh_TW",
        ),
    ),
    (
        _ONE_OTHER,
        _F_TWO,
        (
            "af",
            "az",
            "bg",
            "bn",
            "ca",
            "da",
            "de",
            "el",
            "en",
            "et",
            "eu",
            "fi",
            "fo",
            "gl",
            "gu",
            "hi",
            "hu",
            "ka",
            "kk",
            "ku",
            "ml",
            "mn",
            "mr",
            "nb",
            "ne",
            "nl",
            "nn",
            "no",
            "ps",
            "sq",
            "sv",
            "sw",
            "ta",
            "te",
            "tg",
            "tk",
            "ug",
            "ur",
        ),
    ),
    (_ONE_OTHER, _F_GT_ONE, ("fa", "kn", "tr")),
    (_ONE_OTHER, _F_IS, ("is",)),
    (_ONE_OTHER, _F_MK, ("mk",)),
    (_ONE_MANY_OTHER, _F_FR, ("fr", "pt", "pt_BR", "pt_PT")),
    (_ONE_MANY_OTHER, _F_ES, ("es", "it")),
    (_SLAVIC, _F_RU, ("ru", "be")),
    (_SLAVIC, _F_UK, ("uk",)),
    (_SLAVIC, _F_PL, ("pl",)),
    (_SLAVIC, _F_CS, ("cs",)),
    (_SLAVIC, _F_SK, ("sk",)),
    (_SLAVIC, _F_LT, ("lt",)),
    (_ONE_FEW_OTHER, _F_RO, ("ro",)),
    (_ONE_FEW_OTHER, _F_HR, ("hr", "bs", "sr")),
    (("one", "two", "other"), _F_HE, ("he",)),
    (("zero", "one", "other"), _F_LV, ("lv",)),
    (("one", "two", "few", "other"), _F_SL, ("sl",)),
    (("one", "two", "few", "many", "other"), _F_GA, ("ga",)),
    (_ALL, _F_AR, ("ar",)),
    (("one", "two", "many", "other"), _F_CY, ("cy",)),
)

PLURALS: Dict[str, Tuple[str, ...]] = {}
PLURAL_FORMS: Dict[str, str] = {}
for _cats, _gettext, _langs in _GROUPS:
    for _lang in _langs:
        PLURALS[_lang] = _cats
        PLURAL_FORMS[_lang] = _gettext


def categories(lang: str) -> Optional[Tuple[str, ...]]:
    """The plural categories of a language, or None when it is unknown.

    A `-` reads as `_`. A code with a region or script falls back to its
    language (`fr_CA` reads as `fr`), after an exact match.
    """
    code = lang.replace("-", "_")
    if code in PLURALS:
        return PLURALS[code]
    return PLURALS.get(code.split("_")[0])


def plural_forms(lang: str) -> Optional[str]:
    """The gettext `Plural-Forms` value of a language, or None without one."""
    code = lang.replace("-", "_")
    if code in PLURAL_FORMS:
        return PLURAL_FORMS[code]
    return PLURAL_FORMS.get(code.split("_")[0])
