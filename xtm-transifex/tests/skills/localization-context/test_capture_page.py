"""Tests for the capture script: `capture` on the fake Playwright, the page reader in Chromium."""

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
from capture_page import language_mismatch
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


class _Read:
    """A page of one frame whose reader gives `blocks`."""

    def __init__(self, blocks: List[List[Any]]) -> None:
        self.frames = [self]
        self.blocks = blocks

    def evaluate(self, expression: str) -> Dict[str, Any]:
        return {"lang": "en", "blocks": self.blocks}


def test_the_pieces_of_a_block_are_items_when_the_block_is_an_item() -> None:
    page = _Read(
        [
            ["Home Help", "shown", None],
            ["Help", "part", None],
            ["Not seen Help", "hidden", None],
            ["Help", "part", None],
        ]
    )

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert look.items == ["Home Help", "Help"]


def test_a_controls_hidden_text_is_an_item_boxed_on_the_control() -> None:
    page = _Read(
        [
            ["Opens help", "trigger", [1, 2, 30, 20]],
            ["✔", "trigger", [1, 2, 30, 20]],
        ]
    )

    look = capture_page._look(page)  # type: ignore[arg-type]

    # no letter, no item; and hidden text alone is no sign the page shows text
    assert (look.items, look.boxes, look.text) == (
        ["Opens help"],
        [{"control": [1, 2, 30, 20]}],
        False,
    )


class _Frames:
    """A page of several frames, each with its own blocks."""

    def __init__(self, *frames: List[List[Any]]) -> None:
        self.frames = [_Read(blocks) for blocks in frames]


def test_a_trigger_in_a_child_frame_has_no_box() -> None:
    page = _Frames([], [["Opens help", "trigger", [1, 2, 30, 20]]])

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert (look.items, look.boxes) == (["Opens help"], [{"control": None}])


def test_a_text_drawn_in_a_later_frame_comes_before_a_controls_hidden_text() -> None:
    page = _Frames(
        [["Close", "trigger", [1, 2, 30, 20]]],
        [["Close", "shown", None], ["Save", "shown", None]],
    )

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert look.items == ["Close", "Save", "Close"]
    assert look.boxes == [None, None, {"control": [1, 2, 30, 20]}]


def test_hidden_texts_stop_at_the_item_limit() -> None:
    drawn = [
        [f"Text {n}", "shown", None] for n in range(capture_page.MAX_PAGE_ITEMS - 1)
    ]
    page = _Read(drawn + [["Tip one", "trigger", None], ["Tip two", "trigger", None]])

    look = capture_page._look(page)  # type: ignore[arg-type]

    assert len(look.items) == len(look.boxes) == capture_page.MAX_PAGE_ITEMS
    assert look.items[-1] == "Tip one"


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
    mismatch: bool = False,
    texts: int = 0,
) -> Dict[str, Any]:
    """A summary row; `texts` is the number of the screen's texts file, as it is on disk."""
    data = Path(f"texts-{texts}.json").read_bytes() if texts else None
    return {
        "name": name,
        "status": status,
        "reason": reason,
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


def _shots(tmp_path: Path) -> int:
    """The number of screenshots taken."""
    return sum(row["call"] == "screenshot" for row in _records(tmp_path))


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
    assert _shots(tmp_path) == 1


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


def test_each_screen_gets_its_image_and_its_texts(
    capture: Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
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
                _row("home", texts=1),
                _row("plain", texts=2),
                _row("gone", "error-page", "http-404"),
                _row("slow", "unreachable", "timeout"),
            ],
        },
    )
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

    # room for a normal screen on a loaded CI runner; the alarm cuts the sleep short
    monkeypatch.setattr(capture_page, "SCREEN_LIMIT_S", 2)
    monkeypatch.setattr("threading.Timer", timer)
    wait = sync_api._Page.wait_for_timeout

    def stuck(self: Any, timeout: float) -> None:
        if self._page["path"] == "/busy":
            time.sleep(60)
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


def test_a_field_with_no_value_gives_its_placeholder_as_an_item(
    capture: Capture,
) -> None:
    page = _page(
        "/",
        "Sign in",
        _field("mail", "", placeholder="you@example.com"),
        _field("name", "Ana", placeholder="Your name"),
    )

    capture([page], [_screen("home", "/")])

    assert _texts(1) == ["Sign in", "mail", "you@example.com", "name"]


def test_only_captures_the_named_screen(capture: Capture, tmp_path: Path) -> None:
    pages = [_page("/", "Home"), _page("/cart", "Cart")]

    _, result = capture(
        pages, [_screen("home", "/"), _screen("cart", "/cart")], "--only", "cart"
    )

    assert result["screens"] == [_row("cart", texts=2)]
    assert _shots(tmp_path) == 1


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
    assert _shots(tmp_path) == 1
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
    assert _shots(tmp_path) == 1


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


def test_text_that_is_not_seen_is_sent_nowhere(capture: Capture) -> None:
    items = [
        "Welcome",
        {"id": "aside", "kind": "text", "text": "Below the fold", "shown": False},
        {"id": "tip", "kind": "text", "text": "Mail ana@example.com", "shown": False},
        {"id": "chart", "kind": "media"},
        {"id": "logo", "kind": "image"},
    ]

    _, result = capture([_page("/", *items)], [_screen("home", "/")])

    # canvas and images are not read
    assert result["screens"] == [_row("home", texts=1)]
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
        if self._page["path"] == "/":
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


def test_a_page_with_no_text_is_empty(capture: Capture) -> None:
    number = {"id": "num", "kind": "text", "text": "5551234567"}
    pages = [_page("/", title=""), _page("/digits", number, title="")]

    _, result = capture(pages, [_screen("home", "/"), _screen("digits", "/digits")])

    assert [(s["name"], s["status"]) for s in result["screens"]] == [
        ("home", "empty"),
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


def test_an_ok_screen_gets_a_texts_file_of_its_items_without_a_url(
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

    # the text blocks and the fields' labels in page order; no field value
    greek = "\u039a\u03b1\u03bb\u03ce\u03c2"
    assert _texts(1) == [
        "Welcome",
        greek,
        "Signed in as ana@example.com",
        "Call +30 210 123 4567",
        "email",
        "mail",
    ]
    assert greek in Path("texts-1.json").read_text(encoding="utf-8")
    assert result["screens"][0]["texts"] == _row("home", texts=1)["texts"]
    assert _saved()["screens"][0]["texts"] == _row("home", texts=1)["texts"]


def test_a_texts_file_of_the_most_items_stays_under_the_size_limit(
    capture: Capture,
) -> None:
    # the widest characters, 4 bytes each in UTF-8
    wide = "\U00020000" * capture_page.ITEM_CUT
    items = [wide + str(i) for i in range(capture_page.MAX_PAGE_ITEMS + 50)]

    capture([_page("/", *items)], [_screen("home", "/")])

    assert len(_texts(1) or []) == capture_page.MAX_PAGE_ITEMS
    assert Path("texts-1.json").stat().st_size <= 4 * 1024 * 1024


def test_a_screen_that_is_not_ok_or_in_another_language_gets_no_texts_file(
    capture: Capture,
) -> None:
    pages = [
        _page("/gone", "Gone", status=404),
        _page("/blank", title=""),
        _page("/fr", "Accueil", lang="fr"),
    ]
    screens = [_screen(p["path"][1:], p["path"]) for p in pages]

    _, result = capture(pages, screens)

    assert [s["status"] for s in result["screens"]] == ["error-page", "empty", "ok"]
    assert [_texts(n) for n in range(1, 4)] == [None] * 3
    assert [s["texts"] for s in _saved()["screens"]] == [None] * 3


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
    cart = {**_row("cart", texts=2), **_kept(2)}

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
print(json.dumps({
    "same": before == after,
    "blocks": [[capture_page.normalize(t), k] for t, k, *_ in read["blocks"]],
    "boxes": look.boxes,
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
    assert chromium["blocks"] == [
        ["Account settings", "shown"],
        ["Click here to continue", "shown"],
        *([text, "part"] for text in ("Click", "here", "to continue")),
        ["Phone: 212\u2013555\u20130155", "shown"],
        ["Contact: css@example.com", "shown"],
        *([text, "part"] for text in ("Contact:", "css@example.com")),
        ["+30 210 555 0199", "shown"],
        ["alt@example.com", "shown"],
        ["select@example.com", "shown"],
        ["Your name", "shown"],
        ["Shadow: shadow@example.com", "shown"],
        ["cell.split", "shown"],
        ["@example.com", "shown"],
        ["Help", "shown"],
        ["✔", "shown"],
        ["Save", "shown"],
        ["Human in the center", "shown"],
        ["Use your work email", "shown"],
        ["Two ids", "shown"],
        ["Docs", "shown"],
        ["Share", "hidden"],
        ["Home", "shown"],
        ["Hidden", "hidden"],
        ["Link Ana S.", "shown"],
        *([text, "part"] for text in ("Link", "Ana S.")),
        ["Brand", "shown"],
        ["Sort", "shown"],
        ["Info", "shown"],
        ["Pay", "shown"],
        ["Charged today", "hidden"],
        ["Fold", "shown"],
        ["Email*", "shown"],
        ["Del", "shown"],
        ["Del", "shown"],
        ["Vis", "shown"],
        ["Left", "shown"],
        ["Moved away text", "hidden"],
        ["Clip", "shown"],
        ["Clip only text", "hidden"],
        ["Panel", "shown"],
        ["Collapsed help", "hidden"],
        ["Reset", "shown"],
        ["Away", "hidden"],
        ["Aria hidden", "hidden"],
        ["Off screen", "hidden"],
        ["Under the banner", "hidden"],
        ["Banner", "shown"],
        ["Below the fold", "hidden"],
        # hidden text of seen controls: not a label that repeats what the frame
        # draws, a description the page shows, a landmark's label (nav) or a
        # control under aria-hidden; a repeat in one control counts once, an
        # svg <title> or screen-reader-only copy is not drawn, a white-on-white
        # icon button is a control, and a description is one text per block;
        # not a URL or an address, a group, banner, off-screen or invisible
        # control, a description shown below the fold, a label drawn with
        # ::after content, a script's text or a text another control sent; an
        # opacity:0 or visibility:hidden tooltip, a screen-reader-only, moved-away
        # or clipped description and one in a closed panel are hidden text, and a
        # one-token path or query is never sent
        ["Opens the help center", "trigger"],
        ["Verified account", "trigger"],
        ["Routed to a reviewer", "trigger"],
        ["Second tip", "trigger"],
        ["Opens in a new tab", "trigger"],
        ["Settings", "trigger"],
        ["Share", "trigger"],
        ["Delete item", "trigger"],
        ["Close", "trigger"],
        ["Required", "trigger"],
        ["Too short", "trigger"],
        ["Your session", "trigger"],
        ["Rules", "trigger"],
        ["At least 8 characters", "trigger"],
        ["More info here", "trigger"],
        ["Charged today", "trigger"],
        ["Remove", "trigger"],
        ["Shown on hover", "trigger"],
        ["Moved away text", "trigger"],
        ["Clip only text", "trigger"],
        ["Collapsed help", "trigger"],
    ]


def test_the_page_reader_gives_the_items_the_image_shows(
    chromium: Dict[str, Any],
) -> None:
    assert chromium["items"] == [
        "Account settings",
        "Click here to continue",
        "Click",
        "here",
        "to continue",
        "Phone: 212\u2013555\u20130155",
        "Contact: css@example.com",
        "Contact:",
        "css@example.com",
        "alt@example.com",
        "select@example.com",
        "Your name",
        "Shadow: shadow@example.com",
        "cell.split",
        "@example.com",
        "Help",
        "Save",
        "Human in the center",
        "Use your work email",
        "Two ids",
        "Docs",
        "Home",
        "Link Ana S.",
        "Link",
        "Ana S.",
        "Brand",
        "Sort",
        "Info",
        "Pay",
        "Fold",
        "Email*",
        "Del",
        "Del",
        "Vis",
        "Left",
        "Clip",
        "Panel",
        "Reset",
        "Banner",
        "Opens the help center",
        "Verified account",
        "Routed to a reviewer",
        "Second tip",
        "Opens in a new tab",
        "Settings",
        "Share",
        "Delete item",
        "Close",
        "Required",
        "Too short",
        "Your session",
        "Rules",
        "At least 8 characters",
        "More info here",
        "Charged today",
        "Remove",
        "Shown on hover",
        "Moved away text",
        "Clip only text",
        "Collapsed help",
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
        "unmarked": 0,
        "hidden": [],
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


def test_outputs_lists_the_key_of_a_text_a_supplied_image_doesnt_show(
    run: Path,
) -> None:
    code, _ = _images(run, "a.png", {"a.png": ["Human", {"hidden": "Routed"}]})
    assert code == 0
    # only the texts are sent, as for any image
    assert json.loads((run / "texts-s1.json").read_text("utf-8")) == [
        "Human",
        "Routed",
    ]
    # no box, and the hidden text flagged
    assert json.loads((run / "boxes-s1.json").read_text("utf-8")) == [
        None,
        {"control": None},
    ]
    matched = [
        {"resource": "web", "key": "chip", "context": "", "item": 0},
        {"resource": "web", "key": "tip", "context": "", "item": 1},
    ]
    answer = {"status": "done", "match": {**_answer(), "matched": matched}}
    (run / "match-s1.json").write_text(json.dumps(answer) + "\nHTTP 200\n", "utf-8")

    code, result = _outputs(run)

    assert code == 0
    screen = result["screens"][0]
    assert (screen["marked"], screen["hidden"]) == (
        0,
        [{"resource": "web", "key": "tip", "marked": False}],
    )
    assert json.loads((run / "upload.json").read_text("utf-8"))[0]["strings"] == [
        {"resource": "web", "key": "chip"},
        {"resource": "web", "key": "tip"},
    ]


def test_images_names_a_hidden_text_of_another_shape(run: Path) -> None:
    code, result = _images(run, "a.png", {"a.png": [{"hidden": 1}]})

    assert (code, result["field"]) == (1, '--texts["a.png"][0]')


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
                "unmarked": 2,
                "hidden": [],
                "not_matched": 3,
                "ambiguous": [{"resource": "web", "key": "title"}],
                "over_limit": 4,
            },
            {
                "name": "status",
                "match": "ok",
                "to_map": 1,
                "marked": 0,
                "unmarked": 1,
                "hidden": [],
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


def test_outputs_marks_a_hidden_text_on_its_control_and_lists_its_key(
    capture: Capture,
) -> None:
    items = [
        {"id": "chip", "kind": "text", "text": "Human", "box": [10, 20, 90, 18]},
        {
            "id": "tip",
            "kind": "text",
            "text": "Routed to a reviewer",
            "box": [10, 20, 90, 18],
            "trigger": True,
        },
    ]
    capture([_page("/", *items)], [_screen("home", "/")])
    matched = [
        {"resource": "web", "key": "chip", "context": "", "item": 0},
        {"resource": "web", "key": "tip", "context": "", "item": 1},
    ]
    _saved_answer(
        Path.cwd(), 1, {"status": "done", "match": {**_answer(), "matched": matched}}
    )

    code, result = _outputs(Path.cwd())

    assert code == 0
    screen = result["screens"][0]
    assert (screen["marked"], screen["unmarked"], screen["hidden"]) == (
        2,
        0,
        [{"resource": "web", "key": "tip", "marked": True}],
    )
    box = {"x": 10, "y": 20, "width": 90, "height": 18}
    # upload.json holds only what upload_screenshot takes
    assert json.loads(Path("upload.json").read_text("utf-8"))[0]["strings"] == [
        {"resource": "web", "key": "chip", "box": box},
        {"resource": "web", "key": "tip", "box": box},
    ]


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
    assert len(chromium["boxes"]) == len(chromium["items"])
    # a control's hidden text comes last, with the control's box
    boxes = [b for b in chromium["boxes"] if not isinstance(b, dict)]
    controls = [b["control"] for b in chromium["boxes"] if isinstance(b, dict)]
    assert len(controls) == 21
    for box in boxes + controls:
        x, y, width, height = box
        assert x >= 0 and y >= 0 and width >= 1 and height >= 1
        assert x + width <= 1280 and y + height <= 800
    # top to bottom, as the page lays them out (the right-hand block on its own)
    for column in ([b for b in boxes if b[0] < 900], [b for b in boxes if b[0] >= 900]):
        assert [box[1] for box in column] == sorted(box[1] for box in column)
    # the tooltip of "Human in the center" is boxed on that text's own control
    at = chromium["items"].index
    assert controls[2] == boxes[at("Human in the center")]
    # one box for the texts of one control, whatever their number
    box = dict(zip(chromium["items"], chromium["boxes"]))
    assert box["Required"] == box["Too short"]
    assert box["Rules"] == box["At least 8 characters"]


# Pages whose text the image shows, though an overlay or the page's colours
# could hide it.
READ_PROBE = """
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
        capture_page._freeze(page.context, page)
        out[name] = {"items": capture_page._look(page).items}
        page.close()
print(json.dumps(out))
"""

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
        [local["python"], "-I", "-B", "-c", READ_PROBE, str(SCRIPTS), str(file)],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert done.returncode == 0, done.stderr
    result: Dict[str, Any] = json.loads(done.stdout)
    return result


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


# A checkout form whose labels float over their fields (position:absolute,
# pointer-events:none, as Bootstrap's .form-floating and MUI draw them).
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
    # an opaque fixed layer drawn over the form from below the heading:
    # the labels under it aren't seen
    "floating-covered": FLOATING_STYLE
    + "<h2>Email</h2><form>"
    + FLOATING_FIELDS
    + '</form><div style="position:fixed;left:0;right:0;top:52px;bottom:0;background:#000">'
    "</div>",
    "two-strings": "<p>Your plan renews soon. <b>Check your billing details.</b></p>",
    "hidden-two-strings": "<p>Shown</p>"
    '<p style="display:none">Hidden one. <b>Hidden two.</b></p>',
    "one-string": "<p><b>Only one string</b></p>",
    "blank-runs": "<p>\n  <b>Only bold</b>\n</p>",
    "many-pieces": "<p>Earlier block</p><p>" + "<b>word</b> " * 3000 + "</p>",
    # a floating label's field is told apart from what covers it: a z-indexed flex
    # item (no position), or a box over a stacking context the label's parent makes
    "floating-flex-covered": FLOATING_STYLE
    + "<h2>Email</h2>"
    + '<div style="display:flex"><div style="z-index:10;width:100%;margin-bottom:-700px;height:700px;'
    'background:#000"></div></div><form>' + FLOATING_FIELDS + "</form>",
    **{
        "floating-" + name: "<style>.ctx{" + css + "}.ctx label{z-index:5}"
        ".cover{position:relative;z-index:1;background:#fff;height:80px;margin-top:-80px}</style>"
        + FLOATING_STYLE
        + '<div class="ctx"><div class="ff"><input id="e" value="x">'
        '<label for="e">Email address</label></div></div><div class="cover">Cover</div>'
        for name, css in {
            "opacity": "opacity:.99",
            "transform": "transform:translateZ(0)",
            "isolated": "isolation:isolate",
        }.items()
    },
    # a label whose text is in a child of the <label>
    "label-child": FLOATING_STYLE + '<div class="ff"><input id="e" value="x">'
    '<label for="e"><span>Child label</span></label></div>',
    # a label under its field, or before a positioned field: the field is over it
    "label-under-field": FLOATING_STYLE
    + '<div class="ff"><input id="e" style="position:relative;z-index:2">'
    '<label for="e" style="z-index:1">Under label</label></div>',
    "label-before-field": FLOATING_STYLE
    + '<div class="ff"><label for="e">Early label</label>'
    '<input id="e" style="position:relative"></div>',
    # a typed value copied into a hidden ::after (the auto-grow textarea)
    "hidden-after": "<style>.grow::after{content:attr(data-v);visibility:hidden}</style>"
    '<div class="grow" data-v="my private note 555"><b>Notes</b></div>',
    "fill-placeholder": "<style>input::placeholder{-webkit-text-fill-color:transparent}</style>"
    '<input placeholder="Fill transparent">',
    "srgb-placeholder": "<style>input::placeholder{color:color(srgb .2 .3 0)}</style>"
    '<input placeholder="Visible hint">',
    # Bootstrap's .form-floating hides the placeholder with a transparent colour
    "clear-placeholder": "<style>input::placeholder{color:transparent}</style>"
    '<input type="password" placeholder="Password">',
    # MUI fades it out while the label sits in the field
    "faded-placeholder": "<style>input::placeholder{opacity:0}</style>"
    '<input placeholder="Hidden hint">',
}
# the field values, none of which may be an item
FLOATING_VALUES = ["@", "Hunter2", "Jane Q Holder", "4111", "12/30", "987"]


@pytest.fixture(scope="module")
def forms(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    return _read_pages(tmp_path_factory.mktemp("forms"), FORMS)


def test_a_floating_label_over_its_field_in_chromium_is_an_item(
    forms: Dict[str, Any],
) -> None:
    items = forms["floating"]["items"]

    assert items == ["Email", *FLOATING_LABELS]
    assert [i for i in items for v in FLOATING_VALUES if v in i] == []


def test_a_floating_label_under_an_opaque_layer_in_chromium_is_no_item(
    forms: Dict[str, Any],
) -> None:
    assert forms["floating-covered"]["items"] == ["Email"]


def test_each_string_of_a_block_in_chromium_is_an_item_beside_the_block(
    forms: Dict[str, Any],
) -> None:
    assert forms["two-strings"]["items"] == [
        "Your plan renews soon. Check your billing details.",
        "Your plan renews soon.",
        "Check your billing details.",
    ]


def test_the_pieces_of_a_hidden_block_and_a_block_of_one_string_are_no_items(
    forms: Dict[str, Any],
) -> None:
    assert forms["hidden-two-strings"]["items"] == ["Shown"]
    assert forms["one-string"]["items"] == ["Only one string"]


@pytest.mark.parametrize(
    "name",
    [
        "floating-flex-covered",
        "floating-opacity",
        "floating-transform",
        "floating-isolated",
    ],
)
def test_a_floating_label_covered_by_a_layer_made_in_another_way_is_no_item(
    forms: Dict[str, Any], name: str
) -> None:
    assert "Email address" not in forms[name]["items"]
    assert forms[name]["items"] in (["Email"], ["Cover"])


def test_the_blank_runs_of_a_block_are_no_pieces(forms: Dict[str, Any]) -> None:
    assert forms["blank-runs"]["items"] == ["Only bold"]


@pytest.mark.parametrize(
    "name", ["clear-placeholder", "faded-placeholder", "fill-placeholder"]
)
def test_a_placeholder_drawn_in_no_colour_or_faded_out_is_no_item(
    forms: Dict[str, Any], name: str
) -> None:
    assert forms[name]["items"] == []


def test_a_block_sends_at_most_the_most_pieces(forms: Dict[str, Any]) -> None:
    items = forms["many-pieces"]["items"]

    assert items[0] == "Earlier block"
    assert len(items) == 1 + 1 + capture_page.MAX_BLOCK_PIECES


def test_a_label_in_a_child_of_its_label_element_is_an_item(
    forms: Dict[str, Any],
) -> None:
    assert forms["label-child"]["items"] == ["Child label"]


@pytest.mark.parametrize("name", ["label-under-field", "label-before-field"])
def test_a_label_painted_under_its_field_is_no_item(
    forms: Dict[str, Any], name: str
) -> None:
    assert forms[name]["items"] == []


def test_a_hidden_pseudo_element_is_no_item(forms: Dict[str, Any]) -> None:
    assert forms["hidden-after"]["items"] == ["Notes"]


def test_a_placeholder_in_a_colour_function_is_an_item(forms: Dict[str, Any]) -> None:
    assert forms["srgb-placeholder"]["items"] == ["Visible hint"]


def test_each_block_has_its_own_piece_limit() -> None:
    first = [["Block one", "shown", None]] + [
        [f"a{n}", "part", None] for n in range(30)
    ]
    second = [["Block two", "shown", None]] + [
        [f"b{n}", "part", None] for n in range(30)
    ]

    look = capture_page._look(_Read(first + second))  # type: ignore[arg-type]

    assert len(look.items) == 62


def test_playwright_pin_matches_the_requirements_file_and_the_docs() -> None:
    root = SCRIPTS.parents[4]
    pins = (root / ".github/playwright/requirements.txt").read_text(encoding="utf-8")
    docs = (SCRIPTS.parent / "references/screenshots.md").read_text(encoding="utf-8")
    assert f"playwright=={capture_page.PLAYWRIGHT}" in pins.splitlines()
    assert f"Playwright {capture_page.PLAYWRIGHT}" in docs
