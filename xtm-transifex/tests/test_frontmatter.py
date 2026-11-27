from __future__ import annotations

import pytest
from checks.frontmatter import find_h2_headings, find_links, split_frontmatter

SKILL = """---
name: sync
description: >-
  Push and pull strings with Transifex.
  Use it when the project is set up.
---
# Title

Body line.
"""


def test_splits_frontmatter_from_body() -> None:
    fm, body, offset = split_frontmatter(SKILL)
    assert fm["name"] == "sync"
    assert body.startswith("# Title")
    assert offset == 6


def test_folded_description_is_joined() -> None:
    fm, _, _ = split_frontmatter(SKILL)
    assert fm["description"] == (
        "Push and pull strings with Transifex. Use it when the project is set up."
    )


def test_literal_multiline_description_keeps_newlines() -> None:
    text = "---\nname: a\ndescription: |\n  one\n  two\n---\nbody\n"
    fm, _, _ = split_frontmatter(text)
    assert fm["description"] == "one\ntwo\n"


def test_no_frontmatter_returns_empty_mapping_and_whole_text() -> None:
    fm, body, offset = split_frontmatter("# Just a body\n")
    assert fm == {}
    assert body == "# Just a body\n"
    assert offset == 0


def test_crlf_file_is_split_the_same() -> None:
    fm, body, offset = split_frontmatter(SKILL.replace("\n", "\r\n"))
    assert fm["name"] == "sync"
    assert body.splitlines()[0] == "# Title"
    assert offset == 6


def test_unclosed_frontmatter_raises() -> None:
    with pytest.raises(ValueError, match="not closed"):
        split_frontmatter("---\nname: a\nbody\n")


def test_non_mapping_frontmatter_raises() -> None:
    with pytest.raises(ValueError, match="mapping"):
        split_frontmatter("---\n- a\n- b\n---\nbody\n")


def test_invalid_yaml_raises() -> None:
    with pytest.raises(ValueError, match="YAML"):
        split_frontmatter("---\nname: [unclosed\n---\nbody\n")


def test_empty_frontmatter_is_an_empty_mapping() -> None:
    fm, body, offset = split_frontmatter("---\n---\nbody\n")
    assert fm == {}
    assert body == "body\n"
    assert offset == 2


def test_finds_links_and_images_with_line_numbers() -> None:
    body = "See [a](references/a.md) and\n![img](pic.png 'Title') here.\n"
    assert [(link.line, link.target) for link in find_links(body)] == [
        (1, "references/a.md"),
        (2, "pic.png"),
    ]


def test_link_with_anchor_and_angle_brackets() -> None:
    body = "[x](#anchor) [y](<my file.md>)\n"
    assert [link.target for link in find_links(body)] == ["#anchor", "my file.md"]


def test_links_inside_backtick_fence_are_ignored() -> None:
    body = "[in](a.md)\n```\n[out](b.md)\n```\n[after](c.md)\n"
    assert [link.target for link in find_links(body)] == ["a.md", "c.md"]


def test_links_inside_tilde_fence_and_longer_fence_are_ignored() -> None:
    body = "~~~md\n[x](a.md)\n~~~\n````\n```\n[y](b.md)\n```\n````\n[z](c.md)\n"
    assert [link.target for link in find_links(body)] == ["c.md"]


def test_indented_fence_up_to_three_spaces_counts() -> None:
    body = "   ```\n[x](a.md)\n   ```\n[y](b.md)\n"
    assert [link.target for link in find_links(body)] == ["b.md"]


def test_links_inside_inline_code_are_ignored() -> None:
    body = "Write `[x](a.md)` as text, but [y](b.md) is a link.\n"
    assert [link.target for link in find_links(body)] == ["b.md"]


def test_finds_h2_headings_with_line_numbers() -> None:
    body = "# One\n## Rules\ntext\n### Deep\n## Steps ##\n"
    assert [(h.line, h.text) for h in find_h2_headings(body)] == [
        (2, "Rules"),
        (5, "Steps"),
    ]


def test_rules_heading_inside_fence_is_ignored() -> None:
    body = "## Intro\n```md\n## Rules\n```\n"
    assert [h.text for h in find_h2_headings(body)] == ["Intro"]


def test_unclosed_fence_hides_the_rest() -> None:
    body = "```\n## Rules\n"
    assert find_h2_headings(body) == []


def test_closing_fence_must_use_the_same_character() -> None:
    body = "```\n~~~\n## Rules\n```\n## After\n"
    assert [h.text for h in find_h2_headings(body)] == ["After"]


def test_finds_reference_style_definitions() -> None:
    body = 'See [t][ref].\n\n[ref]: ../x.md\n   [two]: <y.md> "title"\n'
    assert [(link.line, link.target) for link in find_links(body)] == [
        (3, "../x.md"),
        (4, "y.md"),
    ]


def test_reference_definition_indented_four_spaces_is_code() -> None:
    assert find_links("    [ref]: x.md\n") == []


def test_inline_code_with_triple_backticks_is_not_a_fence() -> None:
    body = "```tx push``` is the command.\n\n## Rules\n\n[x](missing.md)\n"
    assert [h.text for h in find_h2_headings(body)] == ["Rules"]
    assert [link.target for link in find_links(body)] == ["missing.md"]


def test_a_real_fence_still_hides_its_content() -> None:
    body = "```bash\n[x](missing.md)\n```\n[y](there.md)\n"
    assert [link.target for link in find_links(body)] == ["there.md"]


def test_footnotes_and_prose_are_not_link_definitions() -> None:
    body = "[^1]: A footnote.\n[Note]: keep this short.\n"
    assert find_links(body) == []


def test_reference_definitions_are_links() -> None:
    body = '[ref]: ../x.md\n[r]: other.md "Title"\n[a]: <b.md>\n'
    assert [link.target for link in find_links(body)] == ["../x.md", "other.md", "b.md"]


def test_link_target_with_balanced_parentheses() -> None:
    body = "[b](references/a(1).md) and [c](d.md)\n"
    assert [link.target for link in find_links(body)] == ["references/a(1).md", "d.md"]
