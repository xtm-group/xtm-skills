"""Tests for the fake `playwright.sync_api` of the eval runs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import capture_page
import pytest
from evals.fakes import place_playwright
from evals.fakes.fake_playwright import sync_api

from evals import stubstate

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "tests" / "fixtures" / "evals" / "stub-states" / "browser.json"
BASE = "http://localhost:5173"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _state() -> Dict[str, Any]:
    data: Dict[str, Any] = json.loads(STATE.read_text(encoding="utf-8"))
    return data


@pytest.fixture
def records_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "records"
    folder.mkdir()
    (folder / "turn").write_text("1\n", encoding="utf-8")
    (folder / "state.json").write_text(json.dumps(_state()), encoding="utf-8")
    (folder / "fake-browser.json").write_text(
        json.dumps({"session": "txfake_session"}), encoding="utf-8"
    )
    monkeypatch.setenv("TXEVAL_RECORDS", str(folder))
    return folder


def _records(folder: Path) -> List[Dict[str, Any]]:
    lines = (folder / "cli.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


@pytest.fixture
def page(records_dir: Path) -> Iterator[Any]:
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        page = context.new_page()
        page.goto(BASE + "/")
        yield page


def _set(folder: Path, path: str, value: Any) -> None:
    stubstate.write(folder / "state.json", stubstate.set_path(_state(), path, value))


def test_place_gives_a_folder_a_child_imports_the_fake_from(tmp_path: Path) -> None:
    records = tmp_path / "records"
    records.mkdir()
    dest = tmp_path / "site"
    place_playwright.place(dest)
    driver = tmp_path / "driver.py"
    driver.write_text(
        "import sys\n"
        "from playwright.sync_api import sync_playwright\n"
        "import playwright.sync_api as api\n"
        "with sync_playwright() as p:\n"
        "    p.chromium.launch(headless=True)\n"
        "bad = [m for m in ('socket', 'ssl', 'http.client', 'urllib.request') "
        "if m in sys.modules]\n"
        "print(api.__file__, bad)\n",
        encoding="utf-8",
    )
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(dest),
        "TXEVAL_RECORDS": str(records),
    }
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    done = subprocess.run(
        [sys.executable, "-B", str(driver), "capture", "--job", "job.json"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    module, bad = done.stdout.split(" ", 1)
    assert Path(module).parent == dest / "playwright"
    assert bad.strip() == "[]"
    launch = _records(records)[-1]
    assert launch["cli"] == "browser"
    assert launch["call"] == "launch"
    assert launch["argv"] == ["driver.py", "capture", "--job", "job.json"]


def test_goto_gives_the_page_status_and_404_for_an_unknown_path(page: Any) -> None:
    assert page.goto(BASE + "/broken").status == 500
    assert page.goto(BASE + "/nowhere?x=1").status == 404
    assert page.goto(BASE + "/").status == 200


def test_goto_with_an_unreachable_base_raises_connection_refused(
    records_dir: Path,
) -> None:
    _set(records_dir, "browser.reachable", False)
    with sync_api.sync_playwright() as playwright:
        page = playwright.chromium.launch().new_context().new_page()
        with pytest.raises(sync_api.Error, match="net::ERR_CONNECTION_REFUSED at "):
            page.goto(BASE + "/")


def _read(page: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = page.evaluate(capture_page.READ)
    return result


def test_the_page_reader_gives_each_items_blocks(page: Any) -> None:
    assert _read(page) == {
        "lang": "en",
        "blocks": [
            ["Welcome\n  back", "shown", None],
            ["Signed in as ana@example.com", "shown", None],
            ["Email", "shown", None],
            ["Name", "shown", None],
            ["Card 4242 4242 4242 4242", "shown", None],
            ["Card", "shown", None],
        ],
    }


def test_a_field_with_no_value_shows_its_placeholder_and_a_hidden_text_is_hidden(
    records_dir: Path,
) -> None:
    page = _open(records_dir, ("items[2].value", ""), ("items[1].shown", False))

    assert _read(page)["blocks"][1:4] == [
        ["Signed in as ana@example.com", "hidden", None],
        ["Email", "shown", None],
        ["you@example.com", "shown", None],
    ]


def test_screenshot_gives_a_png_and_is_recorded(page: Any, records_dir: Path) -> None:
    assert page.screenshot().startswith(PNG_SIGNATURE)
    assert _records(records_dir)[-1]["call"] == "screenshot"


def test_screenshot_gives_the_png_the_page_state_names(
    records_dir: Path, tmp_path: Path
) -> None:
    own = tmp_path / "own.png"
    own.write_bytes(PNG_SIGNATURE + b"own")
    _set(records_dir, "browser.pages[0].png", str(own))
    with sync_api.sync_playwright() as playwright:
        page = playwright.chromium.launch().new_context().new_page()
        page.goto(BASE + "/")
        assert page.screenshot() == own.read_bytes()


def test_a_missing_page_png_is_a_recorded_playwright_error(
    records_dir: Path, tmp_path: Path
) -> None:
    _set(records_dir, "browser.pages[0].png", str(tmp_path / "gone.png"))
    with sync_api.sync_playwright() as playwright:
        page = playwright.chromium.launch().new_context().new_page()
        page.goto(BASE + "/")
        with pytest.raises(sync_api.Error):
            page.screenshot()
    assert _records(records_dir)[-1]["call"] == "screenshot"


def test_late_items_join_the_page_after_its_first_screenshot(page: Any) -> None:
    assert "Saved for ana@example.com" not in [b[0] for b in _read(page)["blocks"]]
    page.screenshot()
    assert ["Saved for ana@example.com", "shown", None] in _read(page)["blocks"]


def _open(records_dir: Path, *sets: Tuple[str, Any]) -> Any:
    """A page at `/` of the browser state with each `(path, value)` set."""
    state = _state()
    for path, value in sets:
        state = stubstate.set_path(state, f"browser.pages[0].{path}", value)
    assert stubstate.validate(state) == []
    stubstate.write(records_dir / "state.json", state)
    page = sync_api.sync_playwright().chromium.launch().new_context().new_page()
    page.goto(BASE + "/")
    return page


def test_a_split_item_gives_its_parts_as_adjacent_blocks(records_dir: Path) -> None:
    page = _open(records_dir, ("items[1].split", ["Signed in as ana", "@example.com"]))

    assert _read(page)["blocks"][1:3] == [
        ["Signed in as ana", "shown", None],
        ["@example.com", "shown", None],
    ]


def test_an_items_box_comes_with_each_of_its_blocks(records_dir: Path) -> None:
    page = _open(records_dir, ("items[1].box", [4, 8, 120, 20]))

    assert _read(page)["blocks"][1] == [
        "Signed in as ana@example.com",
        "shown",
        [4, 8, 120, 20],
    ]


def test_a_child_frame_has_its_own_blocks_like_playwright(
    records_dir: Path,
) -> None:
    page = _open(records_dir, ("items[1].frame", 1), ("late_items[0].frame", 2))
    main, child = page.frames

    assert "Signed in as ana@example.com" not in [b[0] for b in _read(main)["blocks"]]
    assert _read(child)["blocks"] == [["Signed in as ana@example.com", "shown", None]]
    page.screenshot()
    # the late item's frame is attached after the screenshot; the others stay
    assert page.frames[:2] == [main, child] and len(page.frames) == 3


@pytest.mark.parametrize("abort", [True, False])
def test_a_page_moves_on_after_its_wait_unless_the_route_handler_aborts(
    records_dir: Path, abort: bool
) -> None:
    page = _open(records_dir, ("moves_to", "http://other.example/landing"))
    seen: List[Any] = []

    def handle(route: Any) -> None:
        seen.append((route.request.url, route.request.frame is page.main_frame))
        route.abort() if abort else route.continue_()

    page.route("**/*", handle)
    page.wait_for_timeout(5000)

    assert seen == [("http://other.example/landing", True)]
    assert page.url == (BASE + "/" if abort else "http://other.example/landing")


@pytest.mark.parametrize(
    "headless, cookies",
    [
        (
            False,
            [{"name": "session", "value": "txfake_session", "domain": "localhost"}],
        ),
        (True, []),
    ],
)
def test_cookies_after_the_window_closes(
    records_dir: Path, headless: bool, cookies: List[Dict[str, str]]
) -> None:
    with sync_api.sync_playwright() as playwright:
        context = playwright.chromium.launch(headless=headless).new_context()
        page = context.new_page()
        page.goto(BASE + "/")
        page.wait_for_event("close", timeout=300_000)
        assert context.cookies() == cookies


def test_no_session_file_means_no_cookie(records_dir: Path) -> None:
    (records_dir / "fake-browser.json").unlink()
    with sync_api.sync_playwright() as playwright:
        context = playwright.chromium.launch(headless=False).new_context()
        assert context.cookies() == []


def test_storage_state_gives_the_session_in_memory(records_dir: Path) -> None:
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        context = browser.new_context()
        kept = context.storage_state()
        context.close()
        browser.close()
        browser = playwright.chromium.launch(headless=True)
        browser.new_context(storage_state=kept).close()
    expected = {
        "cookies": [
            {"name": "session", "value": "txfake_session", "domain": "localhost"}
        ],
        "origins": [],
    }
    assert kept == expected


@pytest.mark.parametrize(
    "act, call",
    [
        (lambda pw, page: page.evaluate("() => 1"), "evaluate"),
        (lambda pw, page: page.mouse, "mouse"),
        (lambda pw, page: pw.chromium.launch(channel="chrome"), "launch"),
        (lambda pw, page: pw.chromium.launch(executable_path="/bin/x"), "launch"),
        (lambda pw, page: pw.chromium.launch(args=["--user-data-dir=/x"]), "launch"),
    ],
    ids=[
        "evaluate",
        "attribute",
        "channel",
        "executable",
        "user-data",
    ],
)
def test_unsupported_calls_raise_and_are_recorded(
    records_dir: Path, act: Any, call: str
) -> None:
    with sync_api.sync_playwright() as playwright:
        page = playwright.chromium.launch().new_context().new_page()
        with pytest.raises(sync_api.Error, match="unsupported"):
            act(playwright, page)
    record = _records(records_dir)[-1]
    assert (record["call"], record["unsupported"]) == (call, True)


def test_every_call_is_recorded_in_order(records_dir: Path, tmp_path: Path) -> None:
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(BASE + "/")
        page.evaluate(capture_page.READ)
        page.screenshot()
        context.close()
        browser.close()
    rows = _records(records_dir)
    assert [row["call"] for row in rows] == [
        "sync_playwright",
        "launch",
        "new_context",
        "new_page",
        "goto",
        "evaluate",
        "screenshot",
        "close",
        "close",
    ]
    assert {row["cli"] for row in rows} == {"browser"}
    assert {row["install"] for row in rows} == {False}
    assert [row["write"] for row in rows] == [False, True] + [False] * 7
    assert rows[1]["headless"] is False
