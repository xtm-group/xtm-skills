"""Split Markdown frontmatter from its body and scan the body outside code fences.

Dev tooling for the repo checks; never shipped. Line numbers returned by
`find_links` and `find_h2_headings` are 1-based within the body; add the
offset returned by `split_frontmatter` to get the line in the file.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List, NamedTuple, Optional, Tuple

import yaml

# a backtick fence's info string holds no backtick, so ```x``` is inline code
_FENCE = re.compile(r"^ {0,3}(`{3,}(?!.*`)|~{3,})(.*)$")
_H2 = re.compile(r"^ {0,3}##(?!#)[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_INLINE_CODE = re.compile(r"(`+).+?\1")
_LINK = re.compile(
    r"!?\[[^\]]*\]\(\s*(<[^>]*>|(?:[^()\s]|\([^()\s]*\))*)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
)

# a definition is `[label]: target` with an optional title; `[^1]: text` is a footnote
_REF_DEFINITION = re.compile(
    r"^ {0,3}\[(?!\^)[^\]]+\]:[ \t]*(\S+)[ \t]*"
    r"(?:(?:\"[^\"]*\"|'[^']*'|\([^)]*\))[ \t]*)?$"
)


class Link(NamedTuple):
    line: int
    target: str


class Heading(NamedTuple):
    line: int
    text: str


def split_frontmatter(text: str) -> Tuple[Dict[str, Any], str, int]:
    """Return (frontmatter mapping, body, number of lines before the body).

    Text without a leading `---` line has no frontmatter: the mapping is empty,
    the body is the whole text and the offset is 0. Raises ValueError for an
    unclosed block, invalid YAML or a block that is not a mapping.
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return {}, text, 0
    for index in range(1, len(lines)):
        if lines[index].rstrip("\r\n") == "---":
            raw = "".join(lines[1:index])
            body = "".join(lines[index + 1 :])
            return _parse(raw), body, index + 1
    raise ValueError("frontmatter is not closed: no closing '---' line")


def _parse(raw: str) -> Dict[str, Any]:
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as error:
        raise ValueError(f"frontmatter is not valid YAML: {error}") from error
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("frontmatter must be a mapping")
    return data


def _lines_outside_fences(body: str) -> Iterator[Tuple[int, str]]:
    """Yield (1-based line number, line) for lines that are not in a code fence."""
    open_fence: Optional[str] = None
    for number, line in enumerate(body.splitlines(), start=1):
        match = _FENCE.match(line)
        if open_fence is None:
            if match:
                open_fence = match.group(1)
                continue
            yield number, line
        elif (
            match
            and match.group(1)[0] == open_fence[0]
            and len(match.group(1)) >= len(open_fence)
            and not match.group(2).strip()
        ):
            open_fence = None


def find_links(body: str) -> List[Link]:
    """Markdown links, images and reference definitions outside code fences and inline code."""
    found: List[Link] = []
    for number, line in _lines_outside_fences(body):
        stripped = _INLINE_CODE.sub(lambda m: " " * len(m.group(0)), line)
        for match in _LINK.finditer(stripped):
            target = match.group(1)
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            found.append(Link(number, target))
        definition = _REF_DEFINITION.match(stripped)
        if definition:
            target = definition.group(1)
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            found.append(Link(number, target))
    return found


def find_h2_headings(body: str) -> List[Heading]:
    """Level-2 headings outside code fences."""
    found: List[Heading] = []
    for number, line in _lines_outside_fences(body):
        match = _H2.match(line)
        if match:
            found.append(Heading(number, match.group(1)))
    return found
