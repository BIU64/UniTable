import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestChatScrollController(unittest.TestCase):
    def test_01_static_wiring_and_css_rules(self):
        app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        wb_js = (ROOT / "web" / "v4_workbench.js").read_text(encoding="utf-8")
        css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")

        self.assertIn("const CHAT_SCROLL = (() => {", app_js)
        self.assertIn("CHAT_SCROLL.bind();", app_js)
        self.assertIn('CHAT_SCROLL.beforeRebuild("butler")', app_js)
        self.assertIn('CHAT_SCROLL.afterRebuild("butler"', app_js)
        self.assertIn('CHAT_SCROLL.beforeRebuild("group")', app_js)
        self.assertIn('CHAT_SCROLL.afterRebuild("group"', app_js)
        self.assertIn('CHAT_SCROLL.sync("butler", { isStream: true })', app_js)
        self.assertIn('CHAT_SCROLL.sync("group", { isStream: true })', app_js)
        self.assertIn("chatScroll: CHAT_SCROLL", app_js)
        self.assertIn('h.chatScroll?.pause("butler")', wb_js)
        self.assertIn('h.chatScroll?.pause("group")', wb_js)
        self.assertIn('h.chatScroll?.syncPillOffset?.("butler")', wb_js)
        self.assertIn('h.chatScroll?.syncPillOffset?.("group")', wb_js)
        self.assertIn("inset-block-end: var(--jump-pill-bottom, 138px);", css)
        self.assertIn(".stream-jump-pill.is-quiet", css)

    def test_02_behavior_state_machine_in_node(self):
        app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
        start_marker = "  function getScrollElForScope(scope) {"
        end_marker = "  function scheduleStreamBubbleRender("
        start_idx = app_js.index(start_marker)
        end_idx = app_js.index(end_marker)
        snippet = app_js[start_idx:end_idx]

        harness = r"""
const assert = require("node:assert/strict");

function makeClassList() {
  const s = new Set();
  return {
    add: (c) => s.add(c),
    remove: (c) => s.delete(c),
    contains: (c) => s.has(c),
  };
}

function makeEl(id, { clientHeight = 400, scrollHeight = 400, offsetHeight = 110 } = {}) {
  const listeners = new Map();
  const attrs = new Map();
  const styleProps = new Map();
  let _scrollTop = 0;
  let _focused = false;
  const el = {
    id,
    hidden: false,
    textContent: "",
    clientHeight,
    scrollHeight,
    offsetHeight,
    offsetParent: {},
    classList: makeClassList(),
    style: {
      setProperty: (k, v) => styleProps.set(k, v),
      getPropertyValue: (k) => styleProps.get(k) || "",
    },
    get scrollTop() { return _scrollTop; },
    set scrollTop(v) {
      const max = Math.max(0, el.scrollHeight - el.clientHeight);
      _scrollTop = Math.max(0, Math.min(max, v));
    },
    scrollTo({ top }) {
      el.scrollTop = top;
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    dispatch(type, ev = {}) {
      for (const fn of listeners.get(type) || []) fn(ev);
    },
    hasAttribute: (k) => attrs.has(k),
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getBoundingClientRect: () => ({ right: 800 }),
    focus() {
      _focused = true;
      global.document.activeElement = el;
    },
    get focused() { return _focused; },
  };
  return el;
}

const dom = {
  "#butler-chat-scroll": makeEl("butler-chat-scroll", { clientHeight: 400, scrollHeight: 1200 }),
  "#group-chat-scroll": makeEl("group-chat-scroll", { clientHeight: 400, scrollHeight: 900 }),
  "#butler-jump-latest-btn": Object.assign(makeEl("butler-jump-latest-btn"), { hidden: true }),
  "#group-jump-latest-btn": Object.assign(makeEl("group-jump-latest-btn"), { hidden: true }),
  "#butler-stage": makeEl("butler-stage"),
  "#group-stage": makeEl("group-stage"),
  "#butler-composer-form": makeEl("butler-composer-form", { offsetHeight: 120 }),
  "#group-composer-form": makeEl("group-composer-form", { offsetHeight: 110 }),
};

const $ = (sel) => dom[sel] || null;
const STATE = { streamJumpCounts: { butler: 0, group: 0 } };
let fakeNow = 1000;
global.performance = { now: () => fakeNow };
global.window = {};
global.document = { activeElement: null };

let rafQueue = [];
let nextRafId = 1;
global.requestAnimationFrame = (cb) => {
  const id = nextRafId++;
  rafQueue.push({ id, cb });
  return id;
};
global.cancelAnimationFrame = (id) => {
  rafQueue = rafQueue.filter((x) => x.id !== id);
};
function flushRafs() {
  for (let i = 0; i < 6 && rafQueue.length > 0; i++) {
    const batch = rafQueue.splice(0, rafQueue.length);
    for (const item of batch) item.cb();
  }
}

const roInstances = [];
global.ResizeObserver = class {
  constructor(cb) {
    this.cb = cb;
    this.targets = [];
    roInstances.push(this);
  }
  observe(t) { this.targets.push(t); }
  trigger() { this.cb(); }
};

__SNIPPET__

CHAT_SCROLL.bind();
const bSc = dom["#butler-chat-scroll"];
const bBtn = dom["#butler-jump-latest-btn"];
const bStage = dom["#butler-stage"];
const bComposer = dom["#butler-composer-form"];

// 1. Initial offset synced from composer height
assert.equal(bStage.style.getPropertyValue("--jump-pill-bottom"), "144px");

// 2. Engage follow pins to bottom even when content grows during streaming & rebuild
CHAT_SCROLL.engage("butler");
flushRafs();
assert.equal(bSc.scrollTop, 800);
assert.equal(CHAT_SCROLL.isFollowing("butler"), true);
assert.equal(bBtn.hidden, true);

// 3. Agent reply finishes and adds a tall card + opens choice dock (composer grows, scroll viewport shrinks)
const snap1 = CHAT_SCROLL.beforeRebuild("butler");
bSc.scrollHeight = 1600;
bSc.scrollTop = 0; // simulate browser clamping after innerHTML = ""
CHAT_SCROLL.afterRebuild("butler", snap1, { forceBottom: false, isFullReply: true });
bComposer.offsetHeight = 260;
bSc.clientHeight = 260;
roInstances[0].trigger();
flushRafs();
assert.equal(bSc.scrollTop, 1340, "Must stay pinned at absolute bottom after reply + choice dock resize");
assert.equal(bStage.style.getPropertyValue("--jump-pill-bottom"), "284px");
assert.equal(bBtn.hidden, true);

// 4. User wheels UP during active streaming -> must IMMEDIATELY detach even inside programmatic window!
CHAT_SCROLL.sync("butler", { isStream: true, immediate: true });
bSc.dispatch("wheel", { deltaY: -40 });
bSc.scrollTop = 900; // scrolled up 440px from bottom
bSc.dispatch("scroll");
assert.equal(CHAT_SCROLL.isFollowing("butler"), false, "Upward wheel must immediately pause auto-follow");
assert.equal(bBtn.hidden, false);
assert.equal(bBtn.classList.contains("is-quiet"), true);

// 5. While paused, rebuild preserves exact scrollTop and increments unseen reply badge
const snap2 = CHAT_SCROLL.beforeRebuild("butler");
bSc.scrollHeight = 1900;
bSc.scrollTop = 0;
CHAT_SCROLL.afterRebuild("butler", snap2, { forceBottom: false, isFullReply: true });
flushRafs();
assert.equal(bSc.scrollTop, 900, "Reading position must be faithfully preserved while paused");
assert.equal(bBtn.hidden, false);
assert.equal(bBtn.classList.contains("is-quiet"), false);
assert.match(bBtn.textContent, /1 条新回复/);

// 6. Clicking jump pill while focused re-engages follow, moves focus safely to scroll container, and hides pill
bBtn.focus();
bBtn.dispatch("click");
assert.equal(CHAT_SCROLL.isFollowing("butler"), true);
assert.equal(bBtn.hidden, true);
assert.equal(global.document.activeElement, bSc, "Focus must transfer cleanly to scroll container when pill hides");
assert.equal(bSc.scrollTop, 1640);

// 7. Pausing for historical message jump stops auto-follow, scrolling back within 28px re-attaches
CHAT_SCROLL.pause("butler");
assert.equal(CHAT_SCROLL.isFollowing("butler"), false);
fakeNow += 1000;
bSc.scrollTop = 1630; // 10px from bottom
bSc.dispatch("scroll");
assert.equal(CHAT_SCROLL.isFollowing("butler"), true);
assert.equal(bBtn.hidden, true);

console.log(JSON.stringify({ ok: true }));
"""
        script = harness.replace("__SNIPPET__", snippet)
        proc = subprocess.run(
            ["node", "-e", script],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
