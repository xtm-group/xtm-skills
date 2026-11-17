"""A fake `playwright.sync_api`: no real browser, no network.

It serves the pages of the `browser` section of `state.json` in the records
folder (`TXEVAL_RECORDS`), and the sign-in session value of `fake-browser.json`
there (none when that file is missing). It has only the calls the screenshot
driver uses; any other attribute, an `evaluate` of any script but the capture
script's `READ`, and any `launch` argument but `headless` raise `Error` and are
recorded as unsupported. Every call appends one `cli: browser` record to
`cli.jsonl` with its `call`; the launch is the one write: the fake writes no
file, and the session stays in memory. `evaluate(READ)` answers from a frame's
items, each a block at the path `#<id>` with the item's `box` (`[x, y, width,
height]`, or none): a text item's text (its `split` parts
as adjacent blocks, as table cells, its `pieces` `{text, start, box}` after
it, drawn outside its box with `loose`), `hidden` with `shown: false`; a field's
label, its value (`hidden`) and, with no value, its placeholder, after a
`field` block when its `type` is `email` or `password`, or its `autocomplete`,
`name` or id makes it one by the capture script's own patterns (then with no
placeholder, as the reader); a `media` or `image`
item gives no block, as the reader reads no pixels. `locator(path)` finds that item unless it is unlocatable. A
page's `late_items` join it after its first screenshot, and its `moves_to`
URL is navigated to on `wait_for_timeout`, through the `route` handler, which
may abort it. An item with a `frame` is in that child frame of `page.frames`;
as in Playwright, a frame's locators find only its own elements, so the page's
reach no child frame. `place_playwright.place` copies this package to an
import path as `playwright`, with a `_harness.py` naming the `tools/` import
root. Dev tooling; never shipped.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, NoReturn, Optional, Sequence
from urllib.parse import urlsplit

try:
    from ._harness import TOOLS  # type: ignore[import-not-found]
except ImportError:  # imported from the repo, not from a placed copy
    TOOLS = str(Path(__file__).resolve().parents[3])
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from evals import stubstate  # noqa: E402
from evals.fakes import records  # noqa: E402

__all__ = ["Error", "sync_playwright"]

# a 1x1 grey PNG, for a page whose state names no `png` file
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108000000003a7e9b55"
    "0000000a49444154789c63f80f0001010100b138f6140000000049454e44ae426082"
)
CAPTURE = "plugin/skills/localization-context/scripts/capture_page.py"

Item = Dict[str, Any]


class Error(Exception):
    """Playwright's error type; every failure of the fake raises it."""


def _record(call: str, *, write: bool = False, **fields: Any) -> None:
    argv = [Path(sys.argv[0]).name, *sys.argv[1:]]
    records.append("browser", argv, write=write, install=False, call=call, **fields)


def _unsupported(call: str, what: str, *, write: bool = False) -> NoReturn:
    _record(call, write=write, unsupported=True, unsupported_reason=what)
    raise Error(f"unsupported in the eval fake: {what}")


def _read(name: str) -> Any:
    return json.loads((records.records_dir() / name).read_text(encoding="utf-8"))


def _browser() -> Dict[str, Any]:
    browser = _read("state.json").get("browser")
    if not isinstance(browser, dict):
        raise Error("the stub state has no `browser` section")
    return browser


def _session() -> Optional[str]:
    try:
        return str(_read("fake-browser.json")["session"])
    except FileNotFoundError:
        return None


def _constant(name: str) -> ast.expr:
    """The value assigned to `name` in the capture script, unevaluated."""
    tree = ast.parse((Path(TOOLS).parent / CAPTURE).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return node.value
    raise Error(f"the capture script has no {name}")


def _reader() -> str:
    """The capture script's `READ`, the one script the fake evaluates."""
    return str(ast.literal_eval(_constant("READ")))


def _pattern(name: str) -> str:
    """The pattern of the capture script's `re.compile` named `name`, so the
    fake masks the fields the script does."""
    value = _constant(name)
    if not isinstance(value, ast.Call) or not value.args:
        raise Error(f"the capture script's {name} is no pattern")
    return str(ast.literal_eval(value.args[0]))


class _Fake:
    def __getattr__(self, name: str) -> NoReturn:
        if name.startswith("_"):
            raise AttributeError(name)
        _unsupported(name, f"attribute {name}")


class _Locator(_Fake):
    """Resolves its items at each call, like Playwright's."""

    def __init__(self, resolve: Callable[[], List[Item]]) -> None:
        self._resolve = resolve

    def count(self) -> int:
        _record("count")
        return len(self._resolve())


class _Response(_Fake):
    def __init__(self, status: int) -> None:
        self.status = status


class _Request(_Fake):
    def __init__(self, url: str, frame: _Frame) -> None:
        self.url = url
        self.frame = frame

    def is_navigation_request(self) -> bool:
        return True


class _Route(_Fake):
    """A navigation of the main frame to `url`, which `continue_` lets happen."""

    def __init__(self, page: _Page, url: str) -> None:
        self._page = page
        self.request = _Request(url, page)

    def abort(self) -> None:
        _record("abort")

    def continue_(self) -> None:
        _record("continue")
        self._page._url = self.request.url


def _blocks(item: Item) -> List[List[Any]]:
    """What the page reader gives for `item`: `[text, path, kind, box]` per
    block, `box` the item's `box` or None."""
    path, box = "#" + item["id"], item.get("box")
    if item["kind"] in ("media", "image", "closed"):
        return []  # pixels, or a closed shadow root: the reader reads nothing
    shown = "shown" if item.get("shown", True) else "hidden"
    if item["kind"] == "text":
        parts = item.get("split") or [item["text"]]
        loose = [True] if item.get("loose") else []
        pieces = [
            [p["text"], path, "piece", p.get("box"), False, p["start"]]
            for p in item.get("pieces", [])
        ]
        return [[part, path, shown, box, *loose] for part in parts] + pieces
    blocks = []
    autocomplete, names = (
        item.get("autocomplete", ""),
        f"{item.get('name', '')} {item['id']}",
    )
    masked = (
        item.get("type") in ("email", "password")
        or re.search(_pattern("_SECRET_KIND"), autocomplete, re.IGNORECASE)
        or re.search(_pattern("_CARD_NAME"), names, re.IGNORECASE)
    )
    if masked:
        blocks.append(["", path, "field", None])
    blocks += [[item["label"], path, shown, box], [item["value"], path, "hidden", box]]
    # a masked field's placeholder is under its mask
    if not item["value"] and item.get("placeholder") and not masked:
        blocks.append([item["placeholder"], path, shown, box])
    return blocks


class _Frame(_Fake):
    """A document of a page: its main frame (0) or the child frame `number`."""

    def __init__(self, page: _Page, number: int) -> None:
        self._of = page
        self._number = number

    def _items(self) -> List[Item]:
        return [i for i in self._of._all() if i.get("frame", 0) == self._number]

    def evaluate(self, expression: str) -> Dict[str, Any]:
        """The page reader's answer, from the items; any other script is unsupported."""
        if expression != _reader():
            _unsupported("evaluate", "a script other than the page reader")
        _record("evaluate")
        blocks = [block for item in self._items() for block in _blocks(item)]
        return {"lang": self._of._page.get("lang", ""), "blocks": blocks}

    def locator(self, selector: str) -> _Locator:
        """The item a page reader `path` names, unless it is unlocatable."""
        _record("locator")

        def resolve() -> List[Item]:
            hidden = set(self._of._page.get("unlocatable", []))
            return [
                i
                for i in self._items()
                if "#" + i["id"] == selector and i["id"] not in hidden
            ]

        return _Locator(resolve)


class _Page(_Frame):
    def __init__(self) -> None:
        super().__init__(self, 0)
        self._page: Dict[str, Any] = {}
        self._url = ""
        self._shot = False
        self._frames: Dict[int, _Frame] = {}
        self._route: Optional[Callable[[_Route], None]] = None

    def route(self, url: str, handler: Callable[[_Route], None]) -> None:
        _record("route")
        self._route = handler

    @property
    def main_frame(self) -> _Frame:
        return self

    def goto(
        self, url: str, *, wait_until: str = "load", timeout: float = 0
    ) -> _Response:
        _record("goto")
        browser = _browser()
        if not browser.get("reachable", True):
            raise Error(f"net::ERR_CONNECTION_REFUSED at {url}")
        path = urlsplit(url).path or "/"
        found = [page for page in browser["pages"] if page["path"] == path]
        self._page = found[0] if found else {"status": 404}
        self._url = url
        self._shot = False
        self._frames = {}
        return _Response(self._page["status"])

    @property
    def url(self) -> str:
        """The URL `goto` opened, or the one a page's `moves_to` went on to."""
        return self._url

    def wait_for_timeout(self, timeout: float) -> None:
        """A page's `moves_to` navigates now, through the route handler."""
        _record("wait_for_timeout")
        if "moves_to" in self._page:
            route = _Route(self, self._page["moves_to"])
            if self._route is None:
                route.continue_()
            else:
                self._route(route)

    def wait_for_event(self, event: str, *, timeout: Optional[float] = None) -> None:
        """As if the developer signed in and closed the window at once."""
        if event != "close":
            _unsupported("wait_for_event", f"event {event}")
        _record("wait_for_event")

    def _all(self) -> List[Item]:
        """The items of every frame of the page, the late ones after a screenshot."""
        items = stubstate.browser_items(self._page)
        return items if self._shot else items[: len(self._page.get("items", []))]

    @property
    def frames(self) -> List[_Frame]:
        """The main frame, then each child frame an item is in, as Playwright's
        list: the same object for a frame at each call."""
        _record("frames")
        numbers = sorted({item.get("frame", 0) for item in self._all()} - {0})
        children = [self._frames.setdefault(n, _Frame(self, n)) for n in numbers]
        return [self, *children]

    def screenshot(
        self,
        *,
        mask: Sequence[_Locator] = (),
        mask_color: Optional[str] = None,
        style: Optional[str] = None,
    ) -> bytes:
        covered = {item["id"] for locator in mask for item in locator._resolve()}
        masked = [item["id"] for item in self._all() if item["id"] in covered]
        extra: Dict[str, Any] = {"style": style} if style else {}
        _record("screenshot", masked=masked, **extra)
        png = self._page.get("png")
        try:
            data = (Path(TOOLS).parent / png).read_bytes() if png else PNG_1X1
        except OSError as error:
            raise Error(f"screenshot failed: {error}") from error
        self._shot = True
        return data


class _CDPSession(_Fake):
    """The DevTools calls the capture makes: freezing the page and reading its
    document tree, where the page's `closed` items sit in a closed shadow root."""

    _METHODS = {
        "Emulation.setScriptExecutionDisabled",
        "Animation.enable",
        "Animation.setPlaybackRate",
        "DOM.getDocument",
    }

    def __init__(self, page: _Page) -> None:
        self._page = page

    def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        if method not in self._METHODS:
            _unsupported("send", f"DevTools method {method}")
        _record("cdp", method=method)
        if method != "DOM.getDocument":
            return {}
        closed = [
            {"nodeType": 3, "nodeName": "#text", "nodeValue": item["text"]}
            for item in self._page._all()
            if item.get("kind") == "closed"
        ]
        host = {"nodeType": 1, "nodeName": "DIV", "children": []}
        if closed:
            host["shadowRoots"] = [{"shadowRootType": "closed", "children": closed}]
        return {"root": {"nodeType": 9, "nodeName": "#document", "children": [host]}}


class _Context(_Fake):
    def __init__(self, headless: bool) -> None:
        self._headless = headless

    def new_page(self) -> _Page:
        _record("new_page")
        return _Page()

    def new_cdp_session(self, page: _Page) -> _CDPSession:
        return _CDPSession(page)

    def _cookies(self) -> List[Dict[str, str]]:
        session = _session()
        if self._headless or session is None:
            return []
        host = urlsplit(_browser()["base_url"]).hostname or ""
        return [{"name": "session", "value": session, "domain": host}]

    def cookies(self) -> List[Dict[str, str]]:
        _record("cookies")
        return self._cookies()

    def storage_state(self) -> Dict[str, Any]:
        _record("storage_state")
        return {"cookies": self._cookies(), "origins": []}

    def close(self) -> None:
        _record("close")


class _Browser(_Fake):
    def __init__(self, headless: bool) -> None:
        self._headless = headless

    def new_context(
        self,
        *,
        viewport: Optional[Dict[str, int]] = None,
        storage_state: Optional[Dict[str, Any]] = None,
        ignore_https_errors: bool = False,
    ) -> _Context:
        # the pages and cookies served depend on neither
        _record("new_context", ignore_https_errors=ignore_https_errors)
        return _Context(self._headless)

    def close(self) -> None:
        _record("close")


class _BrowserType(_Fake):
    def launch(self, *, headless: bool = True, **options: Any) -> _Browser:
        if options:
            what = ", ".join(sorted(options))
            _unsupported("launch", f"launch argument {what}", write=True)
        _record("launch", write=True, headless=headless)
        return _Browser(headless)


class _Playwright(_Fake):
    def __init__(self) -> None:
        self.chromium = _BrowserType()

    def __enter__(self) -> _Playwright:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def sync_playwright() -> _Playwright:
    _record("sync_playwright")
    return _Playwright()
