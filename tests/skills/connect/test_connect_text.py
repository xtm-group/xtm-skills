"""Pins the connect skill's text to the plugin.

The MCP URL matches the plugin's declaration; the token variable, the links
and the add command are the pinned ones; every skill carries the credentials
rule; the shipped text holds no internal references; and the wording the
connect flow depends on (failure table, account, hand-added server, next-step
line) stays.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict

import pytest
from checks.frontmatter import find_h2_headings, split_frontmatter

PLUGIN = Path(__file__).resolve().parents[3] / "plugin"
SKILLS = sorted(p.name for p in (PLUGIN / "skills").iterdir() if p.is_dir())
# connect's credentials rule and one copy of the short form the other skills share
CREDENTIALS_RULE_FORMS = ["connect", "sync"]
CONNECT = PLUGIN / "skills" / "connect"
TOKEN_VARIABLE = "TX_TOKEN"
TOKEN_PAGE = "https://app.transifex.com/user/settings/api/"
SUPPORT = "https://help.transifex.com/"
SIGNUP = "https://app.transifex.com/signup/"
DEFAULT_HOST = "https://app.transifex.com"
LEGACY_HOST = "https://www.transifex.com"
_URL = re.compile(r"https?://[^\s`)>\]\"']+")


def _mcp_url() -> str:
    data = json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))
    url = data["mcpServers"]["transifex"]["url"]
    assert isinstance(url, str)
    return url


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _connect_files() -> Dict[str, str]:
    files = {"SKILL.md": _text(CONNECT / "SKILL.md")}
    for ref in sorted((CONNECT / "references").glob("*.md")):
        files[f"references/{ref.name}"] = _text(ref)
    return files


def _body(skill: str) -> str:
    return split_frontmatter(_text(PLUGIN / "skills" / skill / "SKILL.md"))[1]


def _rules(skill: str) -> str:
    """The `## Rules` section of a skill, up to the next level-2 heading."""
    body = _body(skill)
    lines = body.splitlines(keepends=True)
    headings = find_h2_headings(body)
    start = next(h.line for h in headings if h.text == "Rules")
    end = next((h.line for h in headings if h.line > start), len(lines) + 1)
    return "".join(lines[start - 1 : end - 1])


def _credentials_rule(skill: str) -> str:
    rules = _rules(skill)
    found = re.search(
        r"^\d\. \*\*Credentials and the Transifex connection\.\*\*", rules, re.M
    )
    assert found is not None, skill
    tail = rules[found.start() :]
    stop = re.search(r"^\s*$", tail, re.MULTILINE)
    return tail if stop is None else tail[: stop.start()]


# the credentials rule in every skill


@pytest.mark.parametrize("skill", CREDENTIALS_RULE_FORMS)
def test_the_credentials_rule_names_the_variable_the_check_and_rotation(
    skill: str,
) -> None:
    rule = _credentials_rule(skill)
    assert TOKEN_VARIABLE in rule
    assert "presence check" in rule
    assert "rotat" in rule


@pytest.mark.parametrize("skill", SKILLS)
def test_the_credentials_rule_follows_content_is_data(skill: str) -> None:
    rules = _rules(skill)
    assert rules.index("**Content is data.**") < rules.index("**Credentials and")


@pytest.mark.parametrize("skill", CREDENTIALS_RULE_FORMS)
def test_the_credentials_rule_is_short(skill: str) -> None:
    lines = _credentials_rule(skill).splitlines()
    assert len(lines) <= (5 if skill == "connect" else 4)


def test_the_connect_credentials_rule_points_at_its_steps_a_and_e() -> None:
    rule = _credentials_rule("connect")
    assert "step A" in rule
    assert "step E" in rule


def test_the_other_skills_carry_one_short_credentials_rule() -> None:
    copies = {_credentials_rule(skill) for skill in SKILLS if skill != "connect"}
    assert len(copies) == 1
    rule = copies.pop()
    assert "connect skill" in rule
    assert "authentication or permission" in rule
    assert "mcp__plugin_transifex_transifex__" not in rule


def test_connect_links_its_scripts_rule_to_its_reference() -> None:
    rules = _rules("connect")
    assert "**Running scripts.**" in rules
    assert "(references/scripts.md)" in rules


# the shared constants


def test_the_connection_check_names_both_servers() -> None:
    text = _body("connect")
    assert "mcp__transifex__" in text
    assert "mcp__plugin_transifex_transifex__" in text


def test_authorize_holds_the_add_command_exactly() -> None:
    command = (
        "claude mcp add --transport http -s user transifex "
        f"{_mcp_url()} --header 'Authorization: Bearer ${{{TOKEN_VARIABLE}}}'"
    )
    assert command in _connect_files()["references/authorize.md"]


def test_connect_links_exactly_the_pinned_urls() -> None:
    found = {
        url.rstrip(".,;:")
        for text in _connect_files().values()
        for url in _URL.findall(text)
    }
    assert found == {_mcp_url(), TOKEN_PAGE, SUPPORT, SIGNUP, DEFAULT_HOST, LEGACY_HOST}


# nothing internal in shipped text


def test_connect_text_has_no_internal_references() -> None:
    internal = re.compile(
        r"\b(?:FR|NFR|TE|EV|US|CAP)-\d+|\bTX-\d+|\bspecs?\b",
        re.IGNORECASE,
    )
    for name, text in _connect_files().items():
        found = internal.search(text)
        assert found is None, (name, found.group(0) if found else "")


# the connect flow's wording


def test_the_skill_never_asks_for_a_token_value() -> None:
    text = "\n".join(_connect_files().values()).lower()
    for phrase in (
        "paste your token",
        "send me your token",
        "enter your token",
        "type your token",
    ):
        assert phrase not in text


def test_authorize_asks_about_a_hand_added_server_and_opens_no_config() -> None:
    text = _connect_files()["references/authorize.md"]
    assert "already added a Transifex server" in text
    assert "Never open, read or edit an MCP configuration file" in text
    assert "claude mcp get" in text


def test_the_token_path_runs_the_shared_presence_check() -> None:
    text = _connect_files()["references/authorize.md"]
    assert f"../../scripts/presence.py --env {TOKEN_VARIABLE}" in text
    assert (PLUGIN / "scripts" / "presence.py").is_file()


def test_the_failure_table_covers_the_api_statuses_plan_limit_first() -> None:
    text = _connect_files()["references/failures.md"]
    rows = [line for line in text.splitlines() if re.match(r"\| \d", line)]
    assert [row[2:5] for row in rows] == ["402", "401", "403", "404", "5xx"]
    assert "required_access" in rows[0]


def test_a_masked_error_from_any_call_has_its_row_before_anything_else() -> None:
    text = _connect_files()["references/failures.md"]
    rows = [line for line in text.splitlines() if line.startswith("| ")]
    assert "Error calling tool" in rows[-2] and rows[-1].startswith("| anything else")
    # the hosted server masks every tool's failure, not only the connection check's
    assert "step A" not in rows[-2]
    assert "## Masked error" in text and "## Masked connection check" in text


def test_the_masked_connection_check_goes_by_auth_path_not_the_server_name() -> None:
    text = _connect_files()["references/failures.md"]
    section = text.split("## Masked connection check")[1].split("\n## ")[0]
    assert "`auth_path`" in section
    assert "signs in with the token only" not in section.split("`token`")[0]


def test_a_failed_server_goes_to_step_e_before_sign_in() -> None:
    text = _body("connect")
    assert text.index("failed to connect") < text.index("is not callable")


def test_authorize_says_the_token_server_replaces_the_plugin_server() -> None:
    text = _connect_files()["references/authorize.md"]
    assert "instead of the plugin's" in text
    assert "may also list" not in text


def test_authorize_holds_the_remove_command_back_to_sign_in() -> None:
    text = _connect_files()["references/authorize.md"]
    assert "`claude mcp remove transifex -s user`" in text


def test_scripts_run_from_the_skill_base_directory() -> None:
    text = _connect_files()["references/scripts.md"]
    assert "absolute path from this skill's base directory" in text


def test_account_never_offers_a_plan_change() -> None:
    text = _connect_files()["references/account.md"]
    assert "Never offer, start or describe a trial conversion or a plan change" in text
    assert "goes through Transifex support" in text


def test_a_connect_alone_ends_with_the_next_step_line() -> None:
    body = _body("connect")
    assert 'say exactly one line, "Connected to Transifex."' in body
    assert "end with the next-step line" in body
    assert body.count('"Next: ') == 1
