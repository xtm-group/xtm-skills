"""Screenshots of an app's screens, with emails, card numbers and email, password and card fields masked.

`capture_page.py browser` prints where the local browser goes (`env`: below
`$XDG_CACHE_HOME`, else `~/.cache`, or `%LOCALAPPDATA%` on Windows), the
`python` that runs `capture` and whether it is `installed`. `install` puts a
venv with Playwright and its Chromium there and prints the same, or the step
that failed with its last output line. Both run on any Python.

`capture_page.py capture --job <capture-job.json> [--only <screen>]` opens the
job's `base_url` in Playwright's Chromium and saves each screen's viewport as
`screen-<n>.png` in the current folder (`n`: the screen's place in the job).
Each frame of a screen is read with `READ`, one script that changes nothing
in the page: the text blocks it renders (an element's text with its inline
children and CSS-generated content, open shadow roots included), field values,
selected options, list markers and a broken image's alt text. Each element
whose block holds an email (in any script, also one split over up to four
adjacent blocks), and each email, password or card field, is masked by the
screenshot's own masks (a shadow root's match masks its host). A match no
locator finds, or one drawn outside its element's box (a text shadow, a
positioned pseudo-element, overflow) or held by the page's body itself, means
no image (`mask-not-kept`, `unlocatable` or `unmaskable`), and the image is
written only when a read after it finds nothing new to mask.
A navigation of the page to another origin is blocked; a screen that moves or
tries to move there is `error-page`, `off-origin`. A browser error on a screen
skips only that screen, `unreachable`, and a screen URL that is not plainly on
`base_url` is `refused`. When a screen needs login, a visible window opens
first for the developer to sign in and close; its session stays in memory for
the login screens and is never written, and with none they are `needs-login`.
Screen names are made safe and unique (`-2`, `-3` on a repeat). It prints each
screen's name, status, masks by kind, language flag and
texts file (name, size, SHA-256), never a page text, a match, a URL or the
session; on SIGINT or SIGTERM it prints the screens done and removes the one
in progress. `capture-result.json` holds the same per screen, with the image
name, size and SHA-256; an `--only` run replaces its screen's entry and keeps
the others and the supplied images. Each `ok` screen in the source language also gets `texts-<n>.json`:
the blocks of the image that are seen (drawn in the viewport and not clipped,
erased, inked in the background's colour, covered or `aria-hidden`; see `READ`)
and hold no match, with the pieces of a block that holds a link, a control or
several pieces, as a JSON list, and `boxes-<n>.json`: where
each of those texts is in the image, `[x, y, width, height]` or null, kept for
`outputs` and never sent. A screen's image, texts, boxes and match answer
files from an earlier run are removed before it is captured again.

`capture_page.py images --files <p,...> --texts <file>` reads `{"<path>":
["<text>", ...]}` from the texts file (in the current folder, written by the
host's file tool, so no text passes through the shell): the texts each image
shows. It adds each image to `capture-result.json` as a `supplied` screen with
its path below the current folder, size and SHA-256, and, when it shows texts,
a `texts-s<k>.json` for `match_strings`, as a captured screen's; so `outputs`
writes one `upload.json` for captured and supplied screens alike, with the keys
Transifex holds. Names are the file names, made safe and unique as the
capture's (also against the screens already there). It prints each image's
name and texts file. A file outside the folder, a secret file (`.env` and the
like) or a link to one, a missing, empty or repeated file (also one already in
the result), a texts file of another shape, or more images than one upload
takes with those of the result (`MAX_SCREENS`) is an error. Run it after the
capture: a capture without `--only` starts the result over. It needs no
Playwright, and the image format and size are not its checks.

`capture_page.py outputs` reads each screen's `match_strings` answer from
`match-<n>.json`, the output of the screen's texts command (the answer, then
`HTTP <status>`) or a transfer status saved there, and writes `upload.json` as
`images` does, the answer's matched `{resource, key}` as `strings`, each with
the `box` of the text it matched (the answer's `item`) when the screen's boxes
file has one, so Transifex marks the string on the image. It prints per screen
how its match went (`ok`, `none` with no texts file, `missing`, the answer's
error code or `http-<status>`), the counts, how many strings are `marked` and
the ambiguous keys, with the skipped counts. An answer of another shape is an error naming its file.

`find(text)` gives the emails in a text, each as `(match, "email")` in text
order, read with full-width forms folded and format characters dropped.
Importing the script opens no connection and starts no process.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import importlib
import json
import os
import re
import signal
import sys
import threading
import unicodedata
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    NoReturn,
    Optional,
    Protocol,
    Sequence,
    Set,
    Tuple,
)
from urllib.parse import urljoin, urlsplit

sys.path[:0] = [
    str(Path(__file__).resolve().parent),
    str(Path(__file__).resolve().parents[3] / "scripts"),
]

from script_result import fail, ok, parse_options, run  # noqa: E402
from textfile import PathRefused, guard_path  # noqa: E402

# The longest the sign-in window waits for the developer to close it.
LOGIN_WAIT_S = 300
# Time for client-side apps to render after `load`.
WAIT_MS = 5000
# One desktop viewport, when the job names none.
WINDOW = (1280, 800)
# Opaque boxes; Playwright's default mask colour is pink.
MASK_COLOR = "#000000"
# A match masked by its own box grows by this many pixels on each side: a
# glyph's ink can reach past its text box.
MASK_PAD = 2
# Page text is bounded: items per page, characters per item in the texts file.
MAX_PAGE_ITEMS = 2000
ITEM_CUT = 500
# One upload call takes at most 10 images.
MAX_SCREENS = 10
# The server's largest box side, in pixels.
BOX_LIMIT = 10_000
# Names stay under the server's 255 characters.
NAME_CAP = 251
# Hosts whose certificate errors a job may ignore: a dev server's own.
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
PLAYWRIGHT = "1.60.0"
# A grace period for the browser to close after an interrupt.
STOP_S = 5
# The longest one screen may take, so a page that never settles (a script in an
# endless loop, a huge page) is skipped and ten screens fit the host's limit.
SCREEN_LIMIT_S = 45
RESULT = "capture-result.json"
UPLOAD = "upload.json"
# The keys of a `match_strings` answer, and of its `skipped` counts.
ANSWER = {"matched", "not_matched", "ambiguous", "skipped", "over_limit"}
SKIPPED = {"icu", "placeholder_only"}
# Files are hashed in chunks, so a large one is never read whole.
CHUNK = 64 * 1024
# The categories of a browser error, by a marker in Playwright's message; an
# error with none is `navigation-error`.
NAVIGATION_ERRORS = (
    ("ERR_CONNECTION_REFUSED", "connection-refused"),
    ("ERR_CERT_", "untrusted-certificate"),
    ("ERR_NAME_NOT_RESOLVED", "name-not-resolved"),
    ("ERR_INTERNET_DISCONNECTED", "no-network"),
    ("Timeout", "timeout"),
)

# Per frame: `{lang, blocks: [[text, css path, kind, box, loose]]}`, kind `shown`
# (seen in the viewport), `hidden` (rendered but not seen, or a field value),
# `field` (an email, password or card field, masked whole) or `part` (a shown
# piece of the block before it: its own text runs and its inline children, given
# when one of them is a link or a control, so each reads on its own) or `piece`
# (the same for a block of several pieces and no control); a part or piece ends
# with its start in the block's text. Seen: a text
# node with ink (not transparent, not the background's colour, which is unknown
# with no opaque background), not erased (clip-path, a mask, filter opacity(0)),
# with a rect inside the viewport and every box that clips it, and not under
# another element there, a pointer-events:none overlay too unless its z-index is
# lower; a pointer-events:none text (a floating label) is seen when it is
# painted over the element under it. `box` is `[x, y, width, height]` in
# viewport pixels, the block's own text clipped to the viewport and its clipping boxes (the element's box when
# the text is not its own nodes), or null; `loose` is true
# when its text may be drawn outside its element's box (a text shadow, a
# positioned pseudo-element, overflow), where a mask doesn't reach.
# It only reads: no attribute, element, listener or navigation is added.
READ = r"""() => {
  const out = [], W = innerWidth, H = innerHeight;
  const outer = (el) => { while (el.getRootNode().host) el = el.getRootNode().host; return el; };
  const path = (el) => {
    const steps = [];
    for (el = outer(el); el.parentElement && el !== document.body; el = el.parentElement)
      steps.unshift(`*:nth-child(${[...el.parentElement.children].indexOf(el) + 1})`);
    return ['body', ...steps].join(' > ');
  };
  const up = (e) => e.parentElement || e.getRootNode().host;
  const alpha = (color) => {
    const v = /\(([^)]*)\)/.exec(color || '');
    if (!v) return color === 'transparent' ? 0 : 1;
    const parts = v[1].split(/[\s,\/]+/).filter(Boolean);
    return parts.length > 3 ? parseFloat(parts[3]) / (parts[3].endsWith('%') ? 100 : 1) : 1;
  };
  // the box, in viewport pixels, that the content of `e` is drawn within: the
  // viewport and each box that clips it; null when nothing of it can show
  const clips = new Map();
  const clipOf = (e) => {
    if (!e) return [0, 0, W, H];
    if (clips.has(e)) return clips.get(e);
    const s = getComputedStyle(e);
    let box = s.position === 'fixed' ? [0, 0, W, H] : clipOf(up(e));
    const own = e !== document.body && e !== document.documentElement && s.display !== 'contents' &&
      (s.overflowX !== 'visible' || s.overflowY !== 'visible');
    if (box && own) box = cut(box, e.getBoundingClientRect());
    clips.set(e, box);
    return box;
  };
  const cut = (box, q) => {
    const l = Math.max(box[0], q.left), t = Math.max(box[1], q.top);
    const r = Math.min(box[2], q.right), b = Math.min(box[3], q.bottom);
    return r - l > 1 && b - t > 1 ? [l, t, r, b] : null;
  };
  // nothing on `e` or above it erases what it draws
  const kept = new Map();
  const painted = (e) => {
    if (!e) return true;
    if (kept.has(e)) return kept.get(e);
    const s = getComputedStyle(e);
    const erased = s.clipPath !== 'none' || (s.maskImage || 'none') !== 'none' ||
      (s.webkitMaskImage || 'none') !== 'none' || /opacity\(0(\.0*)?%?\)/.test(s.filter) ||
      (/^(absolute|fixed)$/.test(s.position) && s.clip && s.clip !== 'auto') ||
      (e.getAttribute && e.getAttribute('aria-hidden') === 'true');
    const value = !erased && painted(up(e));
    kept.set(e, value);
    return value;
  };
  // text drawn in `e`'s colour is seen: not transparent, not the background's colour
  const grounds = new Map();
  // the colour behind `e`'s content, or null under an image or with no opaque
  // background (the page's own colour scheme sets the canvas: ink counts as seen)
  const ground = (e) => {
    if (!e) return null;
    if (grounds.has(e)) return grounds.get(e);
    const t = getComputedStyle(e);
    const value = t.backgroundImage !== 'none' ? null : alpha(t.backgroundColor) === 1 ? t.backgroundColor : ground(up(e));
    grounds.set(e, value);
    return value;
  };
  const inked = (e) => {
    const s = getComputedStyle(e);
    if (alpha(s.color) === 0 || alpha(s.webkitTextFillColor) === 0) return false;
    return ground(e) !== s.color;
  };
  let covers = null;
  const overlays = () => covers || (covers = [...document.querySelectorAll('*')].filter((e) => {
    const s = getComputedStyle(e);
    return s.pointerEvents === 'none' && e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) &&
      (/^(img|canvas|video|svg|picture|iframe|object)$/.test(e.localName) || alpha(s.backgroundColor) === 1);
  }));
  // the z-index `e` paints with below `top`: that of its outermost positioned
  // element with one, else 0
  const zOf = (e, top) => {
    let z = 0;
    for (; e && e !== top; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.position !== 'static' && s.zIndex !== 'auto') z = parseInt(s.zIndex, 10) || 0;
    }
    return z;
  };
  // the overlay `o` is painted under `own`: a lower z-index below their common box
  const under = (o, own) => {
    let top = o.parentElement;
    while (top && !top.contains(own)) top = top.parentElement;
    return zOf(o, top) < zOf(own, top);
  };
  // `own` is painted over `top`: a higher z-index below their common box, else
  // positioned over not positioned, else later in the page
  const above = (own, top) => {
    if (under(top, own)) return true;
    if (under(own, top)) return false;
    let common = own.parentElement;
    while (common && !common.contains(top)) common = common.parentElement;
    const lifted = (e) => {
      for (; e && e !== common; e = e.parentElement) if (getComputedStyle(e).position !== 'static') return true;
      return false;
    };
    const a = lifted(own), b = lifted(top);
    return a !== b ? a : (top.compareDocumentPosition(own) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
  };
  // what is drawn at the middle of `q` is `el` or holds it
  const onTop = (q, el) => {
    const x = Math.min(Math.max((q[0] + q[2]) / 2, 0), W - 1), y = Math.min(Math.max((q[1] + q[3]) / 2, 0), H - 1);
    const top = document.elementFromPoint(x, y), own = outer(el);
    if (top && !own.contains(top) && !top.contains(own) &&
        !(getComputedStyle(el).pointerEvents === 'none' && above(own, top))) return false;
    // elementFromPoint skips a pointer-events:none element: `el` itself (a
    // floating label over its field), drawn when it is painted over `top`, and
    // an overlay, checked here
    return !overlays().some((o) => {
      const r = o.getBoundingClientRect();
      return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom && !o.contains(own) && !own.contains(o) &&
        !under(o, own);
    });
  };
  const textRects = (n) => {
    const range = document.createRange();
    range.selectNodeContents(n);
    return [...range.getClientRects()];
  };
  // the visible parts of the text `nodes`, else of `el`'s box
  const shownRects = (nodes, el) => {
    if (!(nodes && nodes.length)) {
      const box = clipOf(up(el));
      const q = box && cut(box, el.getBoundingClientRect());
      return q && painted(el) && inked(el) ? [q] : [];
    }
    const rects = [];
    for (const n of nodes) {
      const parent = n.parentElement || el;
      if (!painted(parent) || !inked(parent)) continue;
      const box = clipOf(parent);
      for (const r of box ? textRects(n) : []) {
        const q = cut(box, r);
        if (q) rects.push(q);
      }
    }
    return rects;
  };
  const seen = (el, nodes) => shownRects(nodes, el).some((q) => onTop(q, el));
  const rect = (nodes, el) => {
    let l = Infinity, t = Infinity, r = -Infinity, b = -Infinity;
    for (const q of shownRects(nodes, el)) {
      l = Math.min(l, q[0]); t = Math.min(t, q[1]); r = Math.max(r, q[2]); b = Math.max(b, q[3]);
    }
    const x = Math.floor(Math.max(l, 0)), y = Math.floor(Math.max(t, 0));
    const w = Math.ceil(Math.min(r, W)) - x, h = Math.ceil(Math.min(b, H)) - y;
    return l !== Infinity && w >= 1 && h >= 1 ? [x, y, w, h] : null;
  };
  // the block's text may be drawn outside its element's box, where no mask
  // reaches: a shadow copy, a positioned pseudo-element, overflow
  const loose = (el, nodes) => {
    const e = el.getBoundingClientRect(), style = getComputedStyle(el);
    if (style.textShadow && style.textShadow !== 'none') return true;
    for (const which of ['::before', '::after'])
      if (pseudo(el, which) && /^(absolute|fixed)$/.test(getComputedStyle(el, which).position)) return true;
    for (const n of nodes || []) {
      const range = document.createRange();
      range.selectNodeContents(n);
      for (const q of range.getClientRects())
        if (q.width > 0 && q.height > 0 &&
            (q.left < e.left - 2 || q.right > e.right + 2 || q.top < e.top - 2 || q.bottom > e.bottom + 2)) return true;
    }
    return false;
  };
  const add = (text, el, kind, nodes, parts, split) => {
    if (!text.trim()) return;
    out.push([text, path(el), kind || (seen(el, nodes) ? 'shown' : 'hidden'), rect(nodes, el), loose(el, nodes)]);
    // several pieces are given, so a match is masked by its own piece's box
    // and each piece is matched as a string of its own
    if (split || (parts && parts.length > 1))
      for (const [part, of, at] of parts)
        if (part.trim() && seen(el, of)) out.push([part, path(el), split ? 'part' : 'piece', rect(of, el), false, at]);
  };
  // a link or a control: its text is a string of its own
  const control = (e) => e.localName === 'a' || e.localName === 'button' || e.localName === 'label' ||
    /^(link|button|tab|menuitem)$/.test(e.getAttribute('role') || '');
  const pseudo = (el, which) => {
    const c = getComputedStyle(el, which).content;
    if (!c || c === 'none' || c === 'normal') return '';
    const s = c.replace(/attr\(\s*([^\s)]+)\s*\)/g, (_, a) => JSON.stringify(el.getAttribute(a) || ''));
    return quoted(s);
  };
  const quoted = (s) => [...s.matchAll(/"((?:\\.|[^"\\])*)"/g)].map((m) => m[1].replace(/\\(.)/g, '$1')).join('');
  // a list item's marker: ::marker content, or a string list-style-type
  const marker = (el) => {
    const style = getComputedStyle(el);
    if (!style.display.includes('list-item')) return '';
    return pseudo(el, '::marker') || quoted(style.listStyleType);
  };
  const kids = (n) => {
    const slotted = n.localName === 'slot' ? n.assignedNodes({ flatten: true }) : [];
    return n.shadowRoot ? n.shadowRoot.childNodes : slotted.length ? slotted : n.childNodes;
  };
  const leaf = (el) => {
    const tag = el.localName;
    // an SVG <use> draws a copy of the element it names
    if (tag === 'use') {
      const ref = el.getAttribute('href') || el.getAttribute('xlink:href') || '';
      const target = ref.startsWith('#') ? el.ownerDocument.getElementById(ref.slice(1)) : null;
      if (target) add(target.textContent || '', el);
      return true;
    }
    if (['canvas', 'video'].includes(tag)) return true;
    if (tag === 'img' && el.complete && el.naturalWidth) return true;
    if (tag === 'img') add(el.alt, el);
    else if (tag === 'select')
      add([...(el.multiple || el.size > 1 ? el.options : el.selectedOptions)].map((o) => o.text).join(' '), el);
    else if (tag === 'input' && ['submit', 'button', 'reset'].includes(el.type)) add(el.value, el);
    else if (tag === 'input' || tag === 'textarea') {
      // also a password field shown as text, by its autocomplete, and a card
      // field, by its autocomplete, name or id (as _SECRET_KIND and _CARD_NAME);
      // its placeholder is then under the mask, so no item
      const masked = ['email', 'password'].includes(el.type) || /password|email|(^|\s)cc-/i.test(el.autocomplete || '') ||
          /card.?(num|no(?![a-z]))|(^|\s)card(\s|$)|cc.?(num|no(?![a-z]))|cvc|cvv|csc|security.?code/i.test(`${el.name || ''} ${el.id}`);
      if (masked) out.push(['', path(el), 'field', null, false]);
      if (el.type !== 'password') add(el.value, el, 'hidden');
      if (!el.value && !masked) add(el.placeholder, el);
    } else return tag === 'iframe';
    return true;
  };
  const block = (el) => {
    let text = marker(el) + pseudo(el, '::before'), nodes = [], parts = [], from = text.length, at = 0, split = false;
    // the block's own text run since the last piece, as a piece
    const run = () => {
      if (text.length > from) parts.push([text.slice(from), nodes.slice(at), from]);
      from = text.length;
      at = nodes.length;
    };
    const visit = (node, top) => {
      for (const child of kids(node)) {
        if (child.nodeType === 3) {
          if (getComputedStyle(child.parentElement || node).visibility === 'visible') {
            text += child.data;
            nodes.push(child);
          }
          continue;
        }
        if (child.nodeType !== 1) continue;
        const display = getComputedStyle(child).display;
        if (display !== 'contents' && !child.checkVisibility({ opacityProperty: true })) continue;
        if (child.localName === 'br') {
          if (top) run();
          text += '\n';
          if (top) from = text.length;
        } else if (leaf(child)) continue;
        else if (/^(inline|contents)$/.test(display) && child.localName !== 'svg') {
          if (top) run();
          split = split || (top && control(child));
          text += pseudo(child, '::before');
          visit(child, false);
          text += pseudo(child, '::after');
          if (top) run();
        } else {
          run();
          add(text, el, '', nodes, parts, split);
          text = '';
          nodes = [];
          parts = [];
          from = at = 0;
          split = false;
          block(child);
        }
      }
    };
    visit(el, true);
    run();
    add(text + pseudo(el, '::after'), el, '', nodes, parts, split);
  };
  block(document.documentElement);
  const meta = document.querySelector('meta[http-equiv="content-language" i]');
  return { lang: document.documentElement.lang || (meta && meta.content) || '', blocks: out };
}"""

# Any script's letters and digits, so an IDN or a look-alike domain is found too.
_EMAIL = re.compile(r"(?<![\w.%+-])[\w.%+-]+@(?:[\w-]+\.)+[^\W\d_]{2,}")
# A card number shown as text: 13 to 19 digits, in groups of four split by a
# space or a hyphen, or none (dates, phones and amounts stay).
_CARD = re.compile(r"(?<![\d-])\d{4}(?:[ -]?\d{4}){2}[ -]?\d{1,7}(?!\d)")
# A space next to `@` or a dot, as a `<br>` between the parts leaves; read after
# each space run is one space, so no run is scanned twice.
_SPACES = re.compile(r"\s+")
_JOINS = re.compile(r" ?([@.]) ?")
# A field masked whole, as `READ` finds it: an email or password field by its
# type or autocomplete, a card field by its autocomplete (`cc-*`), name or id.
# `READ` holds the same two patterns, word for word.
_SECRET_KIND = re.compile(r"password|email|(^|\s)cc-", re.IGNORECASE)
_CARD_NAME = re.compile(
    r"card.?(num|no(?![a-z]))|(^|\s)card(\s|$)|cc.?(num|no(?![a-z]))|cvc|cvv|csc|security.?code",
    re.IGNORECASE,
)
# Characters that draw nothing: format, combining and enclosing marks, and the
# Hangul fillers.
_INVISIBLE = {"Cf", "Mn", "Me"}
_FILLERS = {"\u115f", "\u1160", "\u3164", "\uffa0"}
# Blocks read together, so an email split over up to this many elements is found.
MAX_JOINED = 4
# What a browser reads otherwise than `urlsplit` does in a URL: a backslash, a
# control character, a space at either end.
_UNSAFE = re.compile(r"[\\\x00-\x1f\x7f]|^ | $")


def _fold(text: str) -> str:
    """`text` as the email pattern reads it: NFKC (full-width forms as ASCII),
    the characters that draw nothing dropped (a soft hyphen, a zero-width space,
    a variation selector, a filler), each space run one space, and no space
    next to `@` or a dot."""
    folded = unicodedata.normalize("NFKC", text)
    drawn = "".join(
        c
        for c in folded
        if unicodedata.category(c) not in _INVISIBLE and c not in _FILLERS
    )
    return _JOINS.sub(r"\1", _SPACES.sub(" ", drawn))


def _spans(text: str) -> List[Tuple[int, int, str]]:
    """`(start, end, kind)` of each match in the folded `text`, in text order."""
    emails = [(m.start(), m.end(), "email") for m in _EMAIL.finditer(text)]
    cards = [(m.start(), m.end(), "card") for m in _CARD.finditer(text)]
    return sorted(emails + cards)


def find(text: str) -> List[Tuple[str, str]]:
    """The matches in `text` as `(match, kind)`, in text order, read folded."""
    text = _fold(text)
    return [(text[start:end], kind) for start, end, kind in _spans(text)]


def normalize(text: str) -> str:
    """`text` in NFC, each whitespace run (no-break spaces too) one space, trimmed."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def _hits(texts: List[str]) -> Dict[int, str]:
    """Per place in `texts` (a frame's blocks in page order), the kind of a match
    it holds or is part of. Up to `MAX_JOINED` adjacent blocks without a match of
    their own are also read as one text, in page order and, for two, the other
    way round (a layout can show them reversed), so an email split over several
    elements is found."""
    folded = [_fold(text) for text in texts]
    own = {n: spans[0][2] for n, spans in enumerate(map(_spans, folded)) if spans}
    hits = dict(own)
    for size in range(2, MAX_JOINED + 1):
        for n in range(len(folded) - size + 1):
            places = list(range(n, n + size))
            if any(p in own for p in places):
                continue
            orders = [places, places[::-1]] if size == 2 else [places]
            for order in orders:
                starts, joined = [], ""
                for p in order:
                    starts.append(len(joined))
                    joined += folded[p]
                for start, end, kind in _spans(joined):
                    parts = [
                        p
                        for p, at in zip(order, starts)
                        if at < end and start < at + len(folded[p])
                    ]
                    if len(parts) > 1:
                        for p in parts:
                            hits.setdefault(p, kind)
    return hits


def _is_text(text: str) -> bool:
    """Whether `text` holds a letter: digits, punctuation and symbols alone are no text."""
    return any(c != " " and unicodedata.category(c)[0] not in "NPS" for c in text)


# --- capture ------------------------------------------------------------------------


class Locator(Protocol):
    def count(self) -> int: ...


class Frame(Protocol):
    def evaluate(self, expression: str) -> Any: ...
    def locator(self, selector: str) -> Locator: ...


class Page(Protocol):
    # the main frame first; a frame's locators reach no other frame
    @property
    def frames(self) -> Sequence[Frame]: ...
    @property
    def main_frame(self) -> Frame: ...
    def route(self, url: str, handler: Any) -> None: ...
    def goto(self, url: str) -> Any: ...
    @property
    def url(self) -> str: ...
    def wait_for_timeout(self, timeout: float) -> None: ...
    def wait_for_event(self, event: str, *, timeout: float) -> Any: ...
    def screenshot(
        self, *, mask: Sequence[Locator], mask_color: str, style: str = ...
    ) -> bytes: ...


class Look:
    """What a page shows: its declared language, the kind of each element to
    mask by `(frame, css path)`, the seen text items without a match with the
    box of each in the image (`[x, y, width, height]`, or None in a child frame
    or when the reader gives none), whether any seen block holds text, and
    whether a match can't be masked by its element's box."""

    def __init__(self) -> None:
        self.lang: Optional[str] = None
        self.masks: Dict[Tuple[Any, str], str] = {}
        # the elements masked only by the boxes of the pieces holding a match
        self.rects: Dict[Tuple[Any, str], List[List[int]]] = {}
        self.whole: Set[Tuple[Any, str]] = set()
        self.items: List[str] = []
        self.boxes: List[Optional[List[int]]] = []
        self.text = False
        self.unmaskable = False


def _box(value: Any) -> Optional[List[int]]:
    """`value` if it is a box the server takes, else None."""
    if not isinstance(value, list) or len(value) != 4:
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in value):
        return None
    x, y, width, height = value
    if x < 0 or y < 0 or not (1 <= width <= BOX_LIMIT and 1 <= height <= BOX_LIMIT):
        return None
    return value


def _apart(text: str, pieces: List[Any]) -> Optional[Tuple[List[Any], List[Any]]]:
    """The pieces `(text, box, start)` of a block's `text` that hold no part of
    its matches, and the boxes of those that do: a piece holds part of one when
    the text without it reads other matches. None when that can't be told: a
    match is in text no piece gives, or a piece holding one has no box."""
    matches, at = find(text), 0
    free: List[Any] = []
    boxes: List[Any] = []

    def holds(start: int, end: int) -> bool:
        return (
            bool(text[start:end].strip()) and find(text[:start] + text[end:]) != matches
        )

    for piece, box, start in pieces:
        if not isinstance(start, int) or text[start : start + len(piece)] != piece:
            return None
        if start < at or holds(at, start):
            return None
        if not holds(start, start + len(piece)):
            free.append((piece, box))
        elif box is None:
            return None
        else:
            boxes.append(box)
        at = start + len(piece)
    if not matches or not boxes or holds(at, len(text)):
        return None
    return free, boxes


def _look(page: Page) -> Look:
    """What `page` shows, read with `READ` in each of its frames."""
    look = Look()
    for number, frame in enumerate(page.frames):
        read = frame.evaluate(READ)
        if number == 0:
            look.lang = str(read["lang"]).split(",")[0].strip() or None
        # a child frame's boxes are in its own viewport, not the image's
        blocks = [
            (
                normalize(b[0]),
                b[1],
                b[2],
                _box(b[3]) if number == 0 else None,
                b[4] is True,
                b[0],
                b[5],
            )
            for b in (
                (list(block) + [None, False, None])[:6] for block in read["blocks"]
            )
        ]
        texts = [block for block in blocks if block[2] in ("shown", "hidden")]
        hits = _hits([block[0] for block in texts])
        n, kept, apart = -1, False, None
        for at, (text, path, kind, box, loose, raw, _) in enumerate(blocks):
            if kind in ("part", "piece"):
                # a piece of the block before it, an item when that block is, so
                # each string in it can match, or when it holds no part of the
                # block's match
                free = apart is not None and (raw, box) in apart[0]
                if (kept or free) and _is_text(text):
                    if len(look.items) < MAX_PAGE_ITEMS:
                        look.items.append(text)
                        look.boxes.append(box)
                continue
            if kind not in ("shown", "hidden"):
                continue
            n += 1
            seen = kind == "shown" and _is_text(text)
            look.text = look.text or seen
            kept, apart = False, None
            if n in hits:
                look.masks.setdefault((frame, path), hits[n])
                pieces = []
                for row in blocks[at + 1 :]:
                    if row[2] not in ("part", "piece"):
                        break
                    pieces.append((row[5], row[3], row[6]))
                # in a child frame a box isn't the image's: masked whole
                apart = _apart(raw, pieces) if number == 0 else None
                if apart and (frame, path) not in look.whole:
                    look.rects.setdefault((frame, path), []).extend(apart[1])
                else:
                    look.whole.add((frame, path))
                    look.rects.pop((frame, path), None)
                # a mask would leave text drawn outside its box showing, and a
                # mask over the body's box would black out the whole page
                whole = (frame, path) in look.whole
                look.unmaskable = look.unmaskable or loose or whole and path == "body"
            elif seen and len(look.items) < MAX_PAGE_ITEMS:
                look.items.append(text)
                look.boxes.append(box)
                kept = True
        for _, path, kind, *_ in blocks:
            if kind == "field":
                look.masks.setdefault((frame, path), kind)
                look.whole.add((frame, path))
                look.rects.pop((frame, path), None)
    return look


def language_mismatch(declared: Optional[str], source: str) -> bool:
    """Whether `declared` has another primary subtag than `source`; unknown: no."""

    def primary(code: str) -> str:
        return re.split(r"[-_]", code)[0].lower()

    return declared is not None and primary(declared) != primary(source)


def _category(error: Exception) -> str:
    """The category of a browser `error`, by `NAVIGATION_ERRORS`."""
    for marker, category in NAVIGATION_ERRORS:
        if marker in str(error):
            return category
    return "navigation-error"


def _row(status: str, reason: Optional[str] = None) -> Dict[str, Any]:
    return {
        "status": status,
        "reason": reason,
        "masks": 0,
        "masked": {},
        "language_mismatch": False,
        "texts": None,
    }


def _same(url: str, origin: Tuple[str, Optional[str], Optional[int]]) -> bool:
    try:
        return _origin(url) == origin
    except ValueError:
        return False


def _guard(route: Any, page: Page, origin: Any, moved: List[bool]) -> None:
    """Abort a navigation of `page` to another origin, noting it in `moved`."""
    request = route.request
    if (
        request.is_navigation_request()
        and request.frame == page.main_frame
        and not _same(request.url, origin)
    ):
        moved.append(True)
        route.abort()
    else:
        route.continue_()


class _TooSlow(Exception):
    """A screen took longer than `SCREEN_LIMIT_S`."""


@contextlib.contextmanager
def _time_limit(seconds: float, expired: Callable[[], Any]) -> Iterator[None]:
    """Raise `_TooSlow` in the block after `seconds`, where the platform has
    interval timers and this is the main thread. On Windows, which has none,
    call `expired` from a timer thread instead; elsewhere, no limit."""
    if sys.platform == "win32":
        timer = threading.Timer(seconds, expired)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
    elif threading.current_thread() is not threading.main_thread():
        yield
    else:

        def expire(signum: int, frame: Any) -> NoReturn:
            raise _TooSlow()

        previous = signal.signal(signal.SIGALRM, expire)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        try:
            yield
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)


def _style(boxes: List[List[int]]) -> str:
    """CSS painting each box `[x, y, width, height]`, grown by `MASK_PAD`, in
    `MASK_COLOR` over the page, for the screenshot's `style` (applied only while
    it is taken)."""
    pad = MASK_PAD
    layers = ", ".join(
        f"linear-gradient({MASK_COLOR}, {MASK_COLOR}) {x - pad}px {y - pad}px"
        f" / {w + 2 * pad}px {h + 2 * pad}px no-repeat"
        for x, y, w, h in boxes
    )
    return (
        "html::after { content: '' !important; display: block !important;"
        " position: fixed !important; inset: 0 !important;"
        " z-index: 2147483647 !important; pointer-events: none !important;"
        f" background: {layers} !important; }}"
    )


def _freeze(context: Any, page: Any) -> Any:
    """Stop the page's scripts and animations, so the reads and the shot see one
    frame (content that moves between them can't slip past the masks); the
    DevTools session."""
    cdp = context.new_cdp_session(page)
    cdp.send("Emulation.setScriptExecutionDisabled", {"value": True})
    cdp.send("Animation.enable")
    cdp.send("Animation.setPlaybackRate", {"playbackRate": 0})
    return cdp


def _closed_hides(cdp: Any) -> bool:
    """Whether a closed shadow root, which the page reader can't see into, holds
    an email or an email, password or card field."""
    root = cdp.send("DOM.getDocument", {"depth": -1, "pierce": True})["root"]
    texts: List[str] = []
    stack = [(root, False)]
    while stack:
        node, closed = stack.pop()
        if closed and node.get("nodeType") == 3:
            texts.append(str(node.get("nodeValue", "")))
        if closed and node.get("nodeName") in ("INPUT", "TEXTAREA"):
            values = node.get("attributes", [])
            attrs = dict(zip(values[::2], values[1::2]))
            kind = f"{attrs.get('type', '')} {attrs.get('autocomplete', '')}"
            names = f"{attrs.get('name', '')} {attrs.get('id', '')}"
            if _SECRET_KIND.search(kind) or _CARD_NAME.search(names):
                return True
            texts += [attrs.get("value", ""), attrs.get("placeholder", "")]
        for shadow in node.get("shadowRoots", []):
            stack.append((shadow, closed or shadow.get("shadowRootType") == "closed"))
        stack += [(child, closed) for child in node.get("children", [])]
        if "contentDocument" in node:
            stack.append((node["contentDocument"], closed))
    return bool(_hits(texts))


def _screen(
    context: Any, url: str, image: Path, texts: Path, source_language: str
) -> Dict[str, Any]:
    """Open `url` in `context`, then save its masked image: the screen's result row.

    The image is written once the read after the shot finds nothing new to
    mask. An `ok` screen in the source language with a seen item no mask
    pattern matches also gets `texts`, those items as JSON; the row's `texts`
    names the file. A navigation or other browser error raises Playwright's
    `Error`.
    """
    origin = _origin(url)
    moved: List[bool] = []
    slow = False
    try:
        page: Page = context.new_page()
        page.route("**/*", lambda route: _guard(route, page, origin, moved))
        status = page.goto(url).status
        if status >= 400:
            return _row("error-page", f"http-{status}")
        page.wait_for_timeout(WAIT_MS)
        cdp = _freeze(context, page)
        if _closed_hides(cdp):
            return _row("mask-not-kept", "unmaskable")
        look = _look(page)
        whole = [key for key in look.masks if key not in look.rects]
        locators = [frame.locator(path) for frame, path in whole]
        counts = [locator.count() for locator in locators]
        # a redirect to another origin (an outside sign-in page) is not the app
        if moved or not _same(page.url, origin):
            return _row("error-page", "off-origin")
        if 0 in counts:
            return _row("mask-not-kept", "unlocatable")
        if look.unmaskable:
            return _row("mask-not-kept", "unmaskable")
        rects = [box for boxes in look.rects.values() for box in boxes]
        style = {"style": _style(rects)} if rects else {}
        png = page.screenshot(mask=locators, mask_color=MASK_COLOR, **style)
        if moved or not _same(page.url, origin):
            return _row("error-page", "off-origin")
        again = _look(page)
        # a new match, or a match whose boxes moved, isn't under its mask
        if set(again.masks) - set(look.masks) or again.rects != look.rects:
            return _row("mask-not-kept", "unmasked-after")
        row = _row("ok" if look.text else "empty")
        kinds = list(look.masks.values())
        row.update(
            masks=sum(counts) + len(look.rects),
            masked={kind: kinds.count(kind) for kind in sorted(set(kinds))},
            language_mismatch=language_mismatch(look.lang, source_language),
        )
        if row["status"] == "ok":
            image.write_bytes(png)
        if row["status"] == "ok" and not row["language_mismatch"] and look.items:
            items = [item[:ITEM_CUT] for item in look.items]
            data = json.dumps(items, ensure_ascii=False)
            raw = data.encode("utf-8", "replace")
            texts.write_bytes(raw)
            # kept here only, for `outputs`: never sent, never printed
            _boxes_file(texts).write_text(json.dumps(look.boxes), encoding="utf-8")
            row["texts"] = {
                "name": texts.name,
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        return row
    except _TooSlow:
        slow = True  # closing would wait for the page's script
        raise
    finally:
        if not slow:
            context.close()


def _launch(api: Any, playwright: Any, headless: bool) -> Any:
    try:
        return playwright.chromium.launch(headless=headless)
    except api.Error as error:
        if "Executable doesn't exist" in str(error):
            fail("browser-missing")
        fail("browser-launch")


def _sign_in(
    api: Any, playwright: Any, base: str, url: str, options: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """The storage state of a visible window at `url`, once the developer closes it.

    None after `LOGIN_WAIT_S`, on a browser error (a host with no display
    cannot open the window), or with neither a cookie for the host of `base` nor
    local storage for its origin (where an app may keep its token).
    """
    try:
        browser = playwright.chromium.launch(headless=False)
    except api.Error:
        return None
    try:
        context = browser.new_context(**options)
        page: Page = context.new_page()
        page.goto(url)
        page.wait_for_event("close", timeout=LOGIN_WAIT_S * 1000)
        host = urlsplit(base).hostname or ""
        state: Dict[str, Any] = context.storage_state()
        for cookie in state.get("cookies", []):
            domain = str(cookie.get("domain", "")).lstrip(".").lower()
            if host == domain or host.endswith("." + domain):
                return state
        for stored in state.get("origins", []):
            if stored.get("localStorage") and _same(
                str(stored.get("origin")), _origin(base)
            ):
                return state
        return None
    except api.Error:
        return None
    finally:
        browser.close()


def _origin(url: str) -> Tuple[str, Optional[str], Optional[int]]:
    """The scheme, host and port of `url`, a default port as none (a browser
    drops it from the URLs it requests); ValueError when it has no valid port."""
    parts = urlsplit(url)
    default = {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, parts.hostname, None if parts.port == default else parts.port


def _plain(url: str) -> bool:
    """Whether `url` reads the same to this check and to a browser (which reads
    `\\` as `/` and drops tabs): nothing `_UNSAFE` finds, no user name, an http
    or https scheme."""
    parts = urlsplit(url)
    return (
        not _UNSAFE.search(url)
        and parts.scheme in ("http", "https")
        and "@" not in parts.netloc
    )


def _names(names: List[str]) -> List[str]:
    """Each name made safe for commands and the server: in NFKC, any character
    but a letter or mark (of any script), a digit, `.`, `_` or `-` as `-`, no
    `.`, `_` or `-` at either end, at most `NAME_CAP` characters, and unique
    (also ignoring case) with `-2`, `-3` on a repeat."""
    safe: List[str] = []
    for name in names:
        kept = (
            c if unicodedata.category(c)[0] in "LMN" or c in "._-" else "-"
            for c in unicodedata.normalize("NFKC", name)
        )
        base = "".join(kept).strip("._-") or "screen"
        base = base[:NAME_CAP]
        name, n = base, 1
        while name.casefold() in (s.casefold() for s in safe):
            n += 1
            name = f"{base[: NAME_CAP - len(str(n)) - 1]}-{n}"
        safe.append(name)
    return safe


def _job(path: str) -> Dict[str, Any]:
    """The capture job at `path`; a bad or unknown field fails naming it.

    Each screen gets a safe, unique `name` and its full `url`, or None when it
    is not plainly on `base_url`'s scheme, host and port.
    """
    try:
        job = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        fail("cannot read the job", field="--job")
    if not isinstance(job, dict):
        fail("bad input", field="--job")
    known = {
        "base_url",
        "viewport",
        "screens",
        "source_language",
        "ignore_https_errors",
    }
    for key in sorted(set(job) - known):
        fail("unknown field", field=key)
    base = job.get("base_url")
    try:
        origin = _origin(base) if isinstance(base, str) and _plain(base) else None
    except ValueError:
        origin = None
    if origin is None:
        fail("bad input", field="base_url")
    insecure = job.setdefault("ignore_https_errors", False)
    if not isinstance(insecure, bool) or (insecure and origin[1] not in LOCAL_HOSTS):
        fail("bad input", field="ignore_https_errors")
    viewport = job.setdefault("viewport", list(WINDOW))
    if not (
        isinstance(viewport, list)
        and len(viewport) == 2
        and all(_is_count(v) and v > 0 for v in viewport)
    ):
        fail("bad input", field="viewport")
    screens = job.get("screens")
    if not isinstance(screens, list) or not screens:
        fail("bad input", field="screens")
    if len(screens) > MAX_SCREENS:
        fail("too many screens", field="screens", most=MAX_SCREENS)
    for i, screen in enumerate(screens):
        for key, kind in (("name", str), ("url", str), ("login", bool)):
            if not isinstance(screen, dict) or not isinstance(screen.get(key), kind):
                fail("bad input", field=f"screens[{i}].{key}")
        for key in sorted(set(screen) - {"name", "url", "login"}):
            fail("unknown field", field=f"screens[{i}].{key}")
    for screen, name in zip(screens, _names([s["name"] for s in screens])):
        url = urljoin(base, screen["url"])
        plain = not _UNSAFE.search(screen["url"]) and _plain(url)
        screen.update(name=name, url=url if plain and _same(url, origin) else None)
    if not isinstance(job.get("source_language"), str) or not job["source_language"]:
        fail("bad input", field="source_language")
    return job


def _read_result() -> Dict[str, Dict[str, Any]]:
    """The rows of `capture-result.json` by screen name; a bad file fails naming it."""
    try:
        saved = json.loads(Path(RESULT).read_text(encoding="utf-8"))
        return {row["name"]: row for row in saved["screens"]}
    except (OSError, ValueError, KeyError, TypeError):
        fail("cannot read the result file", field=RESULT)


def _write_result(
    rows: List[Dict[str, Any]], names: List[str], only: Optional[str]
) -> None:
    """Write `capture-result.json`: `rows` by screen name; an `only` run keeps the
    rest, the supplied images too."""
    kept = _read_result() if only is not None and Path(RESULT).exists() else {}
    kept.update((row["name"], row) for row in rows)
    screens = [kept[name] for name in names if name in kept]
    screens += [row for row in kept.values() if row.get("supplied")]
    Path(RESULT).write_text(
        json.dumps({"screens": screens}, indent=1), encoding="utf-8"
    )


def _on_stop(
    done: List[str],
    current: List[Path],
    saved: List[Dict[str, Any]],
    names: List[str],
    only: Optional[str],
) -> Any:
    """A signal handler: remove the files of the screen in progress, keep the
    screens done in `capture-result.json`, print them and exit; a browser that
    doesn't close in `STOP_S` ends the process."""

    def stop(signum: int, frame: Any) -> NoReturn:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, signal.SIG_DFL)
        for file in current:
            file.unlink(missing_ok=True)
        if saved:
            _write_result(saved, names, only)
        timer = threading.Timer(STOP_S, os._exit, (1,))
        timer.daemon = True
        timer.start()
        fail("interrupted", done=done)

    return stop


def capture(job_path: str, only: Optional[str]) -> Dict[str, Any]:
    """Capture the job's screens (or the one named `only`); the printed summary."""
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_env()[0] / "ms-playwright")
    try:
        api: Any = importlib.import_module("playwright.sync_api")
    except ImportError:
        fail("Playwright is not installed in this environment")
    job = _job(job_path)
    screens = [
        (number, screen)
        for number, screen in enumerate(job["screens"], 1)
        if only in (None, screen["name"])
    ]
    if not screens:
        fail("no such screen", field="--only")
    done: List[str] = []
    current: List[Path] = []
    saved: List[Dict[str, Any]] = []
    names = [screen["name"] for screen in job["screens"]]
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    for sig in previous:
        signal.signal(sig, _on_stop(done, current, saved, names, only))
    try:
        return _capture(api, job, screens, done, current, saved, only)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler if handler is not None else signal.SIG_DFL)


def _capture(
    api: Any,
    job: Dict[str, Any],
    screens: List[Tuple[int, Dict[str, Any]]],
    done: List[str],
    current: List[Path],
    saved: List[Dict[str, Any]],
    only: Optional[str],
) -> Dict[str, Any]:
    """Capture `screens`, naming each one in `done`, the files of the one in
    progress in `current` and each result row in `saved`; the printed summary."""
    base, source = job["base_url"], job["source_language"]
    width, height = job["viewport"]
    options = {"ignore_https_errors": True} if job["ignore_https_errors"] else {}
    results: List[Dict[str, Any]] = []
    with api.sync_playwright() as playwright:
        browser = _launch(api, playwright, headless=True)
        try:
            context = browser.new_context(
                viewport={"width": width, "height": height}, **options
            )
            try:
                context.new_page().goto(base)
            except api.Error as error:
                return {"base": "unreachable", "reason": _category(error)}
            context.close()
            login = [s["url"] for _, s in screens if s["login"] and s["url"]]
            state = None
            if login:
                state = _sign_in(api, playwright, base, login[0], options)
            for number, screen in screens:
                image = Path(f"screen-{number}.png")
                texts = Path(f"texts-{number}.json")
                current[:] = [image, texts, _boxes_file(texts), _match_file(texts)]
                # an earlier run's files go, so a screen no longer ok keeps none
                for file in current:
                    file.unlink(missing_ok=True)
                row = _row("needs-login")
                if screen["url"] is None:
                    row = _row("refused", "not-on-base-url")
                elif state is not None or not screen["login"]:
                    try:
                        context = browser.new_context(
                            viewport={"width": width, "height": height},
                            storage_state=state if screen["login"] else None,
                            **options,
                        )
                        expired = functools.partial(
                            _end_from_timer,
                            screen["name"],
                            current,
                            job,
                            screens,
                            results,
                            saved,
                            only,
                            state,
                        )
                        with _time_limit(SCREEN_LIMIT_S, expired):
                            row = _screen(context, screen["url"], image, texts, source)
                    except _TooSlow:
                        for file in current:
                            file.unlink(missing_ok=True)
                        row = _row("unreachable", "too-slow")
                    except api.Error as error:
                        for file in current:
                            file.unlink(missing_ok=True)
                        row = _row("unreachable", _category(error))
                results.append({"name": screen["name"], **row})
                kept: Dict[str, Any] = {"image": None, "bytes": None, "sha256": None}
                if row["status"] == "ok":
                    size, sha256 = _hash(image)
                    kept = {"image": image.name, "bytes": size, "sha256": sha256}
                saved.append({**results[-1], **kept})
                done.append(screen["name"])
                current.clear()
                if row["reason"] == "too-slow":
                    _stop_after_slow(job, screens, results, saved, only, state)
        finally:
            browser.close()
    _write_result(saved, [screen["name"] for screen in job["screens"]], only)
    return {"base": "ok", "signed_in": state is not None, "screens": results}


def _stop_after_slow(
    job: Dict[str, Any],
    screens: List[Tuple[int, Dict[str, Any]]],
    results: List[Dict[str, Any]],
    saved: List[Dict[str, Any]],
    only: Optional[str],
    state: Any,
) -> NoReturn:
    """End the run after a screen that took too long: its page may still be
    running a script, which no browser call can stop, so nothing else is asked of
    the browser. The screens after it are `not-captured`; the result is kept and
    printed, and a browser that doesn't close in `STOP_S` ends the process."""
    names = {row["name"] for row in results}
    for _, screen in screens:
        if screen["name"] not in names:
            row = {"name": screen["name"], **_row("unreachable", "not-captured")}
            results.append(row)
            saved.append({**row, "image": None, "bytes": None, "sha256": None})
    _write_result(saved, [screen["name"] for screen in job["screens"]], only)
    timer = threading.Timer(STOP_S, os._exit, (0,))
    timer.daemon = True
    timer.start()
    ok({"base": "ok", "signed_in": state is not None, "screens": results})


def _end_from_timer(
    name: str,
    current: List[Path],
    job: Dict[str, Any],
    screens: List[Tuple[int, Dict[str, Any]]],
    results: List[Dict[str, Any]],
    saved: List[Dict[str, Any]],
    only: Optional[str],
    state: Any,
) -> NoReturn:
    """On Windows, the time limit's timer thread: the screen `name` is too-slow
    and the run ends as `_stop_after_slow` ends it, from this thread, while the
    page still blocks the main one."""
    for file in current:
        file.unlink(missing_ok=True)
    results.append({"name": name, **_row("unreachable", "too-slow")})
    saved.append({**results[-1], "image": None, "bytes": None, "sha256": None})
    try:
        _stop_after_slow(job, screens, results, saved, only, state)
    finally:
        os._exit(0)  # a thread's exit would leave the main one blocked


# --- the local browser --------------------------------------------------------------


def _env() -> Tuple[Path, Path]:
    """The local browser's folder and the Python of its venv."""
    if os.name == "nt":
        cache = os.environ.get("LOCALAPPDATA", "")
    else:
        cache = os.environ.get("XDG_CACHE_HOME", "")
        if not os.path.isabs(cache):
            cache = str(Path.home() / ".cache")
    if not os.path.isabs(cache):
        fail("no cache folder", field="LOCALAPPDATA")
    env = Path(cache) / "transifex-skills" / "browser"
    python = env / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return env, python


def browser() -> Dict[str, Any]:
    """Where the local browser goes, and whether it is installed there."""
    env, python = _env()
    sites = [
        *env.glob("venv/lib/*/site-packages"),
        env / "venv" / "Lib" / "site-packages",
    ]
    installed = (
        python.is_file()
        and any(
            (site / f"playwright-{PLAYWRIGHT}.dist-info").is_dir() for site in sites
        )
        and any((env / "ms-playwright").glob("chromium-*"))
    )
    return {"env": str(env), "python": str(python), "installed": installed}


def install() -> Dict[str, Any]:
    """Install Playwright and its Chromium into the local browser's folder."""
    import subprocess  # here only: importing the script starts no process

    env, python = _env()
    steps = (
        ("venv", [sys.executable, "-m", "venv", str(env / "venv")]),
        (
            "playwright",
            [str(python), "-m", "pip", "install", "--disable-pip-version-check"]
            + [f"playwright=={PLAYWRIGHT}"],
        ),
        ("chromium", [str(python), "-m", "playwright", "install", "chromium"]),
    )
    variables = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(env / "ms-playwright")}
    for step, command in steps:
        try:
            done = subprocess.run(
                command, capture_output=True, text=True, errors="replace", env=variables
            )
        except OSError:
            fail("install failed", step=step)
        if done.returncode:
            lines = (done.stderr.strip() or done.stdout.strip()).splitlines()
            fail("install failed", step=step, detail=lines[-1][:200] if lines else "")
    return browser()


# --- images -------------------------------------------------------------------------


def _supplied(name: str, paths: List[str]) -> Dict[str, List[str]]:
    """The texts each file in `paths` shows, from the JSON object in the texts
    file `name` (a BOM allowed); a bad field fails naming it."""
    try:
        file = guard_path(Path.cwd().resolve(), name, written=False)
    except PathRefused as error:
        fail("path refused", path=name, reason=error.code)
    try:
        supplied = json.loads(file.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        fail("bad input", field="--texts")
    if not isinstance(supplied, dict):
        fail("bad input", field="--texts")
    for path in paths + list(supplied):
        if path not in paths or path not in supplied:
            fail("bad input", field=f"--texts[{json.dumps(path)}]")
    for path, texts in supplied.items():
        field = f"--texts[{json.dumps(path)}]"
        if not isinstance(texts, list) or len(texts) > MAX_PAGE_ITEMS:
            fail("bad input", field=field)
        for i, text in enumerate(texts):
            if not isinstance(text, str) or len(text) > ITEM_CUT:
                fail("bad input", field=f"{field}[{i}]")
    return supplied


def _hash(file: Path) -> Tuple[int, str]:
    """The size and SHA-256 of `file`, read in chunks."""
    digest = hashlib.sha256()
    size = 0
    with file.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def _write_upload(rows: List[Dict[str, Any]]) -> None:
    """Write `upload.json`, the `images` argument of `upload_screenshot`."""
    Path(UPLOAD).write_text(json.dumps(rows, indent=1), encoding="utf-8")


def images(paths: List[str], texts_file: str) -> Dict[str, Any]:
    """Add the image `paths` to `capture-result.json` as supplied screens, each
    with a texts file of the texts it shows; the names and texts files."""
    supplied = _supplied(texts_file, paths)
    root = Path.cwd().resolve()
    saved = _read_result() if Path(RESULT).exists() else {}
    taken = {row.get("image") for row in saved.values()}
    # one upload call takes every image of the result
    if len(taken - {None}) + len(paths) > MAX_SCREENS:
        fail("too many screens", most=MAX_SCREENS)
    numbers = sum(bool(row.get("supplied")) for row in saved.values())
    names = _names(list(saved) + [Path(path).name for path in paths])[len(saved) :]
    seen: Set[Tuple[int, int]] = set()
    files = []
    for path in paths:
        try:
            file = guard_path(root, path, written=False).resolve()
        except PathRefused as error:
            fail("path refused", path=path, reason=error.code)
        if not file.exists():
            fail("no such file", path=path)
        if not file.is_file():
            fail("not a file", path=path)
        stat = file.stat()
        image = file.relative_to(root).as_posix()
        if (stat.st_dev, stat.st_ino) in seen or image in taken:
            fail("duplicate file", path=path)
        seen.add((stat.st_dev, stat.st_ino))
        size, sha256 = _hash(file)
        if not size:
            fail("empty file", path=path)
        files.append((image, size, sha256))
    rows = []
    for path, name, (image, size, sha256) in zip(paths, names, files):
        texts = None
        if supplied[path]:
            numbers += 1
            data = json.dumps(supplied[path], ensure_ascii=False).encode("utf-8")
            texts_path = Path(f"texts-s{numbers}.json")
            texts_path.write_bytes(data)
            # an earlier run's answer for another image is never read for this one
            _match_file(texts_path).unlink(missing_ok=True)
            texts = {
                "name": texts_path.name,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        row = {"name": name, "status": "ok", "supplied": True, "texts": texts}
        rows.append({**row, "image": image, "bytes": size, "sha256": sha256})
    Path(RESULT).write_text(
        json.dumps({"screens": [*saved.values(), *rows]}, indent=1), encoding="utf-8"
    )
    return {"screens": [{"name": r["name"], "texts": r["texts"]} for r in rows]}


# --- outputs ------------------------------------------------------------------------


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _answer(value: Any, field: str) -> Dict[str, Any]:
    """`value` if it is a `match_strings` answer; a bad field fails naming it."""
    # a field the server may add later is not read, so it is no error
    if not isinstance(value, dict) or ANSWER - set(value):
        fail("bad input", field=field)
    for key in ("matched", "ambiguous"):
        if not isinstance(value[key], list):
            fail("bad input", field=f"{field}.{key}")
        for i, item in enumerate(value[key]):
            if not isinstance(item, dict):
                fail("bad input", field=f"{field}.{key}[{i}]")
            for name in ("resource", "key"):
                if not isinstance(item.get(name), str) or not item[name]:
                    fail("bad input", field=f"{field}.{key}[{i}].{name}")
    for key in ("not_matched", "over_limit"):
        if not _is_count(value[key]):
            fail("bad input", field=f"{field}.{key}")
    skipped = value["skipped"]
    if not isinstance(skipped, dict) or SKIPPED - set(skipped):
        fail("bad input", field=f"{field}.skipped")
    for key in SKIPPED:
        if not _is_count(skipped[key]):
            fail("bad input", field=f"{field}.skipped.{key}")
    return {**value, "skipped": {key: skipped[key] for key in sorted(SKIPPED)}}


def _match(texts: Optional[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], str]:
    """A screen's `match_strings` answer, read from the `match-<n>.json` of its
    texts file, and how its match went."""
    if not texts:
        return None, "none"
    name = _match_file(Path(str(texts["name"]))).name
    try:
        lines = Path(name).read_text(encoding="utf-8-sig").strip().splitlines()
    except UnicodeDecodeError:
        return None, "bad-answer"
    except OSError:
        return None, "missing"
    found = re.fullmatch(r"HTTP ([0-9]{3})", lines[-1].strip()) if lines else None
    status = found.group(1) if found else None
    try:
        value = json.loads("\n".join(lines[:-1] if found else lines))
    except ValueError:
        value = None
    files = value.get("files") if isinstance(value, dict) else None
    if isinstance(files, list) and len(files) == 1 and isinstance(files[0], dict):
        value = files[0]  # get_transfer_status's answer, written as it gives it
    if isinstance(value, dict) and "match" in value and status in (None, "200"):
        return _answer(value["match"], f"{name}.match"), "ok"
    error = value.get("error") if isinstance(value, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    if isinstance(code, str) and code:
        return None, code[:40]
    return None, f"http-{status}" if status else "bad-answer"


def _keys(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """`items` as `{resource, key}`: the context is left out."""
    return [{"resource": i["resource"], "key": i["key"]} for i in items]


def _boxes_file(texts: Path) -> Path:
    """The file of the boxes of the items in `texts` (`texts-<n>.json`)."""
    return texts.with_name("boxes-" + texts.name.split("-", 1)[-1])


def _match_file(texts: Path) -> Path:
    """The file of the `match_strings` answer for `texts` (`texts-<n>.json`)."""
    return texts.with_name("match-" + texts.name.split("-", 1)[-1])


def _read_boxes(texts: Dict[str, Any]) -> List[Any]:
    """The boxes saved beside a screen's texts file; none when it can't be read."""
    try:
        value = json.loads(_boxes_file(Path(str(texts["name"]))).read_text("utf-8"))
    except (OSError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _marked(items: List[Dict[str, Any]], boxes: List[Any]) -> List[Dict[str, Any]]:
    """`items` as `{resource, key}`, each with the `box` of the text it matched
    when there is one."""
    strings: List[Dict[str, Any]] = []
    for item in items:
        string: Dict[str, Any] = {"resource": item["resource"], "key": item["key"]}
        at = item.get("item")
        if (
            isinstance(at, int)
            and _is_count(at)
            and at < len(boxes)
            and _box(boxes[at])
        ):
            x, y, width, height = boxes[at]
            string["box"] = {"x": x, "y": y, "width": width, "height": height}
        strings.append(string)
    return strings


def outputs() -> Dict[str, Any]:
    """Write `upload.json` for the images of `capture-result.json` from the
    answers in the `match-<n>.json` files."""
    rows: List[Dict[str, Any]] = []
    screens = []
    unmatchable = None
    for name, row in _read_result().items():
        if not row.get("image"):
            continue
        try:
            image = {k: row[k] for k in ("image", "bytes", "sha256")}
            answer, how = _match(row["texts"])
        except (KeyError, TypeError):
            fail("cannot read the result file", field=RESULT)
        if any(r["path"] == image["image"] for r in rows):
            fail("cannot read the result file", field=RESULT)
        unmatchable = unmatchable or (answer and answer["skipped"])
        strings = (
            _marked(answer["matched"], _read_boxes(row["texts"])) if answer else []
        )
        rows.append(
            {
                "path": image["image"],
                "name": name,
                "bytes": image["bytes"],
                "sha256": image["sha256"],
                "strings": strings,
            }
        )
        screens.append(
            {
                "name": name,
                "match": how,
                "to_map": len(strings),
                "marked": sum("box" in string for string in strings),
                "not_matched": answer and answer["not_matched"],
                "ambiguous": answer and _keys(answer["ambiguous"]),
                "over_limit": answer and answer["over_limit"],
            }
        )
    _write_upload(rows)
    return {"screens": screens, "unmatchable": unmatchable}


def main() -> None:
    args = sys.argv[1:]
    if args == ["browser"]:
        ok(browser())
    if args == ["install"]:
        ok(install())
    if args[:1] == ["capture"]:
        options = parse_options(args[1:], ("--job", "--only"))
        if "--job" not in options:
            fail("usage")
        ok(capture(options["--job"], options.get("--only")), overflow_dir=".")
    if args[:1] == ["images"]:
        options = parse_options(args[1:], ("--files", "--texts"))
        if "--files" not in options or "--texts" not in options:
            fail("usage")
        ok(images(options["--files"].split(","), options["--texts"]), overflow_dir=".")
    if args == ["outputs"]:
        result = outputs()
        ok(result, counts={"screens": len(result["screens"])}, overflow_dir=".")
    fail("usage")


if __name__ == "__main__":
    run(main)
