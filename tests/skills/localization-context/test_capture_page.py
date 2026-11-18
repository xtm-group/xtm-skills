"""Tests for the capture script: the mask patterns and `capture` on the fake Playwright."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import Mock

import capture_page
import pytest
import script_result
from capture_page import find, language_mismatch
from evals.fakes import fake_playwright, place_playwright
from evals.fakes.fake_playwright import sync_api

SCRIPTS = (
    Path(__file__).resolve().parents[3] / "plugin/skills/localization-context/scripts"
)
BASE = "http://localhost:5173"
JOB = "capture-job.json"
RESULT = "capture-result.json"
SESSION = {
    "cookies": [{"name": "session", "value": "txfake_session", "domain": "localhost"}],
    "origins": [],
}

Capture = Callable[..., Tuple[object, Dict[str, Any]]]
POSIX = pytest.mark.skipif(os.name == "nt", reason="sends POSIX signals")
PAGE = Path(__file__).resolve().parents[2] / "fixtures" / "capture" / "page.html"


# masks: the patterns


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("ana@example.com", "ana@example.com"),
        ("5551234567@example.com", "5551234567@example.com"),
        (
            "Write to Ana.Lopez+news@Mail.Example.co.uk.",
            "Ana.Lopez+news@Mail.Example.co.uk",
        ),
        ("ana\u00ad@example.com", "ana@example.com"),
        ("ana\u200b@example.com", "ana@example.com"),
        ("\uff41\uff4e\uff41\uff20example.com", "ana@example.com"),
        ("Write to ana.lopez@example.\ncom for help", "ana.lopez@example.com"),
    ],
    ids=[
        "plain",
        "digits",
        "plus-and-subdomain",
        "soft-hyphen",
        "zero-width",
        "full-width",
        "broken-at-a-dot",
    ],
)
def test_an_email_is_found_also_when_format_characters_or_wide_forms_hide_it(
    text: str, match: str
) -> None:
    assert find(text) == [(match, "email")]


@pytest.mark.parametrize(
    "text",
    [
        "Follow @ana or ana@localhost",
        "Event on 2026-11-07, 2026-11-14 and 2026-11-21",
        "Call +30 210 123 4567",
        "Token: ghp_E2Eplanted0123456789abcdefABCDEF0123",
        "Total 1 234 567,89 \u20ac",
        "Order #1234567",
    ],
)
def test_only_emails_are_found_never_dates_numbers_or_tokens(text: str) -> None:
    assert find(text) == []


@pytest.mark.parametrize(
    "card", ["4111 1111 1111 1111", "4111-1111-1111-1111", "378282246310005"]
)
def test_a_card_number_shown_as_text_is_found(card: str) -> None:
    assert find(f"Paid with {card} today") == [(card, "card")]


def test_dates_next_to_each_other_are_no_card_number() -> None:
    assert find("2026-11-142026-11-21") == []


def test_every_email_of_a_text_is_found_in_text_order() -> None:
    text = "Write ana@example.com or bo@example.org"

    assert find(text) == [("ana@example.com", "email"), ("bo@example.org", "email")]


def test_long_text_is_read_in_linear_time() -> None:
    text = "a." * 100_000 + "@" + "b-" * 100_000
    start = time.perf_counter()

    assert find(text) == []
    assert time.perf_counter() - start < 10


def test_import_loads_no_network_module_and_starts_no_process() -> None:
    probe = (
        "import subprocess, sys\n"
        "def refuse(*a, **k):\n"
        "    raise AssertionError('process started')\n"
        "subprocess.Popen = refuse\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import capture_page\n"
        "bad = {'socket', 'ssl', 'http.client', 'urllib.request', 'playwright'}\n"
        "print(','.join(sorted(bad & set(sys.modules))))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(SCRIPTS)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout == "\n"


# the page reader


def test_the_page_reader_finds_fields_by_the_scripts_own_patterns() -> None:
    assert f"/{capture_page._SECRET_KIND.pattern}/i" in capture_page.READ
    assert f"/{capture_page._CARD_NAME.pattern}/i" in capture_page.READ


class _Read:
    """A page of one frame whose reader gives `blocks`."""

    def __init__(self, blocks: List[List[Any]]) -> None:
        self.frames = [self]
        self.blocks = blocks

    def evaluate(self, expression: str) -> Dict[str, Any]:
        return {"lang": "en", "blocks": self.blocks}


def test_the_pieces_of_a_block_are_items_only_when_the_block_is_one() -> None:
    page = _Read(
        [
            ["Home Help", "body > *:nth-child(1)", "shown", None, False],
            ["Help", "body > *:nth-child(1)", "part", None, False],
            [
                "Mail ana@example.com Help",
                "body > *:nth-child(2)",
                "shown",
                None,
                False,
            ],
            ["ana@example.com", "body > *:nth-child(2)", "part", None, False],
        ]
    )

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert look.items == ["Home Help", "Help"]


def test_a_label_next_to_an_email_in_one_block_is_an_item_and_only_the_email_masked() -> (
    None
):
    path = "body > *:nth-child(1)"
    page = _Read(
        [
            ["Email: ana@example.com", path, "shown", [0, 0, 300, 20], False],
            ["Email:", path, "piece", [0, 0, 60, 20], False, 0],
            [" ana@example.com", path, "piece", [60, 0, 240, 20], False, 6],
        ]
    )

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert look.items == ["Email:"]
    assert look.boxes == [[0, 0, 60, 20]]
    assert look.masks == {(page, path): "email"}
    assert look.rects == {(page, path): [[60, 0, 240, 20]]}


def test_each_string_of_a_block_with_no_link_or_control_is_an_item_with_its_box() -> (
    None
):
    # <p>{t('a')} <b>{t('b')}</b></p> holds two strings, each matched
    # on its own; the block stays an item for a string equal to all of it
    shown, hidden = "body > *:nth-child(1)", "body > *:nth-child(2)"
    page = _Read(
        [
            [
                "Your plan renews soon. Check your billing details.",
                shown,
                "shown",
                [0, 0, 384, 20],
                False,
            ],
            ["Your plan renews soon. ", shown, "piece", [0, 0, 180, 20], False, 0],
            [
                "Check your billing details.",
                shown,
                "piece",
                [184, 0, 200, 20],
                False,
                23,
            ],
            # the pieces of a block the image doesn't show stay out
            ["Hidden one. Hidden two.", hidden, "hidden", [0, 40, 180, 20], False],
            ["Hidden one. ", hidden, "piece", [0, 40, 90, 20], False, 0],
            ["Hidden two.", hidden, "piece", [94, 40, 86, 20], False, 12],
        ]
    )

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert look.items == [
        "Your plan renews soon. Check your billing details.",
        "Your plan renews soon.",
        "Check your billing details.",
    ]
    assert look.boxes == [[0, 0, 384, 20], [0, 0, 180, 20], [184, 0, 200, 20]]
    assert look.masks == {}


@pytest.mark.parametrize(
    "pieces",
    [
        # the email split over two pieces: both hold part of it
        [["Mail ana", 0], ["@example.com", 8]],
        # text no piece gives (unseen) holds the email
        [["Mail", 0]],
        # a start the text doesn't hold the piece at
        [["Mail", 3], [" ana@example.com", 4]],
    ],
)
def test_a_match_not_in_its_own_boxed_pieces_masks_the_block_whole(
    pieces: List[List[Any]],
) -> None:
    path = "body > *:nth-child(1)"
    rows = [[t, path, "piece", None, False, at] for t, at in pieces]
    page = _Read([["Mail ana@example.com", path, "shown", None, False], *rows])

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert look.items == []
    assert look.masks == {(page, path): "email"}
    assert look.rects == {}


def test_the_style_paints_each_box_grown_by_the_pad() -> None:
    style = capture_page._style([[10, 20, 30, 40]])

    assert "linear-gradient(#000000, #000000) 8px 18px / 34px 44px no-repeat" in style
    assert "position: fixed !important" in style


def test_an_email_split_over_adjacent_blocks_marks_both_of_them() -> None:
    texts = ["Contact", "ana@example.com", "cell.bo", "@example.com"]
    texts += ["2026-11-07", "2026-11-14", "2026-11-21", "+30 210 123 4567"]

    # a block holding its own match keeps its neighbour unmarked; the date just
    # after a split email's last part is masked with it (it could precede it on
    # screen); the other dates and the phone stay
    assert capture_page._hits(texts) == {1: "email", 2: "email", 3: "email", 4: "email"}


@pytest.mark.parametrize(
    "value",
    [[0.5, 0, 10, 10], [True, 0, 10, 10], [-1, 0, 10, 10], [0, 0, 0, 10], "box"],
)
def test_a_box_the_server_wouldnt_take_is_none(value: Any) -> None:
    assert capture_page._box(value) is None


def test_a_closed_shadow_root_in_a_child_frame_holding_an_email_is_found() -> None:
    def text(value: str) -> Dict[str, Any]:
        return {"nodeType": 3, "nodeValue": value}

    def root(kind: str) -> Dict[str, Any]:
        shadow = {"shadowRootType": kind, "children": [text("frame@example.com")]}
        page = {"children": [{"shadowRoots": [shadow]}]}
        return {"root": {"children": [{"contentDocument": page}]}}

    class Cdp:
        def __init__(self, kind: str) -> None:
            self.kind = kind

        def send(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
            return root(self.kind)

    # an open root is read by the page reader, which masks it
    assert capture_page._closed_hides(Cdp("closed")) is True
    assert capture_page._closed_hides(Cdp("open")) is False


@pytest.mark.parametrize(
    ("declared", "source", "mismatch"),
    [
        ("pt-BR", "pt", False),
        ("PT", "pt_BR", False),
        ("zh-Hant", "zh_Hans", False),
        ("fr", "en", True),
        (None, "en", False),
    ],
)
def test_the_primary_subtag_decides_a_language_mismatch(
    declared: Optional[str], source: str, mismatch: bool
) -> None:
    assert language_mismatch(declared, source) is mismatch


# capture


def _page(path: str, *items: Any, **extra: Any) -> Dict[str, Any]:
    return {
        "path": path,
        "status": 200,
        "title": "Shop",
        "lang": "en",
        "items": list(items),
        **extra,
    }


def _field(id: str, value: str, **extra: str) -> Dict[str, str]:
    return {"id": id, "kind": "field", "label": id, "value": value, **extra}


def _screen(name: str, url: str, login: bool = False) -> Dict[str, Any]:
    return {"name": name, "url": url, "login": login}


def _row(
    name: str,
    status: str = "ok",
    reason: Optional[str] = None,
    masks: int = 0,
    mismatch: bool = False,
    texts: int = 0,
    masked: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    """A summary row; `texts` is the number of the screen's texts file, as it is on disk."""
    data = Path(f"texts-{texts}.json").read_bytes() if texts else None
    return {
        "name": name,
        "status": status,
        "reason": reason,
        "masks": masks,
        "masked": masked or {},
        "language_mismatch": mismatch,
        "texts": data
        and {
            "name": f"texts-{texts}.json",
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        },
    }


def _records(tmp_path: Path) -> List[Dict[str, Any]]:
    lines = (
        (tmp_path / "records" / "cli.jsonl").read_text(encoding="utf-8").splitlines()
    )
    return [json.loads(line) for line in lines]


def _shots(tmp_path: Path) -> List[List[str]]:
    """The masked items of each screenshot taken."""
    rows = _records(tmp_path)
    return [row["masked"] for row in rows if row["call"] == "screenshot"]


def _spy(
    monkeypatch: pytest.MonkeyPatch, owner: type, name: str
) -> List[Dict[str, Any]]:
    """Keep the keyword arguments of each call to `owner.name`, then make the call."""
    calls: List[Dict[str, Any]] = []
    original = getattr(owner, name)

    def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(owner, name, spy)
    return calls


@pytest.fixture
def capture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Capture:
    """Run `capture` in this process on the fake Playwright, from `tmp_path/run`."""
    records = tmp_path / "records"
    records.mkdir()
    (tmp_path / "run").mkdir()
    monkeypatch.chdir(tmp_path / "run")
    monkeypatch.setenv("TXEVAL_RECORDS", str(records))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "")
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", sync_api)

    def go(
        pages: List[Dict[str, Any]],
        job: Any,
        *args: str,
        session: Optional[str] = None,
        reachable: bool = True,
    ) -> Tuple[object, Dict[str, Any]]:
        browser = {"base_url": BASE, "reachable": reachable, "pages": pages}
        state = json.dumps({"browser": browser})
        (records / "state.json").write_text(state, encoding="utf-8")
        if session is not None:
            seen = json.dumps({"session": session})
            (records / "fake-browser.json").write_text(seen, encoding="utf-8")
        if isinstance(job, list):
            job = {"base_url": BASE, "source_language": "en", "screens": job}
        Path(JOB).write_text(json.dumps(job), encoding="utf-8")
        monkeypatch.setattr(
            sys, "argv", ["capture_page.py", "capture", "--job", JOB, *args]
        )
        with pytest.raises(SystemExit) as done:
            script_result.run(capture_page.main)
        return done.value.code, json.loads(capsys.readouterr().out)

    return go


def test_capture_without_playwright_prints_one_error_and_exits_1(
    tmp_path: Path,
) -> None:
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(SCRIPTS / "capture_page.py"),
            "capture",
            "--job",
            JOB,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert (done.returncode, done.stdout) == (
        1,
        '{"error":"Playwright is not installed in this environment"}\n',
    )


@pytest.mark.parametrize(
    ("job", "args", "field"),
    [
        ("not a job", (), "--job"),
        (
            {"base_url": "ftp://localhost", "screens": [_screen("a", "/")]},
            (),
            "base_url",
        ),
        (
            {"base_url": BASE, "viewport": [1280], "screens": [_screen("a", "/")]},
            (),
            "viewport",
        ),
        (
            {
                "base_url": BASE,
                "viewport": [True, True],
                "screens": [_screen("a", "/")],
            },
            (),
            "viewport",
        ),
        (
            {"base_url": "http://localhost:99999", "screens": [_screen("a", "/")]},
            (),
            "base_url",
        ),
        ({"base_url": BASE, "screens": []}, (), "screens"),
        (
            {"base_url": BASE, "source_language": "", "screens": [_screen("a", "/")]},
            (),
            "source_language",
        ),
        (
            {"base_url": "http://a\\@localhost:5173", "screens": [_screen("a", "/")]},
            (),
            "base_url",
        ),
        (
            {"base_url": "http://me@localhost:5173", "screens": [_screen("a", "/")]},
            (),
            "base_url",
        ),
        ([{"name": "a", "url": "/"}], (), "screens[0].login"),
        ([{"name": 1, "url": "/", "login": False}], (), "screens[0].name"),
        ([_screen(f"s{n}", "/") for n in range(11)], (), "screens"),
        (
            {
                "base_url": "https://staging.example",
                "source_language": "en",
                "ignore_https_errors": True,
                "screens": [_screen("a", "/")],
            },
            (),
            "ignore_https_errors",
        ),
        (
            {
                "base_url": BASE,
                "source_language": "en",
                "viewPort": [1280, 800],
                "screens": [_screen("a", "/")],
            },
            (),
            "viewPort",
        ),
        ([{**_screen("a", "/"), "wait": 1}], (), "screens[0].wait"),
        ([_screen("a", "/")], ("--only", "b"), "--only"),
    ],
)
def test_a_bad_job_names_the_field(
    capture: Capture, job: Any, args: Tuple[str, ...], field: str
) -> None:
    code, result = capture([], job, *args)

    assert (code, result["field"]) == (1, field)


def test_an_unreachable_base_captures_nothing(capture: Capture, tmp_path: Path) -> None:
    result = capture(
        [_page("/", "ana@example.com")], [_screen("home", "/")], reachable=False
    )

    assert result == (0, {"base": "unreachable", "reason": "connection-refused"})
    assert "evaluate" not in [row["call"] for row in _records(tmp_path)]
    assert os.listdir(".") == [JOB]


def _refuse_unsafe_port(
    monkeypatch: pytest.MonkeyPatch, url_end: str, error: str = "ERR_UNSAFE_PORT"
) -> None:
    goto = sync_api._Page.goto

    def refuse(self: Any, url: str, **options: Any) -> Any:
        if url.endswith(url_end):
            raise sync_api.Error(f"Page.goto: net::{error} at {url}")
        return goto(self, url, **options)

    monkeypatch.setattr(sync_api._Page, "goto", refuse)


def test_an_unknown_navigation_error_leaves_that_screen_unreachable(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _refuse_unsafe_port(monkeypatch, "/unsafe")
    screens = [_screen("unsafe", "/unsafe"), _screen("home", "/")]

    _, result = capture([_page("/", "Hello")], screens)

    assert result["screens"] == [
        _row("unsafe", "unreachable", "navigation-error"),
        _row("home", texts=2),
    ]
    assert _shots(tmp_path) == [[]]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        ("ERR_UNSAFE_PORT", "navigation-error"),
        ("ERR_CERT_AUTHORITY_INVALID", "untrusted-certificate"),
        ("ERR_NAME_NOT_RESOLVED", "name-not-resolved"),
        ("ERR_INTERNET_DISCONNECTED", "no-network"),
    ],
)
def test_a_navigation_error_of_the_base_is_unreachable_by_its_category(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, error: str, reason: str
) -> None:
    _refuse_unsafe_port(monkeypatch, ":5173", error)

    result = capture([], [_screen("home", "/")])

    assert result == (0, {"base": "unreachable", "reason": reason})


def test_a_job_file_that_cannot_be_read_names_the_job(
    capture: Capture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # `capture` only sets up the run folder and the fake Playwright here
    monkeypatch.setattr(sys, "argv", ["capture_page.py", "capture", "--job", "gone"])

    with pytest.raises(SystemExit) as done:
        script_result.run(capture_page.main)

    assert (done.value.code, json.loads(capsys.readouterr().out)) == (
        1,
        {"error": "cannot read the job", "field": "--job"},
    )


@pytest.mark.parametrize(
    ("message", "error"),
    [
        ("Executable doesn't exist at /x/chrome", "browser-missing"),
        ("Target page, context or browser has been closed", "browser-launch"),
    ],
)
def test_a_browser_that_does_not_start_is_missing_or_a_launch_error(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, message: str, error: str
) -> None:
    def launch(self: Any, **options: Any) -> None:
        raise sync_api.Error(message)

    monkeypatch.setattr(sync_api._BrowserType, "launch", launch)

    assert capture([], [_screen("home", "/")]) == (1, {"error": error})


def test_each_screen_gets_its_image_with_every_match_masked(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shots = _spy(monkeypatch, sync_api._Page, "screenshot")
    goto = sync_api._Page.goto

    def slow(self: Any, url: str, **options: Any) -> Any:
        if url.endswith("/slow"):
            raise sync_api.Error("Page.goto: Timeout 30000ms exceeded.")
        return goto(self, url, **options)

    monkeypatch.setattr(sync_api._Page, "goto", slow)
    home = _page(
        "/",
        "Welcome",
        {"id": "who", "kind": "text", "text": "Signed in as ana@example.com"},
        {"id": "tel", "kind": "text", "text": "Call +30 210 123 4567"},
        _field("email", "ana@example.com"),
        _field("name", "Ana"),
    )
    screens = [
        _screen("home", "/?ref=mail-42"),
        _screen("plain", "/plain"),
        _screen("gone", "/gone"),
        _screen("slow", "/slow"),
    ]

    result = capture([home, _page("/plain", "Hello")], screens)

    assert result == (
        0,
        {
            "base": "ok",
            "signed_in": False,
            "screens": [
                _row("home", masks=2, texts=1, masked={"email": 2}),
                _row("plain", texts=2),
                _row("gone", "error-page", "http-404"),
                _row("slow", "unreachable", "timeout"),
            ],
        },
    )
    # a phone number is not masked
    assert _shots(tmp_path) == [
        ["who", "email"],
        [],
    ]
    assert {shot["mask_color"] for shot in shots} == {"#000000"}
    assert sorted(os.listdir(".")) == [
        "boxes-1.json",
        "boxes-2.json",
        JOB,
        RESULT,
        "screen-1.png",
        "screen-2.png",
        "texts-1.json",
        "texts-2.json",
    ]


def test_a_closed_shadow_root_holding_an_email_discards_the_screen(
    capture: Capture, tmp_path: Path
) -> None:
    closed = {"id": "card", "kind": "closed", "text": "Mail ana@example.com"}
    pages = [
        _page("/", "Hi", closed),
        _page("/plain", "Hi", {**closed, "text": "Hello"}),
    ]

    _, result = capture(pages, [_screen("home", "/"), _screen("plain", "/plain")])

    assert result["screens"] == [
        _row("home", "mask-not-kept", "unmaskable"),
        _row("plain", texts=2),
    ]
    assert len(_shots(tmp_path)) == 1


def test_the_page_is_frozen_before_it_is_read_and_shot(
    capture: Capture, tmp_path: Path
) -> None:
    capture([_page("/", "Hi")], [_screen("home", "/")])

    records = [json.loads(line) for line in (tmp_path / "records" / "cli.jsonl").open()]
    calls = [r.get("method") or r["call"] for r in records]
    frozen = calls.index("Emulation.setScriptExecutionDisabled")
    assert "Animation.setPlaybackRate" in calls[frozen:]
    assert frozen < calls.index("evaluate") < calls.index("screenshot")


@pytest.mark.skipif(sys.platform == "win32", reason="no interval timers: no time limit")
def test_a_screen_over_the_time_limit_ends_the_run_keeping_the_screens_done(
    capture: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    timers: List[Any] = []

    def timer(*args: Any, **kwargs: Any) -> Mock:
        # the real one would end this test process after STOP_S
        timers.append(args)
        return Mock()

    monkeypatch.setattr(capture_page, "SCREEN_LIMIT_S", 0.2)
    monkeypatch.setattr("threading.Timer", timer)
    wait = sync_api._Page.wait_for_timeout

    def stuck(self: Any, timeout: float) -> None:
        if self._page["path"] == "/busy":
            time.sleep(2)
        wait(self, timeout)

    monkeypatch.setattr(sync_api._Page, "wait_for_timeout", stuck)
    pages = [_page("/", "Home"), _page("/busy", "Busy"), _page("/after", "After")]
    screens = [
        _screen("home", "/"),
        _screen("busy", "/busy"),
        _screen("after", "/after"),
    ]

    code, result = capture(pages, screens)

    assert (
        code,
        [(s["name"], s["status"], s["reason"]) for s in result["screens"]],
    ) == (
        0,
        [
            ("home", "ok", None),
            ("busy", "unreachable", "too-slow"),
            ("after", "unreachable", "not-captured"),
        ],
    )
    assert [s["image"] for s in _saved()["screens"]] == ["screen-1.png", None, None]
    assert [t[0] for t in timers] == [capture_page.STOP_S]


def test_email_and_password_fields_are_masked_whole_even_when_empty(
    capture: Capture, tmp_path: Path
) -> None:
    page = _page(
        "/",
        "Sign in",
        _field("mail", "", type="email"),
        _field("pass", "", type="password"),
        _field("name", "Ana"),
    )

    _, result = capture([page], [_screen("home", "/")])

    assert result["screens"] == [_row("home", masks=2, texts=1, masked={"field": 2})]
    assert _shots(tmp_path) == [["mail", "pass"]]


def test_card_fields_are_masked_whole_even_when_empty(
    capture: Capture, tmp_path: Path
) -> None:
    page = _page(
        "/",
        "Pay",
        _field("number", "4111 1111 1111 1111", autocomplete="cc-number"),
        _field("expiry", "", autocomplete="billing cc-exp"),
        _field("stripe", "", name="cardnumber"),
        _field("cvv", "123"),
        _field("card", "4111 1111 1111 1111", name="card_no"),
        _field("code", "", name="securityCode", placeholder="CVC"),
        _field("plain", "", name="card"),
        _field("city", "Athens", name="city"),
    )

    _, result = capture([page], [_screen("pay", "/")])

    # a card number in a field's value reads as a card, its field masked whole
    masked = {"card": 2, "field": 5}
    assert result["screens"] == [_row("pay", masks=7, texts=1, masked=masked)]
    shots = ["number", "expiry", "stripe", "cvv", "card", "code", "plain"]
    assert _shots(tmp_path) == [shots]
    assert "CVC" not in (_texts(1) or [])


def test_a_closed_shadow_root_holding_a_card_field_is_found() -> None:
    def document(attributes: List[str]) -> Mock:
        field = {"nodeName": "INPUT", "attributes": attributes}
        host = {"shadowRoots": [{"shadowRootType": "closed", "children": [field]}]}
        cdp = Mock()
        cdp.send.return_value = {"root": {"children": [host]}}
        return cdp

    assert capture_page._closed_hides(document(["autocomplete", "cc-number"]))
    assert capture_page._closed_hides(document(["name", "cvc"]))
    assert not capture_page._closed_hides(document(["name", "city", "value", "Athens"]))


def test_a_placeholder_is_masked(capture: Capture, tmp_path: Path) -> None:
    page = _page("/", "Hi", _field("email", "", placeholder="you@example.com"))

    _, result = capture([page], [_screen("home", "/")])

    assert result["screens"] == [_row("home", masks=1, texts=1, masked={"email": 1})]
    assert _shots(tmp_path) == [["email"]]


@pytest.mark.parametrize(
    "extra",
    [{}, {"text": "To bo@x.io", "split": ["To bo", "@x.io"]}, {"frame": 1}],
    ids=["text-node", "split", "child-frame"],
)
def test_an_unlocatable_match_takes_no_screenshot(
    capture: Capture, tmp_path: Path, extra: Dict[str, Any]
) -> None:
    mail = {"id": "mail", "kind": "text", "text": "Mail ana@example.com", **extra}

    _, result = capture(
        [_page("/", mail, unlocatable=["mail"])], [_screen("home", "/")]
    )

    assert result["screens"] == [_row("home", "mask-not-kept", "unlocatable")]
    assert _shots(tmp_path) == []


@pytest.mark.parametrize(
    "late",
    [
        "Saved for bo@example.com",
        "Saved for ana@example.com",
        _field("mail", "bo@example.com"),
        {"id": "split", "kind": "text", "text": "bo@x.io", "split": ["bo", "@x.io"]},
        {"id": "framed", "kind": "text", "text": "Saved for bo@x.io", "frame": 1},
    ],
    ids=["new-match", "more-elements", "field", "split", "child-frame"],
)
def test_a_match_after_the_screenshot_discards_the_image(
    capture: Capture, tmp_path: Path, late: Any
) -> None:
    page = _page("/", "Signed in as ana@example.com", late_items=[late])

    _, result = capture([page], [_screen("home", "/")])

    assert result["screens"] == [_row("home", "mask-not-kept", "unmasked-after")]
    assert len(_shots(tmp_path)) == 1
    assert sorted(os.listdir(".")) == [JOB, RESULT]


def test_a_match_split_over_child_elements_is_masked_and_left_out_of_the_texts(
    capture: Capture, tmp_path: Path
) -> None:
    mail = {"id": "mail", "kind": "text", "text": "john.doe@example.com"}
    split = {"split": ["john.doe", "@example.com"]}
    # a label whose neighbour holds an email itself stays a text
    contact = {"id": "c", "kind": "text", "text": "Contact", "split": ["Contact"]}
    known = {"id": "known", "kind": "text", "text": "ana@example.com"}
    page = _page("/", "Welcome", {**mail, **split}, contact, known)

    _, result = capture([page], [_screen("home", "/")])

    # the blocks next to a split email are masked with it: they may be part of it
    assert result["screens"] == [_row("home", masks=4, masked={"email": 4})]
    assert _shots(tmp_path) == [["i1", "mail", "c", "known"]]
    assert _texts(1) is None


def test_a_label_beside_an_email_is_a_text_and_only_the_email_is_painted_over(
    capture: Capture, tmp_path: Path
) -> None:
    pieces = [
        {"text": "Email:", "start": 0, "box": [10, 10, 50, 20]},
        {"text": " ana@example.com", "start": 6, "box": [60, 10, 150, 20]},
    ]
    who = {"id": "who", "kind": "text", "text": "Email: ana@example.com"}
    page = _page("/", "Welcome", {**who, "box": [10, 10, 200, 20], "pieces": pieces})

    _, result = capture([page], [_screen("home", "/")])

    assert result["screens"] == [_row("home", masks=1, texts=1, masked={"email": 1})]
    # no locator masks the block whole: the style paints the email's box only
    assert _shots(tmp_path) == [[]]
    shot = [r for r in _records(tmp_path) if r["call"] == "screenshot"][0]
    assert "58px 8px / 154px 24px" in shot["style"]
    assert _texts(1) == ["Welcome", "Email:"]


def test_each_string_of_a_block_with_no_match_is_a_text_beside_the_block(
    capture: Capture, tmp_path: Path
) -> None:
    # a block of two strings and no link or control sends each string
    pieces = [
        {"text": "Your plan renews soon. ", "start": 0, "box": [10, 40, 180, 20]},
        {"text": "Check your billing details.", "start": 23, "box": [194, 40, 200, 20]},
    ]
    plan = {
        "id": "plan",
        "kind": "text",
        "text": "Your plan renews soon. Check your billing details.",
    }
    page = _page("/", "Welcome", {**plan, "box": [10, 40, 384, 20], "pieces": pieces})

    _, result = capture([page], [_screen("home", "/")])

    assert result["screens"] == [_row("home", texts=1)]
    assert _shots(tmp_path) == [[]]
    assert _texts(1) == [
        "Welcome",
        "Your plan renews soon. Check your billing details.",
        "Your plan renews soon.",
        "Check your billing details.",
    ]
    assert json.loads(Path("boxes-1.json").read_text(encoding="utf-8")) == [
        None,
        [10, 40, 384, 20],
        [10, 40, 180, 20],
        [194, 40, 200, 20],
    ]


def test_a_match_drawn_outside_its_box_takes_no_screenshot(
    capture: Capture, tmp_path: Path
) -> None:
    glow = {"id": "glow", "kind": "text", "text": "ana@example.com", "loose": True}

    _, result = capture([_page("/", "Welcome", glow)], [_screen("home", "/")])

    assert result["screens"] == [_row("home", "mask-not-kept", "unmaskable")]
    assert _shots(tmp_path) == []
    assert not Path("screen-1.png").exists()


def test_a_match_in_a_child_frame_is_masked_by_that_frames_locators(
    capture: Capture, tmp_path: Path
) -> None:
    receipt = {"id": "receipt", "kind": "text", "text": "To bo@x.io", "frame": 1}
    secret = {**_field("pass", "", type="password"), "frame": 1}

    _, result = capture(
        [_page("/", "Welcome", receipt, secret)], [_screen("home", "/")]
    )

    masked = {"email": 1, "field": 1}
    assert result["screens"] == [_row("home", masks=2, texts=1, masked=masked)]
    assert _shots(tmp_path) == [["receipt", "pass"]]
    assert _texts(1) == ["Welcome", "pass"]


def test_only_captures_the_named_screen(capture: Capture, tmp_path: Path) -> None:
    pages = [_page("/", "Home"), _page("/cart", "Cart")]

    _, result = capture(
        pages, [_screen("home", "/"), _screen("cart", "/cart")], "--only", "cart"
    )

    assert result["screens"] == [_row("cart", texts=2)]
    assert _shots(tmp_path) == [[]]


def test_login_screens_get_the_session_of_a_visible_sign_in_first(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    contexts = _spy(monkeypatch, sync_api._Browser, "new_context")
    pages = [_page("/", "Home"), _page("/account", "Account")]
    screens = [_screen("home", "/"), _screen("account", "/account", login=True)]

    result = capture(pages, screens, session="txfake_session")

    assert result == (
        0,
        {
            "base": "ok",
            "signed_in": True,
            "screens": [_row("home", texts=1), _row("account", texts=2)],
        },
    )
    # the base check, the visible window, then one context per screen
    assert [c.get("storage_state") for c in contexts] == [None, None, None, SESSION]
    rows = _records(tmp_path)
    calls = [row["call"] for row in rows]
    assert [row["headless"] for row in rows if row["call"] == "launch"] == [True, False]
    assert calls.index("wait_for_event") < calls.index("screenshot")
    assert not any(row["unsupported"] for row in rows)


@pytest.mark.parametrize("failure", ["timeout", "no-cookie", "navigation"])
def test_no_session_gives_needs_login(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    if failure == "timeout":

        def wait(self: Any, event: str, **options: Any) -> None:
            raise sync_api.Error("Timeout 300000ms exceeded.")

        monkeypatch.setattr(sync_api._Page, "wait_for_event", wait)
    if failure == "navigation":
        _refuse_unsafe_port(monkeypatch, "/account")
    pages = [_page("/", "Home"), _page("/account", "Account")]
    screens = [_screen("home", "/"), _screen("account", "/account", login=True)]
    session = None if failure == "no-cookie" else "txfake_session"

    result = capture(pages, screens, session=session)

    needs_login = _row("account", "needs-login")
    assert result == (
        0,
        {
            "base": "ok",
            "signed_in": False,
            "screens": [_row("home", texts=1), needs_login],
        },
    )


def test_a_sign_in_window_that_cannot_open_gives_needs_login_only(
    capture: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    launch = sync_api._BrowserType.launch

    def headless_only(self: Any, *, headless: bool = True, **options: Any) -> Any:
        if not headless:
            raise sync_api.Error("Missing X server or $DISPLAY")
        return launch(self, headless=headless, **options)

    monkeypatch.setattr(sync_api._BrowserType, "launch", headless_only)
    pages = [_page("/", "Home"), _page("/account", "Account")]
    screens = [_screen("home", "/"), _screen("account", "/account", login=True)]

    _, result = capture(pages, screens, session="txfake_session")

    assert result["signed_in"] is False
    assert result["screens"] == [_row("home", texts=1), _row("account", "needs-login")]


@pytest.mark.parametrize(
    ("origin", "signed_in"), [(BASE, True), ("http://ads.example", False)]
)
def test_local_storage_of_the_base_origin_is_a_sign_in(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, origin: str, signed_in: bool
) -> None:
    stored = [{"origin": origin, "localStorage": [{"name": "token", "value": "x"}]}]
    monkeypatch.setattr(
        sync_api._Context,
        "storage_state",
        lambda self: {"cookies": [], "origins": stored},
    )
    pages = [_page("/account", "Account")]

    _, result = capture(pages, [_screen("account", "/account", login=True)])

    assert result["signed_in"] is signed_in


def test_a_cookie_for_another_host_is_no_sign_in(
    capture: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        sync_api._Context,
        "_cookies",
        lambda self: [{"name": "ads", "value": "x", "domain": "ads.example"}],
    )
    pages = [_page("/account", "Account")]

    _, result = capture(pages, [_screen("account", "/account", login=True)])

    assert result["signed_in"] is False


def test_a_redirect_to_another_origin_is_skipped_unshot(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def url(self: Any) -> str:
        here: str = self._url
        return "https://sso.example/login" if here.endswith("/account") else here

    monkeypatch.setattr(sync_api._Page, "url", property(url))
    pages = [_page("/", "Home"), _page("/account", "Account")]

    _, result = capture(pages, [_screen("home", "/"), _screen("account", "/account")])

    assert result["screens"] == [
        _row("home", texts=1),
        _row("account", "error-page", "off-origin"),
    ]
    assert _shots(tmp_path) == [[]]
    assert not Path("screen-2.png").exists()


def test_a_late_navigation_to_another_origin_is_blocked_and_skipped(
    capture: Capture, tmp_path: Path
) -> None:
    pages = [
        _page("/", "Home", moves_to="http://127.0.0.1:18506/landing"),
        _page("/stay", "Stay", moves_to=BASE + "/stay#top"),
    ]

    _, result = capture(pages, [_screen("home", "/"), _screen("stay", "/stay")])

    assert result["screens"] == [
        _row("home", "error-page", "off-origin"),
        _row("stay", texts=2),
    ]
    calls = [row["call"] for row in _records(tmp_path)]
    assert (calls.count("abort"), calls.count("continue")) == (1, 1)
    assert _shots(tmp_path) == [[]]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:18506\\@localhost:5173/x",
        "http://me@localhost:5173/x",
        "/x\ty",
        "file:///etc/hosts",
        "javascript:alert(1)",
        "http://other.example:5173/",
        "//other.example/login",
        "http://localhost:8080/",
        "https://localhost:5173/",
        "http://localhost:99999/",
    ],
)
def test_a_screen_url_not_plainly_on_the_base_is_refused_and_the_others_captured(
    capture: Capture, tmp_path: Path, url: str
) -> None:
    _, result = capture(
        [_page("/", "Home")], [_screen("bad", url), _screen("home", "/")]
    )

    assert result["screens"] == [
        _row("bad", "refused", "not-on-base-url"),
        _row("home", texts=2),
    ]
    assert [row["call"] for row in _records(tmp_path)].count("goto") == 2


def test_screen_names_are_made_safe_and_unique(capture: Capture) -> None:
    raw = ["my page", "my-page", "My-Page", "~root", "$HOME", "\u00fcn\u00ef"]
    raw += ["\u30db\u30fc\u30e0", "\U0001f389", "a" * 300, "a" * 300]

    _, result = capture([_page("/", "Home")], [_screen(n, "/") for n in raw])

    assert [s["name"] for s in result["screens"]] == [
        "my-page",
        "my-page-2",
        "My-Page-3",
        "root",
        "HOME",
        "\u00fcn\u00ef",
        "\u30db\u30fc\u30e0",
        "screen",
        "a" * 251,
        "a" * 249 + "-2",
    ]


def test_a_default_port_is_the_origin_a_browser_requests() -> None:
    # Chromium drops it from the URLs it requests
    assert capture_page._same(
        "https://localhost/", capture_page._origin("https://localhost:443")
    )
    assert capture_page._same(
        "http://localhost/", capture_page._origin("http://localhost:80")
    )


def test_text_that_is_not_seen_is_masked_but_sent_nowhere(capture: Capture) -> None:
    items = [
        "Welcome",
        {"id": "aside", "kind": "text", "text": "Below the fold", "shown": False},
        {"id": "tip", "kind": "text", "text": "Mail ana@example.com", "shown": False},
        {"id": "chart", "kind": "media"},
        {"id": "logo", "kind": "image"},
    ]

    _, result = capture([_page("/", *items)], [_screen("home", "/")])

    # canvas and images are neither masked nor read
    assert result["screens"] == [_row("home", masks=1, texts=1, masked={"email": 1})]
    assert _texts(1) == ["Welcome"]


@pytest.mark.parametrize("base", ["https://localhost:8443", "https://127.0.0.1:8443"])
def test_certificate_errors_are_ignored_only_when_the_job_says_so_for_localhost(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, base: str
) -> None:
    contexts = _spy(monkeypatch, sync_api._Browser, "new_context")
    job = {
        "base_url": base,
        "source_language": "en",
        "ignore_https_errors": True,
        "screens": [_screen("home", "/")],
    }

    capture([_page("/", "Home")], job)
    capture([_page("/", "Home")], {**job, "ignore_https_errors": False})

    assert [c.get("ignore_https_errors") for c in contexts] == [True, True, None, None]


def test_a_page_item_with_a_lone_surrogate_still_gets_a_texts_file(
    capture: Capture,
) -> None:
    _, result = capture([_page("/", "Hi \ud83d")], [_screen("home", "/")])

    assert result["screens"] == [_row("home", texts=1)]
    assert json.loads(Path("texts-1.json").read_text(encoding="utf-8")) == ["Hi ?"]


def test_an_email_hidden_by_a_soft_hyphen_is_masked(
    capture: Capture, tmp_path: Path
) -> None:
    who = {"id": "who", "kind": "text", "text": "Signed in as ana\u00ad@example.com"}

    capture([_page("/", "Hi", who)], [_screen("home", "/")])

    assert _shots(tmp_path) == [["who"]]
    assert _texts(1) == ["Hi"]


@pytest.mark.parametrize(
    ("call", "message", "reason"),
    [
        ("screenshot", "Timeout 30000ms exceeded.", "timeout"),
        (
            "evaluate",
            "Execution context was destroyed by a navigation",
            "navigation-error",
        ),
    ],
)
def test_a_browser_error_on_a_screen_skips_only_that_screen(
    capture: Capture,
    monkeypatch: pytest.MonkeyPatch,
    call: str,
    message: str,
    reason: str,
) -> None:
    original = getattr(sync_api._Page, call)

    def broken(self: Any, *args: Any, **options: Any) -> Any:
        # `evaluate` breaks only when read again after the screenshot
        if self._page["path"] == "/" and (call == "screenshot" or self._shot):
            raise sync_api.Error(message)
        return original(self, *args, **options)

    monkeypatch.setattr(sync_api._Page, call, broken)
    pages = [_page("/", "Home"), _page("/cart", "Cart")]

    _, result = capture(pages, [_screen("home", "/"), _screen("cart", "/cart")])

    assert result["screens"] == [
        _row("home", "unreachable", reason),
        _row("cart", texts=2),
    ]
    assert sorted(os.listdir(".")) == [
        "boxes-2.json",
        JOB,
        RESULT,
        "screen-2.png",
        "texts-2.json",
    ]


def _holding(root: Path, text: bytes) -> List[Path]:
    """The files under `root` that hold `text`, the fake's records aside."""
    files = [p for p in root.rglob("*") if p.is_file() and "records" not in p.parts]
    return [p for p in files if text in p.read_bytes()]


def test_the_session_is_in_no_output_or_file_also_after_an_exception(
    capture: Capture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    closed = _spy(monkeypatch, sync_api._Browser, "close")
    shoot = sync_api._Page.screenshot
    found: List[Path] = []

    def shoot_then_fail(self: Any, **options: Any) -> None:
        shoot(self, **options)
        found.extend(_holding(tmp_path, b"txfake_"))
        raise RuntimeError("txfake_s3cret")

    monkeypatch.setattr(sync_api._Page, "screenshot", shoot_then_fail)
    page = _page("/account", "Account of ana@example.com")

    code, result = capture(
        [page], [_screen("account", "/account", login=True)], session="txfake_s3cret"
    )

    assert (code, result["error"]) == (1, "RuntimeError")
    assert "txfake_" not in json.dumps(result)
    assert found == [] and _holding(tmp_path, b"txfake_") == []
    assert len(closed) == 2  # the visible window's browser and the headless one


def test_a_page_with_no_text_is_empty_unless_a_mask_is_not_kept(
    capture: Capture,
) -> None:
    mail = {"id": "mail", "kind": "text", "text": "ana@example.com"}
    number = {"id": "num", "kind": "text", "text": "5551234567"}
    pages = [
        _page("/", title=""),
        _page("/mail", mail, unlocatable=["mail"], title=""),
        _page("/digits", number, title=""),
    ]
    screens = [
        _screen("home", "/"),
        _screen("mail", "/mail"),
        _screen("digits", "/digits"),
    ]

    _, result = capture(pages, screens)

    assert [(s["name"], s["status"]) for s in result["screens"]] == [
        ("home", "empty"),
        ("mail", "mask-not-kept"),
        ("digits", "empty"),
    ]
    assert sorted(os.listdir(".")) == [JOB, RESULT]


def test_a_page_in_another_language_than_the_source_is_flagged(
    capture: Capture,
) -> None:
    pages = [_page("/", "Accueil", lang="fr"), _page("/pt", "Inicio", lang="pt-BR")]
    job = {
        "base_url": BASE,
        "source_language": "pt",
        "screens": [_screen("home", "/"), _screen("pt", "/pt")],
    }

    _, result = capture(pages, job)

    assert [s["language_mismatch"] for s in result["screens"]] == [True, False]


def _saved() -> Dict[str, Any]:
    saved: Dict[str, Any] = json.loads(Path(RESULT).read_text(encoding="utf-8"))
    return saved


def _texts(number: int) -> Optional[List[str]]:
    path = Path(f"texts-{number}.json")
    if not path.exists():
        return None
    items: List[str] = json.loads(path.read_text(encoding="utf-8"))
    return items


def test_an_ok_screen_gets_a_texts_file_of_its_items_without_a_match_or_a_url(
    capture: Capture,
) -> None:
    page = _page(
        "/",
        "Welcome",
        "\u039a\u03b1\u03bb\u03ce\u03c2",
        {"id": "who", "kind": "text", "text": "Signed in as ana@example.com"},
        {"id": "tel", "kind": "text", "text": "Call +30 210 123 4567"},
        _field("email", "Ana", placeholder="you@example.com"),
        _field("mail", "ana@example.com"),
    )

    _, result = capture([page], [_screen("home", "/?ref=mail-42")])

    # the text blocks and the fields' labels in page order; no field value; a
    # phone number is no match
    greek = "\u039a\u03b1\u03bb\u03ce\u03c2"
    assert _texts(1) == ["Welcome", greek, "Call +30 210 123 4567", "email", "mail"]
    assert greek in Path("texts-1.json").read_text(encoding="utf-8")
    assert result["screens"][0]["texts"] == _row("home", texts=1)["texts"]
    assert _saved()["screens"][0]["texts"] == _row("home", texts=1)["texts"]


def test_an_item_is_cut_after_the_mask_patterns_are_checked(capture: Capture) -> None:
    # an email at character 495 would be cut to a fragment of itself
    straddling = "word " * 99 + "ana@example.com " + "tail " * 17 + "tail"
    clean = "word " * 120

    capture([_page("/", straddling, clean)], [_screen("home", "/")])

    assert _texts(1) == [clean.strip()[: capture_page.ITEM_CUT]]
    assert "ana@" not in Path("texts-1.json").read_text(encoding="utf-8")


def test_a_texts_file_of_the_most_items_stays_under_the_size_limit(
    capture: Capture,
) -> None:
    # the widest characters, 4 bytes each in UTF-8
    wide = "\U00020000" * capture_page.ITEM_CUT
    items = [wide + str(i) for i in range(capture_page.MAX_PAGE_ITEMS + 50)]

    capture([_page("/", *items)], [_screen("home", "/")])

    assert len(_texts(1) or []) == capture_page.MAX_PAGE_ITEMS
    assert Path("texts-1.json").stat().st_size <= 4 * 1024 * 1024


def test_a_screen_that_is_not_ok_or_has_no_item_left_gets_no_texts_file(
    capture: Capture,
) -> None:
    mail = {"id": "who", "kind": "text", "text": "ana@example.com"}
    lost = {"id": "lost", "kind": "text", "text": "Mail bo@example.com"}
    pages = [
        _page("/gone", "Gone", status=404),
        _page("/lost", lost, unlocatable=["lost"]),
        _page("/blank", title=""),
        _page("/fr", "Accueil", lang="fr"),
        _page("/mail", mail, title=""),
    ]
    screens = [_screen(p["path"][1:], p["path"]) for p in pages]

    _, result = capture(pages, screens)

    assert [s["status"] for s in result["screens"]] == [
        "error-page",
        "mask-not-kept",
        "empty",
        "ok",
        "ok",
    ]
    assert [_texts(n) for n in range(1, 6)] == [None] * 5
    assert [s["texts"] for s in _saved()["screens"]] == [None] * 5


def test_an_only_run_replaces_or_removes_its_files_and_keeps_the_others(
    capture: Capture,
) -> None:
    pages = [_page("/", "Home"), _page("/cart", "Cart")]
    screens = [_screen("home", "/"), _screen("cart", "/cart")]
    capture(pages, screens)

    capture([_page("/", "Other"), _page("/cart", "Basket")], screens, "--only", "cart")

    assert (_texts(1), _texts(2)) == (["Home"], ["Basket"])
    # an earlier match answer is never read for the new capture
    Path("match-2.json").write_text("{}", encoding="utf-8")

    capture(
        [_page("/", "Other"), _page("/cart", status=500)], screens, "--only", "cart"
    )

    assert (_texts(1), _texts(2)) == (["Home"], None)
    assert sorted(os.listdir(".")) == [
        "boxes-1.json",
        JOB,
        RESULT,
        "screen-1.png",
        "texts-1.json",
    ]
    assert [s["texts"] and s["texts"]["name"] for s in _saved()["screens"]] == [
        "texts-1.json",
        None,
    ]


def _hash(number: int) -> Dict[str, Any]:
    """The size and SHA-256 of `screen-<number>.png` as on disk."""
    data = Path(f"screen-{number}.png").read_bytes()
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _kept(number: int) -> Dict[str, Any]:
    """The image fields of a result row."""
    return {"image": f"screen-{number}.png", **_hash(number)}


def test_capture_result_keeps_the_other_screens_of_an_only_run(
    capture: Capture,
) -> None:
    pages = [_page("/", "Home"), _page("/cart", "Cart", "ana@example.com")]
    screens = [_screen("home", "/"), _screen("cart", "/cart")]
    capture(pages, screens)
    first = _saved()
    home = {**_row("home", texts=1), **_kept(1)}
    cart = {**_row("cart", masks=1, texts=2, masked={"email": 1}), **_kept(2)}

    capture([_page("/", "Home"), _page("/cart", title="")], screens, "--only", "cart")
    second = _saved()

    assert first["screens"] == [home, cart]
    assert second["screens"][0] == home
    assert second["screens"][1] == {
        **_row("cart", "empty"),
        "image": None,
        "bytes": None,
        "sha256": None,
    }


def test_an_only_run_keeps_the_supplied_images(capture: Capture) -> None:
    screens = [_screen("home", "/")]
    capture([_page("/", "Home")], screens)
    (Path.cwd() / "given.png").write_bytes(b"png-given")
    _images(Path.cwd(), "given.png", {"given.png": []})

    capture([_page("/", "Home")], screens, "--only", "home")

    assert [s["name"] for s in _saved()["screens"]] == ["home", "given.png"]


def test_an_only_run_without_a_result_file_writes_that_screen_alone(
    capture: Capture,
) -> None:
    pages = [_page("/", "Home"), _page("/cart", "Cart")]

    capture(pages, [_screen("home", "/"), _screen("cart", "/cart")], "--only", "cart")

    assert [s["name"] for s in _saved()["screens"]] == ["cart"]


@pytest.mark.parametrize("content", ["{", '{"screens": [1]}', "[]"])
def test_an_only_run_names_a_result_file_it_cannot_read(
    capture: Capture, content: str
) -> None:
    Path(RESULT).write_text(content, encoding="utf-8")

    code, result = capture(
        [_page("/", "Home")], [_screen("home", "/")], "--only", "home"
    )

    assert (code, result["field"]) == (1, RESULT)


# interrupts

# Runs the capture on the fake, waiting on the `/slow` page until a signal.
DRIVER = """
import runpy, sys, time
sys.path.insert(0, sys.argv[1])
from playwright import sync_api
wait = sync_api._Page.wait_for_timeout
def slow(self, timeout):
    if self._page.get("path") == "/slow":
        open("waiting", "w").close()
        time.sleep(60)
    wait(self, timeout)
sync_api._Page.wait_for_timeout = slow
sys.argv = [sys.argv[2], "capture", "--job", "capture-job.json"]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@POSIX
@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM], ids=["int", "term"])
def test_an_interrupt_prints_the_screens_done_and_removes_the_one_in_progress(
    tmp_path: Path, sig: int
) -> None:
    site, records, run = tmp_path / "site", tmp_path / "records", tmp_path / "run"
    place_playwright.place(site)
    records.mkdir()
    run.mkdir()
    pages = [_page("/", "Home"), _page("/slow", "Slow")]
    browser = {"base_url": BASE, "reachable": True, "pages": pages}
    (records / "state.json").write_text(json.dumps({"browser": browser}), "utf-8")
    screens = [_screen("home", "/"), _screen("slow", "/slow")]
    job = {"base_url": BASE, "source_language": "en", "screens": screens}
    (run / JOB).write_text(json.dumps(job), encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "TXEVAL_RECORDS": str(records),
    }
    script = str(SCRIPTS / "capture_page.py")
    child = subprocess.Popen(
        [sys.executable, "-B", "-c", DRIVER, str(site), script],
        cwd=run,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 30
    while not (run / "waiting").exists():
        assert child.poll() is None and time.monotonic() < deadline
        time.sleep(0.05)

    child.send_signal(sig)
    out, _ = child.communicate(timeout=30)

    assert (child.returncode, json.loads(out)) == (
        1,
        {"error": "interrupted", "done": ["home"]},
    )
    assert sorted(os.listdir(run)) == [
        "boxes-1.json",
        JOB,
        RESULT,
        "screen-1.png",
        "texts-1.json",
        "waiting",
    ]
    # the screen done is kept for `outputs`
    kept = json.loads((run / RESULT).read_text(encoding="utf-8"))["screens"]
    assert [(s["name"], s["image"]) for s in kept] == [("home", "screen-1.png")]
    calls = [json.loads(line)["call"] for line in (records / "cli.jsonl").open()]
    assert calls[-1] == "close"  # the browser


# Runs the capture on the fake as on Windows, where the `/slow` page blocks.
WINDOWS_DRIVER = """
import sys, time
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from playwright import sync_api
import capture_page, script_result
wait = sync_api._Page.wait_for_timeout
def slow(self, timeout):
    if self._page.get("path") == "/slow":
        time.sleep(60)
    wait(self, timeout)
sync_api._Page.wait_for_timeout = slow
capture_page.SCREEN_LIMIT_S = 1
sys.platform = "win32"
sys.argv = ["capture_page.py", "capture", "--job", "capture-job.json"]
script_result.run(capture_page.main)
"""


def test_on_windows_a_screen_over_the_time_limit_ends_the_run_from_a_timer(
    tmp_path: Path,
) -> None:
    site, records, run = tmp_path / "site", tmp_path / "records", tmp_path / "run"
    place_playwright.place(site)
    records.mkdir()
    run.mkdir()
    pages = [_page("/", "Home"), _page("/slow", "Slow"), _page("/after", "After")]
    browser = {"base_url": BASE, "reachable": True, "pages": pages}
    (records / "state.json").write_text(json.dumps({"browser": browser}), "utf-8")
    screens = [
        _screen("home", "/"),
        _screen("slow", "/slow"),
        _screen("after", "/after"),
    ]
    job = {"base_url": BASE, "source_language": "en", "screens": screens}
    (run / JOB).write_text(json.dumps(job), encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "TXEVAL_RECORDS": str(records),
        # the cache folder on Windows, and what Python itself needs there
        "LOCALAPPDATA": str(tmp_path / "cache"),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
    }

    done = subprocess.run(
        [sys.executable, "-B", "-c", WINDOWS_DRIVER, str(site), str(SCRIPTS)],
        cwd=run,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert done.returncode == 0, done.stderr
    assert [
        (s["name"], s["status"], s["reason"])
        for s in json.loads(done.stdout)["screens"]
    ] == [
        ("home", "ok", None),
        ("slow", "unreachable", "too-slow"),
        ("after", "unreachable", "not-captured"),
    ]
    kept = json.loads((run / RESULT).read_text(encoding="utf-8"))["screens"]
    assert [s["image"] for s in kept] == ["screen-1.png", None, None]
    assert not (run / "screen-2.png").exists()


# the local browser


def _main(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str
) -> Tuple[object, Dict[str, Any]]:
    monkeypatch.setattr(sys, "argv", ["capture_page.py", *args])
    with pytest.raises(SystemExit) as done:
        script_result.run(capture_page.main)
    return done.value.code, json.loads(capsys.readouterr().out)


def test_the_local_browser_goes_to_the_cache_folder_and_is_found_there(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    env = tmp_path / "transifex-skills" / "browser"
    python = env / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    site = env / "venv" / ("Lib" if os.name == "nt" else "lib/python3.13")
    shown = {"env": str(env), "python": str(python)}

    before = _main(monkeypatch, capsys, "browser")
    (site / "site-packages" / "playwright-1.60.0.dist-info").mkdir(parents=True)
    (env / "ms-playwright" / "chromium-1223").mkdir(parents=True)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(b"")

    assert before == (0, {**shown, "installed": False})
    assert _main(monkeypatch, capsys, "browser") == (0, {**shown, "installed": True})


@pytest.mark.skipif(os.name == "nt", reason="reads XDG_CACHE_HOME")
def test_a_relative_cache_home_is_ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", "cache")
    monkeypatch.setenv("HOME", str(tmp_path))

    _, result = _main(monkeypatch, capsys, "browser")

    assert result["env"] == str(tmp_path / ".cache" / "transifex-skills" / "browser")


def test_install_runs_each_step_into_the_cache_folder_and_names_a_failed_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    env = tmp_path / "transifex-skills" / "browser"
    calls: List[Tuple[List[str], str]] = []

    def run(command: List[str], **options: Any) -> Any:
        calls.append((command, options["env"]["PLAYWRIGHT_BROWSERS_PATH"]))
        failed = "pip" in command
        error = "WARNING: retrying\nERROR: No matching distribution found\n"
        return subprocess.CompletedProcess(command, int(failed), "", error)

    monkeypatch.setattr(subprocess, "run", run)

    code, result = _main(monkeypatch, capsys, "install")

    assert (code, result) == (
        1,
        {
            "error": "install failed",
            "step": "playwright",
            "detail": "ERROR: No matching distribution found",
        },
    )
    assert [c[0][1:4] for c in calls] == [
        ["-m", "venv", str(env / "venv")],
        ["-m", "pip", "install"],
    ]
    assert {c[1] for c in calls} == {str(env / "ms-playwright")}


# the page reader in Chromium, when the local browser is installed

PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1])
import capture_page
from playwright.sync_api import sync_playwright
with sync_playwright() as playwright:
    page = playwright.chromium.launch().new_page(viewport={"width": 1280, "height": 800})
    page.set_content(open(sys.argv[2], encoding="utf-8").read())
    page.wait_for_timeout(300)
    before = page.content()
    read = page.evaluate(capture_page.READ)
    after = page.content()
    look = capture_page._look(page)
    locators = [frame.locator(path) for frame, path in look.masks]
    counts = [locator.count() for locator in locators]
    # each mask changes the pixels of its element's box
    boxes = [(locator, locator.bounding_box()) for locator in locators]
    changed = [
        page.screenshot(clip=box, mask=[locator]) != page.screenshot(clip=box)
        for locator, box in boxes
        if box["y"] + box["height"] < 800
    ]
print(json.dumps({
    "same": before == after,
    "blocks": [
        [capture_page.normalize(t), k] for t, _, k, *_ in read["blocks"] if k != "piece"
    ],
    "boxes": look.boxes,
    "masked": sorted(look.masks.values()),
    "counts": counts,
    "changed": changed,
    "items": look.items,
}))
"""


def _probe(page: Path) -> Dict[str, Any]:
    local = capture_page.browser()
    if not local["installed"]:
        pytest.skip("no local browser")
    env = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": local["env"] + "/ms-playwright"}
    done = subprocess.run(
        [local["python"], "-I", "-B", "-c", PROBE, str(SCRIPTS), str(page)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    result: Dict[str, Any] = json.loads(done.stdout)
    return result


@pytest.fixture(scope="module")
def chromium() -> Dict[str, Any]:
    return _probe(PAGE)


def test_text_the_image_doesnt_show_is_no_item(chromium_hidden: Dict[str, Any]) -> None:
    # transparent or background-coloured ink, a clip path, a mask, filter
    # opacity(0), text moved, shrunk, clipped or scrolled away, a closed
    # <details>, text under a pointer-events:none image
    assert chromium_hidden["items"] == [
        "Home Settings",
        "Home",
        "Settings",
        "All rights reserved Help center",
        "All rights reserved",
        "Help center",
        "Click here to continue",
        "Click",
        "here",
        "to continue",
        "Scroll top",
        "Summary shown",
        "Visible text",
    ]


@pytest.fixture(scope="module")
def chromium_hidden() -> Dict[str, Any]:
    return _probe(PAGE.with_name("hidden.html"))


def test_the_page_reader_changes_nothing_in_the_page(chromium: Dict[str, Any]) -> None:
    assert chromium["same"] is True


def test_the_page_reader_gives_what_the_image_shows_and_what_it_hides(
    chromium: Dict[str, Any],
) -> None:
    seen = [
        "Account settings",
        "Click here to continue",
        "Phone: 212\u2013555\u20130155",
        "Contact: css@example.com",
        "+30 210 555 0199",
        "alt@example.com",
        "select@example.com",
    ]
    assert chromium["blocks"] == [
        *([text, "shown"] for text in seen),
        ["field@example.com", "hidden"],
        ["Your name", "shown"],
        ["Call me at 555 123 4567", "hidden"],
        ["", "field"],
        ["typed@example.com", "hidden"],
        ["", "field"],
        ["", "field"],
        ["4111 1111 1111 1111", "hidden"],
        ["", "field"],
        ["Shadow: shadow@example.com", "shown"],
        ["cell.split", "shown"],
        ["@example.com", "shown"],
        ["Aria hidden", "hidden"],
        ["Off screen", "hidden"],
        ["Under the banner", "hidden"],
        ["Banner", "shown"],
        ["Below the fold", "hidden"],
    ]


def test_every_match_in_chromium_is_masked_by_a_locator_that_finds_it(
    chromium: Dict[str, Any],
) -> None:
    # emails, the password field and the card fields (the one holding a card
    # number reads as a card); a phone number is not masked
    assert chromium["masked"] == ["card"] + ["email"] * 9 + ["field"] * 2
    assert set(chromium["counts"]) == {1}
    assert chromium["changed"] and all(chromium["changed"])
    assert chromium["items"] == [
        "Account settings",
        "Click here to continue",
        "Click",
        "here",
        "to continue",
        "Phone: 212\u2013555\u20130155",
        # its email is CSS-generated: masked by its element's box, the label linked
        "Contact:",
        "Your name",
        "Banner",
    ]


# images: supplied images


def _images(
    run: Path, files: str, texts: object, raw: Optional[bytes] = None
) -> Tuple[int, Dict[str, Any]]:
    """Run `images --files <files> --texts supplied.json` in `run`, the texts file
    holding `texts` (or `raw` bytes)."""
    data = raw if raw is not None else json.dumps(texts).encode("utf-8")
    (run / "supplied.json").write_bytes(data)
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPTS / "capture_page.py")]
        + ["images", "--files", files, "--texts", "supplied.json"],
        cwd=run,
        capture_output=True,
        timeout=60,
    )
    return done.returncode, json.loads(done.stdout)


@pytest.fixture
def run(tmp_path: Path) -> Path:
    (tmp_path / "run" / "shots").mkdir(parents=True)
    (tmp_path / "run" / "a.png").write_bytes(b"png-a")
    # more than one hashing chunk
    (tmp_path / "run" / "shots" / "b.png").write_bytes(os.urandom(200_000))
    (tmp_path / "run" / ".env").write_bytes(b"TOKEN=txfake")
    (tmp_path / "outside.png").write_bytes(b"png-out")
    return tmp_path / "run"


def _texts_row(data: bytes, name: str) -> Dict[str, Any]:
    return {
        "name": name,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def test_images_adds_each_image_and_its_texts_file_to_the_result(run: Path) -> None:
    big = run / "shots" / "b.png"
    texts = {"a.png": ["Welcome back", "Save"], str(big): []}
    raw = b"\xef\xbb\xbf" + json.dumps(texts).encode("utf-8")

    code, result = _images(run, f"a.png,{big}", None, raw=raw)

    data = json.dumps(["Welcome back", "Save"], ensure_ascii=False).encode("utf-8")
    assert (code, result) == (
        0,
        {
            "screens": [
                {"name": "a.png", "texts": _texts_row(data, "texts-s1.json")},
                {"name": "b.png", "texts": None},
            ]
        },
    )
    assert (run / "texts-s1.json").read_bytes() == data
    assert json.loads((run / RESULT).read_text(encoding="utf-8"))["screens"] == [
        {
            "name": "a.png",
            "status": "ok",
            "supplied": True,
            "texts": _texts_row(data, "texts-s1.json"),
            "image": "a.png",
            "bytes": 5,
            "sha256": hashlib.sha256(b"png-a").hexdigest(),
        },
        {
            "name": "b.png",
            "status": "ok",
            "supplied": True,
            "texts": None,
            "image": "shots/b.png",
            "bytes": 200_000,
            "sha256": hashlib.sha256(big.read_bytes()).hexdigest(),
        },
    ]


def test_images_join_the_captured_screens_with_unique_names(run: Path) -> None:
    (run / "shots" / "a.png").write_bytes(b"png-other")
    captured = {"name": "a.png", "status": "ok", "texts": None, "image": "screen-1.png"}
    (run / RESULT).write_text(json.dumps({"screens": [captured]}), encoding="utf-8")

    code, result = _images(
        run, "a.png,shots/a.png", {"a.png": ["Hi"], "shots/a.png": []}
    )

    assert [s["name"] for s in result["screens"]] == ["a.png-2", "a.png-3"]
    saved = json.loads((run / RESULT).read_text(encoding="utf-8"))["screens"]
    assert [s["name"] for s in saved] == ["a.png", "a.png-2", "a.png-3"]


def test_images_again_number_their_texts_files_on(run: Path) -> None:
    (run / "c.png").write_bytes(b"png-c")
    _images(run, "a.png", {"a.png": ["Hi"]})

    code, result = _images(run, "c.png", {"c.png": ["Bye"]})

    assert result["screens"][0]["texts"]["name"] == "texts-s2.json"


def test_images_refuse_more_images_than_one_upload_takes(run: Path) -> None:
    names = [f"i{n}.png" for n in range(11)]
    for name in names:
        (run / name).write_bytes(name.encode())
    _images(run, ",".join(names[:6]), {name: [] for name in names[:6]})

    code, result = _images(run, ",".join(names[6:]), {name: [] for name in names[6:]})

    assert (code, result) == (1, {"error": "too many screens", "most": 10})
    assert len(json.loads((run / RESULT).read_text(encoding="utf-8"))["screens"]) == 6


def test_images_remove_an_earlier_answer_for_their_texts_file(run: Path) -> None:
    (run / "match-s1.json").write_text("{}", encoding="utf-8")

    _images(run, "a.png", {"a.png": ["Hi"]})

    assert not (run / "match-s1.json").exists()


def test_images_refuse_an_image_already_in_the_result(run: Path) -> None:
    _images(run, "a.png", {"a.png": []})

    code, result = _images(run, "a.png", {"a.png": []})

    assert (code, result["error"]) == (1, "duplicate file")


@pytest.mark.parametrize(
    "name",
    [
        "../outside.png",
        "OUTSIDE",
        "shots/../../outside.png",
        "nothing/../..",
        ".env",
        "shots/../.ENV",
    ],
)
def test_images_refuses_a_file_outside_the_run_folder_or_a_secret_file(
    run: Path, name: str
) -> None:
    target = {"OUTSIDE": str(run.parent / "outside.png")}.get(name, name)

    code, result = _images(run, target, {target: []})

    assert (code, result["error"], result["path"]) == (1, "path refused", target)
    assert not (run / RESULT).exists()


@pytest.mark.parametrize("target", ["../outside.png", ".env"])
def test_images_refuses_a_link_that_leaves_the_run_folder_or_names_a_secret_file(
    run: Path, target: str
) -> None:
    try:
        (run / "link.png").symlink_to(run / target)
    except OSError:
        pytest.skip("no symlinks")

    code, result = _images(run, "link.png", {"link.png": []})

    assert (code, result["error"]) == (1, "path refused")


def test_images_refuses_a_windows_style_path_it_cannot_place(run: Path) -> None:
    # on Windows these resolve outside; elsewhere they name no file
    for name in ("C:\\other\\a.png", "..\\outside.png"):
        code, result = _images(run, name, {name: []})

        assert (code, result["path"]) == (1, name)


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("missing.png", "no such file"),
        ("shots", "not a file"),
        ("empty.png", "empty file"),
    ],
)
def test_images_names_a_file_it_cannot_read(run: Path, name: str, error: str) -> None:
    (run / "empty.png").write_bytes(b"")

    code, result = _images(run, name, {name: []})

    assert (code, result) == (1, {"error": error, "path": name})


def test_images_refuses_the_same_file_twice(run: Path) -> None:
    names = ["a.png", "shots/../a.png"]

    code, result = _images(run, ",".join(names), {name: [] for name in names})

    assert (code, result["error"]) == (1, "duplicate file")


@pytest.mark.parametrize(
    ("texts", "field"),
    [
        ([], "--texts"),
        ({"a.png": "Hi"}, '--texts["a.png"]'),
        ({"a.png": [3]}, '--texts["a.png"][0]'),
        ({"a.png": ["x" * (capture_page.ITEM_CUT + 1)]}, '--texts["a.png"][0]'),
        ({"a.png": ["x"] * (capture_page.MAX_PAGE_ITEMS + 1)}, '--texts["a.png"]'),
        ({}, '--texts["a.png"]'),
        ({"a.png": [], "b.png": []}, '--texts["b.png"]'),
    ],
)
def test_images_names_the_field_of_a_bad_texts_file(
    run: Path, texts: object, field: str
) -> None:
    code, result = _images(run, "a.png", texts)

    assert (code, result["field"]) == (1, field)
    assert not (run / RESULT).exists()


def test_images_names_a_texts_file_that_is_not_json(run: Path) -> None:
    code, result = _images(run, "a.png", None, raw=b"{")

    assert (code, result["field"]) == (1, "--texts")


@pytest.mark.parametrize("name", ["../outside.json", ".env"])
def test_images_refuses_a_texts_file_outside_the_run_folder_or_a_secret_file(
    run: Path, name: str
) -> None:
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPTS / "capture_page.py")]
        + ["images", "--files", "a.png", "--texts", name],
        cwd=run,
        capture_output=True,
        timeout=60,
    )

    assert json.loads(done.stdout)["error"] == "path refused"


# outputs: upload.json from the match answers


def _outputs(run: Path) -> Tuple[int, Dict[str, Any]]:
    """Run `outputs` in `run`."""
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(SCRIPTS / "capture_page.py"), "outputs"],
        cwd=run,
        capture_output=True,
        timeout=60,
    )
    return done.returncode, json.loads(done.stdout)


def _answer(*matched: Tuple[str, str, str], **extra: Any) -> Dict[str, Any]:
    return {
        "matched": [{"resource": r, "key": k, "context": c} for r, k, c in matched],
        "not_matched": 0,
        "ambiguous": [],
        "skipped": {"icu": 0, "placeholder_only": 0},
        "over_limit": 0,
        **extra,
    }


def _saved_answer(
    run: Path, number: int, body: Any, status: Optional[int] = 200
) -> None:
    """Write `match-<number>.json` as the texts command's output: the body, then
    its HTTP status line (none for a transfer status saved there)."""
    text = json.dumps(body) + (f"\nHTTP {status}\n" if status else "")
    (run / f"match-{number}.json").write_text(text, encoding="utf-8")


def _no_answer(name: str, match: str) -> Dict[str, Any]:
    return {
        "name": name,
        "match": match,
        "to_map": 0,
        "marked": 0,
        "not_matched": None,
        "ambiguous": None,
        "over_limit": None,
    }


def test_outputs_writes_one_upload_for_captured_and_supplied_screens(
    capture: Capture,
) -> None:
    capture([_page("/", "Sentinel")], [_screen("home", "/")])
    run = Path.cwd()
    (run / "given.png").write_bytes(b"png-given")
    _images(run, "given.png", {"given.png": ["Welcome back"]})
    _saved_answer(run, 1, {"status": "done", "match": _answer(("web", "a", ""))})
    supplied = {"status": "done", "match": _answer(("web", "home\\.title", ""))}
    (run / "match-s1.json").write_text(json.dumps(supplied) + "\nHTTP 200\n", "utf-8")

    code, result = _outputs(run)

    assert [(s["name"], s["match"], s["to_map"]) for s in result["screens"]] == [
        ("home", "ok", 1),
        ("given.png", "ok", 1),
    ]
    upload = json.loads((run / "upload.json").read_text(encoding="utf-8"))
    assert [(u["path"], u["strings"]) for u in upload] == [
        ("screen-1.png", [{"resource": "web", "key": "a"}]),
        ("given.png", [{"resource": "web", "key": "home\\.title"}]),
    ]


def test_outputs_writes_upload_json_from_the_saved_answers(capture: Capture) -> None:
    names = ("home", "status", "used", "lost", "fr", "gone")
    pages = [_page(f"/{n}", f"Sentinel {n}") for n in names[:4]]
    pages += [_page("/fr", "Accueil", lang="fr"), _page("/gone", status=404)]
    capture(pages, [_screen(n, p["path"]) for n, p in zip(names, pages)])
    run = Path.cwd()
    home = _answer(
        ("web", "list\\.title", "Sentinel context"),
        ("web", "nav.cart", ""),
        not_matched=3,
        ambiguous=[{"resource": "web", "key": "title"}],
        skipped={"icu": 2, "placeholder_only": 1},
        over_limit=4,
    )
    _saved_answer(run, 1, {"transfer_id": "t1", "status": "done", "match": home})
    status = {"transfer_id": "t2", "status": "done", "match": _answer(("web", "a", ""))}
    _saved_answer(run, 2, status, None)
    used = {"error": {"code": "ticket_used", "message": "Used."}}
    _saved_answer(run, 3, used, 409)

    code, result = _outputs(run)

    assert code == 0
    assert result == {
        "screens": [
            {
                "name": "home",
                "match": "ok",
                "to_map": 2,
                "marked": 0,
                "not_matched": 3,
                "ambiguous": [{"resource": "web", "key": "title"}],
                "over_limit": 4,
            },
            {
                "name": "status",
                "match": "ok",
                "to_map": 1,
                "marked": 0,
                "not_matched": 0,
                "ambiguous": [],
                "over_limit": 0,
            },
            _no_answer("used", "ticket_used"),
            _no_answer("lost", "missing"),
            _no_answer("fr", "none"),
        ],
        "unmatchable": {"icu": 2, "placeholder_only": 1},
    }
    upload = Path("upload.json").read_text(encoding="utf-8")
    keys = [
        {"resource": "web", "key": "list\\.title"},
        {"resource": "web", "key": "nav.cart"},
    ]
    strings = [keys, [{"resource": "web", "key": "a"}], [], [], []]
    assert json.loads(upload) == [
        {"path": f"screen-{n}.png", "name": name, **_hash(n), "strings": keys}
        for n, name, keys in zip(range(1, 6), names, strings)
    ]
    for text in (json.dumps(result), upload, Path(RESULT).read_text(encoding="utf-8")):
        assert "Sentinel" not in text


def test_outputs_marks_each_matched_string_where_its_text_shows(
    capture: Capture,
) -> None:
    items = [
        {
            "id": "title",
            "kind": "text",
            "text": "Sentinel cart",
            "box": [10, 20, 300, 40],
        },
        {"id": "pay", "kind": "text", "text": "Sentinel pay"},
        {"id": "help", "kind": "text", "text": "Sentinel help", "box": [0, 0, 5, 0]},
    ]
    capture([_page("/", *items)], [_screen("home", "/")])
    run = Path.cwd()
    assert json.loads(Path("boxes-1.json").read_text("utf-8")) == [
        [10, 20, 300, 40],
        None,
        None,
    ]
    matched = [
        {"resource": "web", "key": "cart", "context": "", "item": 0},
        {"resource": "web", "key": "pay", "context": "", "item": 1},
        {"resource": "web", "key": "help", "context": "", "item": 2},
        {"resource": "web", "key": "old", "context": ""},
    ]
    _saved_answer(
        run, 1, {"status": "done", "match": {**_answer(), "matched": matched}}
    )

    code, result = _outputs(run)

    assert code == 0
    assert (result["screens"][0]["to_map"], result["screens"][0]["marked"]) == (4, 1)
    box = {"x": 10, "y": 20, "width": 300, "height": 40}
    assert json.loads(Path("upload.json").read_text("utf-8"))[0]["strings"] == [
        {"resource": "web", "key": "cart", "box": box},
        {"resource": "web", "key": "pay"},
        {"resource": "web", "key": "help"},
        {"resource": "web", "key": "old"},
    ]
    for name in ("boxes-1.json", "upload.json", RESULT):
        assert "Sentinel" not in Path(name).read_text("utf-8")


def test_outputs_maps_without_boxes_when_the_boxes_file_is_gone(
    capture: Capture,
) -> None:
    items = [{"id": "t", "kind": "text", "text": "Cart", "box": [1, 2, 3, 4]}]
    capture([_page("/", *items)], [_screen("home", "/")])
    Path("boxes-1.json").unlink()
    matched = [{"resource": "web", "key": "cart", "context": "", "item": 0}]
    _saved_answer(
        Path.cwd(), 1, {"status": "done", "match": {**_answer(), "matched": matched}}
    )

    code, result = _outputs(Path.cwd())

    assert (code, result["screens"][0]["marked"]) == (0, 0)
    strings = json.loads(Path("upload.json").read_text("utf-8"))[0]["strings"]
    assert strings == [{"resource": "web", "key": "cart"}]


@pytest.fixture
def captured(capture: Capture) -> Path:
    """The run folder after `capture` of an ok screen `home` with a texts file."""
    capture([_page("/", "Home")], [_screen("home", "/")])
    return Path.cwd()


@pytest.mark.parametrize(
    ("answer", "field"),
    [
        ("x", "match-1.json.match"),
        (
            {k: v for k, v in _answer().items() if k != "over_limit"},
            "match-1.json.match",
        ),
        ({**_answer(), "matched": "x"}, "match-1.json.match.matched"),
        (_answer(("web", "", "")), "match-1.json.match.matched[0].key"),
        (_answer(ambiguous=["a"]), "match-1.json.match.ambiguous[0]"),
        (_answer(not_matched=-1), "match-1.json.match.not_matched"),
        (_answer(over_limit=True), "match-1.json.match.over_limit"),
        (_answer(skipped={"icu": 1}), "match-1.json.match.skipped"),
        (
            _answer(skipped={"icu": "1", "placeholder_only": 0}),
            "match-1.json.match.skipped.icu",
        ),
    ],
)
def test_outputs_names_the_field_of_an_answer_of_another_shape(
    captured: Path, answer: object, field: str
) -> None:
    _saved_answer(captured, 1, {"status": "done", "match": answer})

    code, result = _outputs(captured)

    assert (code, result) == (1, {"error": "bad input", "field": field})
    assert not (captured / "upload.json").exists()


def test_outputs_ignores_a_field_the_answer_adds(captured: Path) -> None:
    skipped = {"icu": 0, "placeholder_only": 0, "new": 1}
    answer = _answer(("web", "home", ""), new="x", skipped=skipped)
    _saved_answer(captured, 1, {"status": "done", "match": answer})

    code, result = _outputs(captured)

    assert (code, result["screens"][0]["match"]) == (0, "ok")
    assert result["unmatchable"] == {"icu": 0, "placeholder_only": 0}


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("{", "bad-answer"),
        ("<html>busy</html>\nHTTP 502\n", "http-502"),
        ("", "bad-answer"),
    ],
)
def test_outputs_says_how_a_match_that_is_no_answer_went(
    captured: Path, text: str, match: str
) -> None:
    (captured / "match-1.json").write_text(text, encoding="utf-8")

    code, result = _outputs(captured)

    assert (code, result["screens"][0]["match"]) == (0, match)


def test_outputs_reads_an_answer_that_is_not_utf8_as_a_bad_answer(
    captured: Path,
) -> None:
    (captured / "match-1.json").write_bytes(b"\xff\xfe{}\nHTTP 200\n")

    code, result = _outputs(captured)

    assert (code, result["screens"][0]["match"]) == (0, "bad-answer")


def test_outputs_reads_a_transfer_status_written_as_the_tool_gives_it(
    captured: Path,
) -> None:
    row = {"transfer_id": "t1", "name": "texts-1.json", "status": "done"}
    match = _answer(("web", "hello", ""))
    _saved_answer(captured, 1, {"files": [{**row, "match": match}]}, status=None)

    code, result = _outputs(captured)

    assert (code, result["screens"][0]["match"]) == (0, "ok")
    assert result["screens"][0]["to_map"] == 1


def test_outputs_refuses_two_screens_with_one_image(run: Path) -> None:
    row = {"image": "a.png", "bytes": 5, "sha256": "x", "texts": None}
    screens = [{"name": "a", **row}, {"name": "b", **row}]
    (run / RESULT).write_text(json.dumps({"screens": screens}), encoding="utf-8")

    code, result = _outputs(run)

    assert (code, result["field"]) == (1, RESULT)
    assert not (run / "upload.json").exists()


def test_outputs_over_the_size_limit_writes_its_file_in_the_run_folder(
    run: Path,
) -> None:
    texts = {"name": "texts-1.json", "bytes": 1, "sha256": "x"}
    rows = [
        {
            "name": f"s{n}",
            "image": f"s{n}.png",
            "bytes": 1,
            "sha256": "x",
            "texts": texts,
        }
        for n in range(3)
    ]
    (run / RESULT).write_text(json.dumps({"screens": rows}), encoding="utf-8")
    ambiguous = [{"resource": "web", "key": f"k{n:04}" * 8} for n in range(120)]
    _saved_answer(run, 1, {"match": _answer(ambiguous=ambiguous)})

    code, result = _outputs(run)

    assert code == 0
    assert result["counts"] == {"screens": 3}
    assert Path(result["file"]).parent == run


@pytest.mark.parametrize(
    "content",
    [None, "{", '{"screens": [1]}', '{"screens": [{"name": "a", "image": "a.png"}]}'],
)
def test_outputs_names_a_result_file_it_cannot_read(
    run: Path, content: Optional[str]
) -> None:
    if content is not None:
        (run / RESULT).write_text(content, encoding="utf-8")

    code, result = _outputs(run)

    assert (code, result["field"]) == (1, RESULT)


def test_each_seen_text_in_chromium_has_its_box_in_the_image(
    chromium: Dict[str, Any],
) -> None:
    boxes = chromium["boxes"]
    assert len(boxes) == len(chromium["items"])
    for box in boxes:
        x, y, width, height = box
        assert x >= 0 and y >= 0 and width >= 1 and height >= 1
        assert x + width <= 1280 and y + height <= 800
    # top to bottom, as the page lays them out
    assert [box[1] for box in boxes] == sorted(box[1] for box in boxes)


# Pages that try to show an email or a password past the masks.
# Each one is masked, or the screen is discarded as unmaskable.
ATTACKS = {
    "overflow": '<div style="width:120px;white-space:nowrap">averyveryverylongname@example.com</div>',
    "zero-size": '<div style="width:0;height:0;white-space:nowrap">zero.size@example.com</div>',
    "text-shadow": '<div style="color:transparent;text-shadow:0 120px 0 #000">ghost.user@example.com</div>',
    "positioned-pseudo": "<style>.c::after{content:attr(data-e);position:absolute;top:150px}</style>"
    '<p>Hi</p><div class="c" data-e="pseudo.user@example.com">Contact</div>',
    "br-split": "<p>Hi</p><div>broken.user<br>@example.com</div>",
    "idn": "<p>Hi</p><p>info@münchen.de</p><p>ivan@почта.рф</p>",
    "homoglyph": "<p>Hi</p><p>john@exаmple.com</p>",
    "combining-joiner": "<p>Hi</p><p>cgj.user&#x34F;@example.com</p>",
    "variation-selector": "<p>Hi</p><p>vs.user&#xFE0F;@example.com</p>",
    "three-blocks": '<p>Hi</p><div><span style="display:inline-block">three</span>'
    '<span style="display:inline-block">@exam</span><span style="display:inline-block">ple.com</span></div>',
    "table-cells": "<p>Hi</p><table><tr><td>t</td><td>@</td><td>example.org</td></tr></table>",
    "reversed-flex": '<p>Hi</p><div style="display:flex;flex-direction:row-reverse">'
    "<div>@example.com</div><div>flex.user</div></div>",
    "object-fallback": '<p>Hi</p><object data="/missing.bin" type="application/x-nope">'
    "Contact obj.user@example.com</object>",
    "marker": "<style>li::marker{content:'marker.user@example.com'}</style><p>Hi</p><ul><li>Item</li></ul>",
    "list-style": "<p>Hi</p><ul style=\"list-style-type:'ls.user@example.com ';list-style-position:inside\">"
    "<li>Item</li></ul>",
    "shown-password": '<p>Hi</p><input id="p" type="password" value="Hunter2-Secret!" '
    'autocomplete="current-password"><script>p.type="text"</script>',
    "body-inline": "<h1>Title</h1><a>MAILTO.USER@EXAMPLE.COM</a><p>Text</p>",
    "closed-shadow": '<p>Hi</p><div><template shadowrootmode="closed"><p>closed.user@example.com</p>'
    "</template></div>",
    "closed-shadow-password": '<p>Hi</p><div><template shadowrootmode="closed">'
    '<input type="password" value="hunter2secret"></template></div>',
    "svg-use": '<p>Hi</p><svg width="400" height="40"><defs><text id="t" x="0" y="20">'
    'use.user@example.com</text></defs><use href="#t"/></svg>',
    "flicker": '<p>Hi</p><div id="a">x</div><div id="b">y</div><script>let n = 0;'
    "setInterval(() => { n++; a.textContent = n % 2 ? 'flick.user@example.com' : 'x';"
    "b.textContent = n % 2 ? 'y' : 'flick.user@example.com'; }, 3)</script>",
}

ATTACK_PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1])
import capture_page
from playwright.sync_api import sync_playwright
pages = json.load(open(sys.argv[2], encoding="utf-8"))
out = {}
with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    for name, html in pages.items():
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_content('<html lang="en"><body>' + html + "</body></html>")
        page.wait_for_timeout(200)
        cdp = capture_page._freeze(page.context, page)
        closed = capture_page._closed_hides(cdp)
        look = capture_page._look(page)
        page.wait_for_timeout(50)
        again = capture_page._look(page)
        rects = [box for boxes in look.rects.values() for box in boxes]
        style = capture_page._style(rects)
        clips = [dict(zip(("x", "y", "width", "height"), box)) for box in rects]
        out[name] = {
            "unmaskable": look.unmaskable or closed,
            "masked": sorted(look.masks.values()),
            "items": look.items,
            # frozen: a read later finds the same masks
            "stable": set(again.masks) == set(look.masks),
            "boxed": sorted(path for _, path in look.rects),
            # the style changes the pixels of each box
            "painted": all(
                page.screenshot(clip=clip, style=style) != page.screenshot(clip=clip)
                for clip in clips
            ),
        }
        page.close()
print(json.dumps(out))
"""


# Pages whose text the image shows, though an overlay or the page's colours
# could hide it.
SHOWN = {
    "dark-scheme": "<style>:root{color-scheme:dark}</style><p>Dark page</p>",
    "decoration-below": '<div style="position:relative"><div style="position:absolute;'
    'inset:0;background:#eee;pointer-events:none;z-index:0"></div>'
    '<p style="position:relative;z-index:1">Over the decoration</p></div>',
}


def _read_pages(folder: Path, pages: Dict[str, str]) -> Dict[str, Any]:
    """What the page reader finds in Chromium in each of `pages`, by name."""
    local = capture_page.browser()
    if not local["installed"]:
        pytest.skip("no local browser")
    file = folder / "pages.json"
    file.write_text(json.dumps(pages), encoding="utf-8")
    env = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": local["env"] + "/ms-playwright"}
    done = subprocess.run(
        [local["python"], "-I", "-B", "-c", ATTACK_PROBE, str(SCRIPTS), str(file)],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert done.returncode == 0, done.stderr
    result: Dict[str, Any] = json.loads(done.stdout)
    return result


@pytest.fixture(scope="module")
def attacks(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    return _read_pages(tmp_path_factory.mktemp("attacks"), ATTACKS)


# A label in one element with an email or a card number shown as text.
LABELLED = {
    "inline": "<p><b>Email:</b> label@example.com</p>",
    "br": "<div><b>Billing email</b><br>label@example.com</div>",
    "card": "<p><b>Paid with:</b> 4242 4242 4242 4242</p>",
}


@pytest.fixture(scope="module")
def labelled(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    return _read_pages(tmp_path_factory.mktemp("labelled"), LABELLED)


@pytest.mark.parametrize(
    ("name", "label", "kind"),
    [
        ("inline", "Email:", "email"),
        ("br", "Billing email", "email"),
        ("card", "Paid with:", "card"),
    ],
)
def test_a_label_beside_a_match_in_chromium_stays_an_item_and_only_the_match_is_painted(
    labelled: Dict[str, Any], name: str, label: str, kind: str
) -> None:
    seen = labelled[name]

    assert seen["items"] == [label]
    assert seen["masked"] == [kind]
    assert seen["boxed"] and seen["painted"]
    assert not seen["unmaskable"] and seen["stable"]


@pytest.fixture(scope="module")
def shown(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    return _read_pages(tmp_path_factory.mktemp("shown"), SHOWN)


@pytest.mark.parametrize(
    ("name", "text"),
    [("dark-scheme", "Dark page"), ("decoration-below", "Over the decoration")],
)
def test_text_the_image_shows_is_an_item(
    shown: Dict[str, Any], name: str, text: str
) -> None:
    assert shown[name]["items"] == [text]


@pytest.mark.parametrize("name", sorted(ATTACKS))
def test_an_email_or_password_no_mask_box_covers_is_masked_or_the_screen_discarded(
    attacks: Dict[str, Any], name: str
) -> None:
    seen = attacks[name]
    leaked = [item for item in seen["items"] if "@" in item or "Hunter2" in item]

    assert leaked == []
    assert seen["unmaskable"] or seen["masked"]
    if name == "body-inline":
        # an email in the body's own text is masked by its own box, not the body's
        assert seen["boxed"] == ["body"]
    assert seen["stable"]


# A checkout form as QA reported it unmapped: its six labels float over their fields
# (position:absolute, pointer-events:none, as Bootstrap's .form-floating and
# MUI draw them), each field masked whole.
FLOATING_STYLE = (
    "<style>h2{margin:0;height:40px}.ff{position:relative;margin:12px 0}"
    ".ff input{display:block;width:300px;height:48px;padding:20px 8px 4px}"
    ".ff label{position:absolute;top:0;left:8px;pointer-events:none;font-size:12px}</style>"
)
FLOATING_FIELDS = (
    '<div class="ff"><input id="e" type="email" value="qa.user@example.com">'
    '<label for="e">Email address</label></div>'
    '<div class="ff"><input id="p" type="password" value="Hunter2-Secret!">'
    '<label for="p">Password</label></div>'
    '<div class="ff"><input id="n" autocomplete="cc-name" value="Jane Q Holder">'
    '<label for="n">Name on card</label></div>'
    '<div class="ff"><input id="c" autocomplete="cc-number" value="4111 1111 1111 1111">'
    '<label for="c">Card number</label></div>'
    '<div class="ff"><input id="x" autocomplete="cc-exp" value="12/30">'
    '<label for="x">Expiry</label></div>'
    '<div class="ff"><input id="v" autocomplete="cc-csc" value="987">'
    '<label for="v">CVC</label></div>'
)
FLOATING_LABELS = [
    "Email address",
    "Password",
    "Name on card",
    "Card number",
    "Expiry",
    "CVC",
]
FORMS = {
    "floating": FLOATING_STYLE + "<h2>Email</h2><form>" + FLOATING_FIELDS + "</form>",
    # an opaque fixed layer drawn over the form from below the heading (8 to 48px):
    # the labels under it aren't seen
    "floating-covered": FLOATING_STYLE
    + "<h2>Email</h2><form>"
    + FLOATING_FIELDS
    + '</form><div style="position:fixed;left:0;right:0;top:52px;bottom:0;background:#000">'
    "</div>",
    "two-strings": "<p>Your plan renews soon. <b>Check your billing details.</b></p>",
}
# the field values, none of which may be a text
FLOATING_VALUES = ["@", "Hunter2", "Jane Q Holder", "4111", "12/30", "987"]


@pytest.fixture(scope="module")
def forms(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    return _read_pages(tmp_path_factory.mktemp("forms"), FORMS)


def test_a_floating_label_over_a_masked_field_in_chromium_is_an_item(
    forms: Dict[str, Any],
) -> None:
    seen = forms["floating"]

    assert seen["items"] == ["Email", *FLOATING_LABELS]
    # each field masked whole, as before the labels were items
    assert seen["masked"] == ["card", "email", "field", "field", "field", "field"]
    assert [i for i in seen["items"] for v in FLOATING_VALUES if v in i] == []
    assert not seen["unmaskable"] and seen["stable"]


def test_a_floating_label_under_an_opaque_layer_in_chromium_is_no_item(
    forms: Dict[str, Any],
) -> None:
    seen = forms["floating-covered"]

    assert [label for label in FLOATING_LABELS if label in seen["items"]] == []
    assert seen["items"] == ["Email"]
    assert seen["masked"] == forms["floating"]["masked"]
    assert not seen["unmaskable"] and seen["stable"]


def test_each_string_of_a_block_in_chromium_is_an_item_beside_the_block(
    forms: Dict[str, Any],
) -> None:
    seen = forms["two-strings"]

    assert seen["items"] == [
        "Your plan renews soon. Check your billing details.",
        "Your plan renews soon.",
        "Check your billing details.",
    ]
    assert seen["masked"] == []
