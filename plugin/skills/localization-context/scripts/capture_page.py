"""Screenshots of an app's screens, as shown.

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
children and CSS-generated content, open shadow roots included), placeholders,
selected options, list markers and a broken image's alt text.
A navigation of the page to another origin is blocked; a screen that moves or
tries to move there is `error-page`, `off-origin`. A browser error on a screen
skips only that screen, `unreachable`, and a screen URL that is not plainly on
`base_url` is `refused`. When a screen needs login, a visible window opens
first for the developer to sign in and close; its session stays in memory for
the login screens and is never written, and with none they are `needs-login`.
Screen names are made safe and unique (`-2`, `-3` on a repeat). It prints each
screen's name, status, language flag and
texts file (name, size, SHA-256), never a page text, a URL or the
session; on SIGINT or SIGTERM it prints the screens done and removes the one
in progress. `capture-result.json` holds the same per screen, with the image
name, size and SHA-256; an `--only` run replaces its screen's entry and keeps
the others and the supplied images. Each `ok` screen in the source language
also gets `texts-<n>.json`: the blocks of the image that are seen (drawn in the
viewport and not clipped, erased, inked in the background's colour, covered or
`aria-hidden`; see `READ`) with the pieces of a block that holds several, and
the hidden text of each seen control (its `title`, `aria-label`,
`aria-description` or an `aria-describedby` text the page doesn't show: a
tooltip or a label), as a JSON list, and `boxes-<n>.json`: where each of those
texts is in the image, `[x, y, width, height]` or null, a hidden text's as
`{"control": <its control's box>}`, kept for `outputs` and never sent. A
screen's image, texts, boxes and match answer files from an earlier run are
removed before it is captured again.

`capture_page.py images --files <p,...> --texts <file>` reads `{"<path>":
["<text>", ...]}` from the texts file (in the current folder, written by the
host's file tool, so no text passes through the shell): the texts each image
shows, `{"hidden": "<text>"}` for one it doesn't (a tooltip), which its
`boxes-s<k>.json` flags so `outputs` lists its key. It adds each image to
`capture-result.json` as a `supplied` screen with its path below the current
folder, size and SHA-256, and, when it shows texts, a `texts-s<k>.json` for
`match_strings`, as a captured screen's; so `outputs` writes one `upload.json`
for captured and supplied screens alike, with the keys Transifex holds. Names
are the file names, made safe and unique as the capture's (also against the
screens already there). It prints each image's name and texts file. A file
outside the folder, a secret file (`.env` and the like) or a link to one, a
missing, empty or repeated file (also one already in the result), a texts file
of another shape, or more images than one upload takes with those of the result
(`MAX_SCREENS`) is an error. Run it after the capture: a capture without
`--only` starts the result over. It needs no Playwright, and the image format
and size are not its checks.

`capture_page.py outputs` reads each screen's `match_strings` answer from
`match-<n>.json`, the output of the screen's texts command (the answer, then
`HTTP <status>`) or a transfer status saved there, and writes `upload.json` as
`images` does, the answer's matched `{resource, key}` as `strings`, each with
the `box` of the text it matched (the answer's `item`) when the screen's boxes
file has one, so Transifex marks the string on the image (a hidden text on its
control). It prints per screen how its match went (`ok`, `none` with no texts
file, `missing`, the answer's error code or `http-<status>`), the counts, how
many strings are `marked` and how many have none (`unmarked`), the keys
matched to hidden text (`hidden`, each with `marked`: whether its control has a
box) and the ambiguous keys, with the skipped counts. An answer of another shape is an error
naming its file.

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
    Union,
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
# Page text is bounded: items per page, characters per item in the texts file.
MAX_PAGE_ITEMS = 2000
# the most pieces one block sends beside its own text
MAX_BLOCK_PIECES = 50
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

# Per frame: `{lang, blocks: [[text, kind, box]]}`, kind `shown` (seen in the
# viewport), `hidden` (rendered but not seen, or a hidden placeholder), `part`
# (a shown piece of the block before it: its own text runs and its inline
# children, given when the block holds several, so each reads on its own) or
# `trigger` (a seen control's hidden text, with the control's box). Seen: a text
# node with ink (not transparent, not the background's colour, which is unknown
# with no opaque background), not erased (clip-path, a mask, filter opacity(0)),
# with a rect inside the viewport and every box that clips it, and not under
# another element there, a pointer-events:none overlay too unless its z-index is
# lower; a pointer-events:none text (a floating label) is seen when it is
# painted over the element under it. `box` is `[x, y, width, height]` in viewport pixels, the block's
# own text clipped to the viewport and its clipping boxes (the element's box when
# the text is not its own nodes), or null.
# It only reads: no attribute, element, listener or navigation is added.
READ = r"""() => {
  const out = [], W = innerWidth, H = innerHeight;
  const outer = (el) => { while (el.getRootNode().host) el = el.getRootNode().host; return el; };
  const up = (e) => e.parentElement || e.getRootNode().host;
  const alpha = (color) => {
    const v = /\(([^)]*)\)/.exec(color || '');
    if (!v) return color === 'transparent' ? 0 : 1;
    const parts = v[1].split(/[\s,\/]+/).filter(Boolean).slice(color.startsWith('color(') ? 1 : 0);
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
  // positioned over not positioned, else later in the page. shortcut: a field
  // painted over by transform, opacity or isolation (not position) counts as
  // not covering, so its label is still sent; upgrade by checking the field is opaque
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
  // the field a label labels, also when `el` is inside the <label>
  const field = (el) => (el.closest('label') || el).control;
  // what is drawn at the middle of `q` is `el` or holds it
  const onTop = (q, el) => {
    const x = Math.min(Math.max((q[0] + q[2]) / 2, 0), W - 1), y = Math.min(Math.max((q[1] + q[3]) / 2, 0), H - 1);
    const top = document.elementFromPoint(x, y), own = outer(el);
    if (top && !own.contains(top) && !top.contains(own) &&
        !(getComputedStyle(el).pointerEvents === 'none' && top === field(el) && above(own, top))) return false;
    // elementFromPoint skips a pointer-events:none element: `el` itself (a
    // floating label), drawn when it is painted over its own field `top` (any
    // other element on top is taken to cover it), and an overlay, checked here
    return !overlays().some((o) => {
      const r = o.getBoundingClientRect();
      return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom && !o.contains(own) && !own.contains(o) &&
        !under(o, own) && !(o === field(el) && above(own, o));
    });
  };
  const textRects = (n) => {
    const range = document.createRange();
    range.selectNodeContents(n);
    return [...range.getClientRects()];
  };
  // `el`'s box inside the box that clips it, or null
  const within = (el) => {
    const box = clipOf(up(el));
    return box && cut(box, el.getBoundingClientRect());
  };
  // the visible parts of the text `nodes`, else of `el`'s box
  const shownRects = (nodes, el) => {
    if (!(nodes && nodes.length)) {
      const q = within(el);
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
  const toBox = (rects) => {
    let l = Infinity, t = Infinity, r = -Infinity, b = -Infinity;
    for (const q of rects) {
      l = Math.min(l, q[0]); t = Math.min(t, q[1]); r = Math.max(r, q[2]); b = Math.max(b, q[3]);
    }
    const x = Math.floor(Math.max(l, 0)), y = Math.floor(Math.max(t, 0));
    const w = Math.ceil(Math.min(r, W)) - x, h = Math.ceil(Math.min(b, H)) - y;
    return l !== Infinity && w >= 1 && h >= 1 ? [x, y, w, h] : null;
  };
  const rect = (nodes, el) => toBox(shownRects(nodes, el));
  const add = (text, el, kind, nodes, parts) => {
    if (!text.trim()) return;
    // the 4th field, the text of its nodes alone (no ::before, ::after or marker), is only for `drawn`
    out.push([text, kind || (seen(el, nodes) ? 'shown' : 'hidden'), rect(nodes, el), (nodes || []).map((n) => n.data).join('')]);
    // several pieces are given, so each string in them can match
    // the most pieces Python keeps (MAX_BLOCK_PIECES), so a huge block is not scanned
    const own = (parts || []).filter(([part]) => part.trim()).slice(0, 50);
    if (own.length > 1)
      for (const [part, of] of own)
        if (seen(el, of)) out.push([part, 'part', rect(of, el)]);
  };
  const pseudo = (el, which) => {
    const style = getComputedStyle(el, which);
    if (style.visibility !== 'visible') return '';
    const c = style.content;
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
      // a transparent or faded placeholder (floating labels) is not drawn
      const hint = getComputedStyle(el, '::placeholder');
      if (!el.value) add(el.placeholder, el, alpha(hint.color) && alpha(hint.webkitTextFillColor) && hint.opacity !== '0' ? '' : 'hidden');
    } else return tag === 'iframe';
    return true;
  };
  const block = (el) => {
    let text = marker(el) + pseudo(el, '::before'), nodes = [], parts = [], from = text.length, at = 0;
    // the block's own text run since the last piece, as a piece
    const run = () => {
      if (text.length > from) parts.push([text.slice(from), nodes.slice(at)]);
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
          text += pseudo(child, '::before');
          visit(child, false);
          text += pseudo(child, '::after');
          if (top) run();
        } else {
          run();
          add(text, el, '', nodes, parts);
          text = '';
          nodes = [];
          parts = [];
          from = at = 0;
          block(child);
        }
      }
    };
    visit(el, true);
    run();
    add(text + pseudo(el, '::after'), el, '', nodes, parts);
  };
  block(document.documentElement);
  // the text a seen control keeps for hover, focus or a screen reader (a
  // tooltip, a label) that the image doesn't show, with the control's box.
  // shortcut: light DOM only, and a tooltip put in the page only while it is
  // open is missed; upgrade by hovering each control
  const flat = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const SEP = '\u001f';
  // one text per block of `d`, so two paragraphs are two texts
  const pieces = (d) => {
    const copy = d.cloneNode(true);
    for (const n of copy.querySelectorAll('script,style,template,noscript')) n.remove();
    const blocks = 'br,p,li,div,h1,h2,h3,h4,h5,h6,dt,dd,td,th,tr,section,article,aside,header,footer,' +
      'blockquote,pre,ul,ol,dl,table,figure,figcaption,details,summary';
    for (const n of copy.querySelectorAll(blocks)) {
      n.before(d.ownerDocument.createTextNode(SEP));
      n.after(d.ownerDocument.createTextNode(SEP));
    }
    return copy.textContent.split(SEP);
  };
  // what the frame draws, so a label that repeats it (also in an svg <title> or
  // a screen-reader-only span, which textContent counts, or without a block's
  // generated content) is no hidden text
  const drawn = new Set(out.filter((b) => b[1] !== 'hidden').flatMap((b) => [flat(b[0]), flat(b[3])]));
  // a region, landmark, group or frame is labelled for navigation, not a control to match
  const region = 'html,body,main,nav,section,article,form,fieldset,search,table,header,footer,aside,dialog,iframe,' +
    '[role=region],[role=main],[role=navigation],[role=dialog],[role=alertdialog],[role=table],[role=grid],[role=form],' +
    '[role=banner],[role=contentinfo],[role=complementary],[role=search],[role=group],[role=toolbar],[role=tabpanel]';
  const visible = { opacityProperty: true, visibilityProperty: true };
  // a description laid out on the page, also below the fold, is page text; one
  // moved off it, clipped away (screen-reader only, a closed panel) or not visible is hidden text
  const laidOut = (d) => {
    const r = d.getBoundingClientRect();
    let box = r.width > 1 && r.height > 1 && r.right > 0 && r.bottom > 0 && r.left < W ? [r.left, r.top, r.right, r.bottom] : null;
    for (let a = up(d); box && a && a !== document.body && a !== document.documentElement; a = up(a)) {
      const s = getComputedStyle(a);
      if (s.display !== 'contents' && (s.overflowX !== 'visible' || s.overflowY !== 'visible')) box = cut(box, a.getBoundingClientRect());
    }
    return !!box && painted(d) && d.checkVisibility(visible);
  };
  for (const el of document.querySelectorAll('[title],[aria-label],[aria-description],[aria-describedby]')) {
    if (el.matches(region) || !el.checkVisibility(visible)) continue;
    const described = (el.getAttribute('aria-describedby') || '').split(/\s+/)
      .map((id) => id && el.ownerDocument.getElementById(id))
      .filter((d) => d && !laidOut(d));
    const texts = new Set([el.getAttribute('title'), el.getAttribute('aria-label'),
      el.getAttribute('aria-description'), ...described.flatMap(pieces)].map(flat));
    // drawn or already sent; a URL, an email address or one token like a path or a
    // query, which the developer can't see on the image, is never sent
    for (const t of texts)
      if (!t || drawn.has(t) || t.includes('://') || /\S+@\S+\.\w/.test(t) || (!/\s/.test(t) && /[/?=@]/.test(t)))
        texts.delete(t);
    if (!texts.size) continue;
    // the control itself is seen, whatever the colour of its text
    const q = within(el);
    if (!q || !painted(el) || !el.checkVisibility(visible) || !onTop(q, el)) continue;
    const box = toBox([q]);
    for (const t of texts) {
      out.push([t, 'trigger', box]);
      drawn.add(t);
    }
  }
  // the 4th field was only for `drawn`
  for (const b of out) b.length = Math.min(b.length, 3);
  const meta = document.querySelector('meta[http-equiv="content-language" i]');
  return { lang: document.documentElement.lang || (meta && meta.content) || '', blocks: out };
}"""

# What a browser reads otherwise than `urlsplit` does in a URL: a backslash, a
# control character, a space at either end.
_UNSAFE = re.compile(r"[\\\x00-\x1f\x7f]|^ | $")


def normalize(text: str) -> str:
    """`text` in NFC, each whitespace run (no-break spaces too) one space, trimmed."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def _is_text(text: str) -> bool:
    """Whether `text` holds a letter: digits, punctuation and symbols alone are no text."""
    return any(c != " " and unicodedata.category(c)[0] not in "NPS" for c in text)


# --- capture ------------------------------------------------------------------------


class Frame(Protocol):
    def evaluate(self, expression: str) -> Any: ...


class Page(Protocol):
    # the main frame first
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
    def screenshot(self) -> bytes: ...


class Look:
    """What a page shows: its declared language, the seen text items with the
    box of each in the image (`[x, y, width, height]`, or None in a child frame
    or when the reader gives none; `{"control": <box>}` for a control's hidden
    text), and whether any seen block holds text."""

    def __init__(self) -> None:
        self.lang: Optional[str] = None
        self.items: List[str] = []
        self.boxes: List[Union[None, List[int], Dict[str, Any]]] = []
        self.text = False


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


def _look(page: Page) -> Look:
    """What `page` shows, read with `READ` in each of its frames."""
    look = Look()
    # kept for last, so a text a frame draws is listed as shown, not as a
    # control's hidden text (matching keeps a text's first item)
    triggers: List[Tuple[str, Optional[List[int]]]] = []
    for number, frame in enumerate(page.frames):
        read = frame.evaluate(READ)
        if number == 0:
            look.lang = str(read["lang"]).split(",")[0].strip() or None
        # a child frame's boxes are in its own viewport, not the image's
        blocks = [
            (normalize(b[0]), b[1], _box(b[2]) if number == 0 else None)
            for b in ((list(block) + [None])[:3] for block in read["blocks"])
        ]
        kept, pieces = False, 0
        for text, kind, box in blocks:
            if kind == "trigger":
                # hidden text: boxed on its control, and no sign the page shows text
                if _is_text(text):
                    triggers.append((text, box))
                continue
            if kind == "part":
                # a piece of the block before it, an item when that block is
                pieces += 1
                if (
                    kept
                    and pieces <= MAX_BLOCK_PIECES
                    and _is_text(text)
                    and len(look.items) < MAX_PAGE_ITEMS
                ):
                    look.items.append(text)
                    look.boxes.append(box)
                continue
            if kind not in ("shown", "hidden"):
                continue
            seen = kind == "shown" and _is_text(text)
            pieces = 0
            look.text = look.text or seen
            kept = seen and len(look.items) < MAX_PAGE_ITEMS
            if kept:
                look.items.append(text)
                look.boxes.append(box)
    for text, box in triggers[: MAX_PAGE_ITEMS - len(look.items)]:
        look.items.append(text)
        look.boxes.append({"control": box})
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


def _freeze(context: Any, page: Any) -> None:
    """Stop the page's scripts and animations, so the read and the shot see one
    frame."""
    cdp = context.new_cdp_session(page)
    cdp.send("Emulation.setScriptExecutionDisabled", {"value": True})
    cdp.send("Animation.enable")
    cdp.send("Animation.setPlaybackRate", {"playbackRate": 0})


def _screen(
    context: Any, url: str, image: Path, texts: Path, source_language: str
) -> Dict[str, Any]:
    """Open `url` in `context`, then save its image: the screen's result row.

    An `ok` screen in the source language with a seen item also gets `texts`,
    those items as JSON; the row's `texts` names the file. A navigation or other
    browser error raises Playwright's `Error`.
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
        _freeze(context, page)
        look = _look(page)
        # a redirect to another origin (an outside sign-in page) is not the app
        if moved or not _same(page.url, origin):
            return _row("error-page", "off-origin")
        png = page.screenshot()
        if moved or not _same(page.url, origin):
            return _row("error-page", "off-origin")
        row = _row("ok" if look.text else "empty")
        row["language_mismatch"] = language_mismatch(look.lang, source_language)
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


def _supplied(name: str, paths: List[str]) -> Dict[str, List[Tuple[str, bool]]]:
    """The texts of each file in `paths` as `(text, hidden)`, from the JSON
    object in the texts file `name` (a BOM allowed), `{"hidden": <text>}` for
    one the image doesn't show (a tooltip); a bad field fails naming it."""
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
    result: Dict[str, List[Tuple[str, bool]]] = {}
    for path, texts in supplied.items():
        field = f"--texts[{json.dumps(path)}]"
        if not isinstance(texts, list) or len(texts) > MAX_PAGE_ITEMS:
            fail("bad input", field=field)
        result[path] = []
        for i, text in enumerate(texts):
            hidden = isinstance(text, dict) and set(text) == {"hidden"}
            if hidden:
                text = text["hidden"]
            if not isinstance(text, str) or len(text) > ITEM_CUT:
                fail("bad input", field=f"{field}[{i}]")
            result[path].append((text, hidden))
    return result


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
    with a texts file of the texts it shows and those it names but doesn't show
    (`{"hidden": <text>}`); the names and texts files."""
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
            data = json.dumps(
                [t for t, _ in supplied[path]], ensure_ascii=False
            ).encode("utf-8")
            texts_path = Path(f"texts-s{numbers}.json")
            texts_path.write_bytes(data)
            # an earlier run's answer for another image is never read for this one
            _match_file(texts_path).unlink(missing_ok=True)
            # no box: the skill never reads an image; a hidden text is only flagged
            boxes = [
                {"control": None} if hidden else None for _, hidden in supplied[path]
            ]
            _boxes_file(texts_path).write_text(json.dumps(boxes), encoding="utf-8")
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


def _marked(
    items: List[Dict[str, Any]], boxes: List[Any]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """`items` as `{resource, key}`, each with the `box` of the text it matched
    when there is one, and the keys matched to a control's hidden text, each
    with `marked`: whether its control has a box."""
    strings: List[Dict[str, Any]] = []
    hidden: List[Dict[str, Any]] = []
    for item in items:
        string: Dict[str, Any] = {"resource": item["resource"], "key": item["key"]}
        at = item.get("item")
        box = None
        # `_is_count` refuses a bool; isinstance narrows the type
        if isinstance(at, int) and _is_count(at) and at < len(boxes):
            box = boxes[at]
        control = isinstance(box, dict)
        place = _box(box.get("control") if isinstance(box, dict) else box)
        if control:
            hidden.append({**string, "marked": bool(place)})
        if place:
            x, y, width, height = place
            string["box"] = {"x": x, "y": y, "width": width, "height": height}
        strings.append(string)
    return strings, hidden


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
        strings, hidden = (
            _marked(answer["matched"], _read_boxes(row["texts"]))
            if answer
            else ([], [])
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
        marked = sum("box" in string for string in strings)
        screens.append(
            {
                "name": name,
                "match": how,
                "to_map": len(strings),
                "marked": marked,
                "unmarked": len(strings) - marked,
                "hidden": hidden,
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
