"""One example string from a repo, to follow through each setup type.

The string comes from a source locale file first. Without one it comes from the
code: a JSX or HTML text node, or a quoted literal. Either way it is a short
phrase a person would read: two to eight words, starting with a letter, at most
80 characters, with no placeholder and no tag. In code, URLs, paths, class
lists, imports, log calls, directives, comment lines and triple-quoted strings
(docstrings) are skipped.

Files are read as data and never executed. Standard library only; no network
access; nothing is written.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

import assess_files
import assess_locales
import locale_model
import locale_tokens
import textfile

MAX_CODE_FILES = 200
MAX_CODE_BYTES = 256 * 1024
MIN_WORDS = 2
MAX_WORDS = 8
MAX_CHARS = 80

# Files whose `<tag>text</tag>` is read as markup.
_MARKUP_SUFFIXES = (
    ".js .jsx .mjs .cjs .tsx .vue .svelte .astro .html .htm .erb .jinja .jinja2 .j2 .hbs .php"
).split()

# Files where `#` starts a comment.
_HASH_COMMENT_SUFFIXES = (".py", ".rb")

PathLike = Union[str, "os.PathLike[str]"]

_TEXT_NODE = re.compile(r"<[A-Za-z][\w:.\-]*(?:\s(?:[^<>]|=>)*)?>([^<>{}]+)<")
_LITERAL = re.compile(r"""(?<![\w\\])(["'])((?:\\.|(?!\1)[^\\\n])*)\1""")
_NOT_PROSE_CHARS = re.compile(r"[=;(){}\[\]`]")
# The value of these attributes is a class list: always skipped. The name must
# not end a longer word (`subclass:`); a `-` or `:` before it is fine (`:class`,
# `v-bind:class`).
_CLASS_ATTRIBUTE = re.compile(
    r"(?<!\w)(?:class|className|classList|ngClass)\s*[=:]\s*\{?\s*$"
)
# A string argument of these calls is a class name, never text a person reads.
# The name must not end a longer word (`myclassList`); earlier arguments of the
# same call may come first.
_CLASS_LIST_CALL = re.compile(
    r"""(?<!\w)classList\s*\??\.\s*(?:add|remove|toggle|replace)\s*\("""
    r"""(?:\s*(?:"[^"]*"|'[^']*'|[^\s,()"']+)\s*,)*\s*$"""
)
# The value of these attributes is not text a person reads (`data-id` too, but
# not `valid` or `grid`).
_WORD_ATTRIBUTE = re.compile(
    r"(?<!\w)(?:id|href|src|style|key|rel|type)\s*[=:]\s*\{?\s*$"
)
# The value of these attributes (`=` only, so `{ name: "Save" }` stays) is meta data.
_META_ATTRIBUTE = re.compile(r"(?<!\w)(?:content|name|charset)\s*=\s*\{?\s*$")
# A value assigned to a name that holds a secret is never shown as an example.
_SECRET_ASSIGNMENT = re.compile(
    r"(?<![A-Za-z])(?:\w*[_-])?(?:[a-z]+(?=[A-Z]))?"
    r"(?:pass|password|passwd|pwd|secret|token|api_?key|key|auth"
    r"|Pass|Password|Secret|Token|ApiKey|Key|Auth"
    r"|PASS|PASSWORD|SECRET|TOKEN|API_?KEY|KEY|AUTH)"
    r"\s*[=:]\s*\{?\s*$"
)
# `/* ... */` and `<!-- ... -->` spans, to blank out before looking for strings.
_BLOCK_COMMENT = re.compile(r"/\*|\*/|<!--|-->")
# Outside a class attribute, a value is a class list when every word is a
# lowercase token and more than half of them hold one of these marks.
_CLASS_WORD = re.compile(r"^[a-z0-9:/_-]+$")
_CLASS_MARK = re.compile(r"[-_:/]")
# An array item key: `list..0..` (JSON, YAML) or `name[0]` (Android).
_ARRAY_KEY = re.compile(r"\.\.\d+\.\.")
_ANDROID_ARRAY_KEY = re.compile(r"\[\d+\]$")
_SKIPPED_LINE = re.compile(
    r"""(?x)
    ^\s*import\b
    | ^\s*from\s+\S+\s+import\b
    | ^\s*export\b.*\bfrom\b
    | \brequire\s*\(
    | \bimport\s*\(
    | ^\s*["']use\s+\w+["']\s*;?\s*$
    | \b(?:console\.\w+|(?:logger|logging|log|Log|Logger)\.\w+
        |print|println|puts|NSLog|printf)\s*\(
    """
)
_ESCAPED_QUOTE = re.compile(r"""\\(["'])""")
# A line whose stripped text starts with one of these is a comment.
_COMMENT_STARTS = ("#", "//", "/*", "*")
_TRIPLE_QUOTE = re.compile(r'"""|\'\'\'')
# A literal with this text is a directive wherever it sits on the line.
_DIRECTIVE = re.compile(r"use (?:strict|client|server)")
# How far before a literal the attribute and class list patterns look. An
# attribute name with its `=` or `:` takes under 20 characters and a class list
# call with a few earlier arguments well under this; reading the whole line
# instead makes a long one-line file (minified code) quadratic.
_CONTEXT_CHARS = 256


def _fits(text: str) -> bool:
    """True for a phrase a person would read: length, words, first letter, no tokens."""
    text = text.strip()
    if not text or len(text) > MAX_CHARS or not text[0].isalpha():
        return False
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate would fail the handoff write
        return False
    if not MIN_WORDS <= len(text.split()) <= MAX_WORDS:
        return False
    found = locale_tokens.extract(text, "generic")
    return not found.tokens and not found.errors


# -- source locale files ---------------------------------------------------------


def _is_array_item(key: str, fmt: str) -> bool:
    """True for an entry that is one item of an array, not a plain string."""
    if _ARRAY_KEY.search(key):
        return True
    return fmt == assess_locales.ANDROID and bool(_ANDROID_ARRAY_KEY.search(key))


def _from_locale_file(repo: PathLike, name: str, fmt: str) -> Optional[Dict[str, Any]]:
    try:
        path = textfile.guard_path(repo, name, written=False)
        if os.path.getsize(path) > assess_locales.MAX_FILE_BYTES:
            return None
        if assess_files.is_generated_text(textfile.read_text(path)[0]):
            return None
        parsed = assess_locales.parse_file(str(path), fmt)
    except (OSError, ValueError, RecursionError, textfile.PathRefused):
        return None
    # A parser can return units and errors together (a duplicate name after earlier units).
    if parsed is None or parsed.errors or parsed.not_checked is not None:
        return None
    for unit in parsed.units:
        if unit.kind != locale_model.STRING or not unit.values:
            continue
        if _is_array_item(unit.key, fmt):
            continue
        if unit.source_text is not None:
            text, line = unit.source_text, unit.line
        else:
            text, line = unit.values[0].text, unit.values[0].line
        if _fits(text):
            return {
                "text": text.strip(),
                "file": name,
                "line": line,
                "origin": "locale",
            }
    return None


# -- code files --------------------------------------------------------------------


def _read_code(repo: PathLike, name: str) -> Optional[str]:
    try:
        path = textfile.guard_path(repo, name, written=False)
        with open(path, "rb") as handle:
            data = handle.read(MAX_CODE_BYTES)
    except (OSError, textfile.PathRefused):
        return None
    return data.decode("utf-8-sig", errors="replace")


def _is_class_list(text: str) -> bool:
    words = text.split()
    if not words or not all(_CLASS_WORD.match(w) for w in words):
        return False
    marked = sum(1 for w in words if _CLASS_MARK.search(w))
    return marked * 2 > len(words)


def _is_link_or_path(text: str) -> bool:
    lowered = text.lower()
    if any("=" in word for word in text.split()):
        return True  # `width=device-width, initial-scale=1.0`
    if "://" in text or lowered.startswith(("www.", "mailto:")):
        return True
    return any(
        "/" in word or "\\" in word or word.startswith((".", "~", "www."))
        for word in text.split()
    )


def _mask_triple_quoted(line: str, quote: Optional[str]) -> Tuple[str, Optional[str]]:
    """Blank out the triple-quoted parts of a line.

    `quote` is the triple quote still open from an earlier line, if any. Returns
    the line with those parts as spaces, so positions stay, and the triple quote
    left open at its end.
    """
    spans: List[Tuple[int, int]] = []
    start = 0
    for match in _TRIPLE_QUOTE.finditer(line):
        if quote is None:
            quote, start = match.group(), match.start()
        elif match.group() == quote:
            spans.append((start, match.end()))
            quote = None
    if quote is not None:
        spans.append((start, len(line)))
    parts: List[str] = []
    kept = 0
    for begin, end in spans:
        parts += [line[kept:begin], " " * (end - begin)]
        kept = end
    parts.append(line[kept:])
    return "".join(parts), quote


def _mask_block_comments(line: str, inside: bool) -> Tuple[str, bool]:
    """Blank out the `/* */` and `<!-- -->` parts of a line; `inside` is a comment still open.

    Returns the line with those parts as spaces, so positions stay, and whether a
    comment is still open at its end.
    """
    parts: List[str] = []
    kept = start = 0
    for match in _BLOCK_COMMENT.finditer(line):
        token = match.group()
        if not inside and token in ("/*", "<!--"):
            inside, start = True, match.start()
        elif inside and token in ("*/", "-->"):
            parts += [line[kept:start], " " * (match.end() - start)]
            kept, inside = match.end(), False
    if inside:
        parts += [line[kept:start], " " * (len(line) - start)]
        kept = len(line)
    parts.append(line[kept:])
    return "".join(parts), inside


def _cut_hash_comment(line: str) -> str:
    """The line without a trailing `# ...` comment that starts outside a string."""
    quote = ""
    for index, char in enumerate(line):
        if quote:
            if char == "\\":
                continue
            if char == quote and line[index - 1] != "\\":
                quote = ""
        elif char in "\"'":
            quote = char
        elif char == "#":
            return line[:index]
    return line


def _literal_candidates(line: str) -> List[Tuple[int, str]]:
    found: List[Tuple[int, str]] = []
    for match in _LITERAL.finditer(line):
        context = max(0, match.start() - _CONTEXT_CHARS)
        if (
            _CLASS_ATTRIBUTE.search(line, context, match.start())
            or _WORD_ATTRIBUTE.search(line, context, match.start())
            or _META_ATTRIBUTE.search(line, context, match.start())
            or _SECRET_ASSIGNMENT.search(line, context, match.start())
            or _CLASS_LIST_CALL.search(line, context, match.start())
        ):
            continue
        text = _ESCAPED_QUOTE.sub(r"\1", match.group(2))
        if "\\" in text:  # an escape sequence, not prose
            continue
        if _DIRECTIVE.fullmatch(text):
            continue
        found.append((match.start(), text))
    return found


def _text_node_candidates(line: str) -> List[Tuple[int, str]]:
    found: List[Tuple[int, str]] = []
    for match in _TEXT_NODE.finditer(line):
        text = " ".join(match.group(1).split())
        if _NOT_PROSE_CHARS.search(text):
            continue
        found.append((match.start(1), text))
    return found


def _from_code_text(name: str, text: str) -> Optional[Dict[str, Any]]:
    suffix = os.path.splitext(name)[1].lower()
    markup = suffix in _MARKUP_SUFFIXES
    quote: Optional[str] = None
    commented = False
    # split on `\n` only: `splitlines` also cuts at a form feed or U+2028
    for number, line in enumerate(text.split("\n"), 1):
        line, quote = _mask_triple_quoted(line, quote)
        if not commented and line.lstrip().startswith(("//", "#")):
            continue  # a `/*` in a line comment opens nothing
        line, commented = _mask_block_comments(line, commented)
        if suffix in _HASH_COMMENT_SUFFIXES:
            line = _cut_hash_comment(line)
        if line.lstrip().startswith(_COMMENT_STARTS) or _SKIPPED_LINE.search(line):
            continue
        candidates = _literal_candidates(line)
        if markup:
            candidates += _text_node_candidates(line)
        for _, candidate in sorted(candidates):
            if (
                _fits(candidate)
                and not _is_link_or_path(candidate)
                and not _is_class_list(candidate)
            ):
                return {
                    "text": candidate.strip(),
                    "file": name,
                    "line": number,
                    "origin": "code",
                }
    return None


# -- the example -------------------------------------------------------------------


def find_example(
    repo: PathLike,
    source_files: Iterable[Tuple[str, str]],
    code_files: Iterable[str],
) -> Dict[str, Any]:
    """Find the example string of one app.

    `source_files` are `(repo-relative path, format)` pairs of the app's source
    locale files; `code_files` are the repo-relative paths of its code files
    (tests already left out). Source files are tried in the order given, code
    files in sorted order, the first 200 only, and the first 256 KB of each. A file
    with a generated marker (`assess_files.is_generated_text`) is skipped.

    Returns `{"example", "flags"}`. `example` is `{"text", "file", "line",
    "origin"}` (`origin` is `locale` or `code`), or `None` with the flag
    `no-user-facing-string` when nothing fits.
    """
    for name, fmt in source_files:
        found = _from_locale_file(repo, name, fmt)
        if found is not None:
            return {"example": found, "flags": []}
    for name in sorted(code_files)[:MAX_CODE_FILES]:
        text = _read_code(repo, name)
        if text is None or assess_files.is_generated_text(text):
            continue
        found = _from_code_text(name, text)
        if found is not None:
            return {"example": found, "flags": []}
    return {"example": None, "flags": ["no-user-facing-string"]}
