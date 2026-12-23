"""The running app, seen the way the drive needs it: launched, clicked and typed into like a user's,
read through the webview's inspector (page.py), and heard through the VM's sound output.

Everything here runs inside the VM. A click is a real pointer click sent by `desktop`, at screen
coordinates found from the element's place on the page, so the app sees what a mouse sends. The page
is only read, plus one insertion of text into the focused field (a paste) and the observer below.
"""
import json
import os
import shutil
import signal
import subprocess
import time

import numpy as np

from page import Page

FS = 48000

# What stays in a build's scratch data folder (Readily/) between runs: models, the Engine's environment and
# caches, logs. Everything else is Narrations and their audio, forgotten by reset_data.
KEEP = ("models", "engine", "bytecode", "hf-home", "logs")

# Installed once per launch. It records, on the page's own clock (the VM's wall clock in ms), every
# pointer press, each change of the highlighted word and each change of the player's state, and does
# nothing else: it never writes to the page. The app itself pushes the player's schedule records (k: 'player',
# src/shell/playerLog.ts) into the same log whenever it finds window.__rd.
OBSERVER = r"""
(() => {
  if (window.__rd) return;
  const log = [];
  const rd = window.__rd = { log, calibrating: false };
  const now = () => performance.timeOrigin + performance.now();
  const name = (el) => {
    const b = el && el.closest ? el.closest('button,select,textarea,input,[role=slider]') : null;
    return b ? (b.getAttribute('aria-label') || (b.innerText || '').trim().slice(0, 30) || b.className) : null;
  };
  addEventListener('pointerdown', (e) => {
    if (rd.calibrating) { e.stopImmediatePropagation(); e.preventDefault(); }
    log.push({ k: 'down', t: now(), x: e.clientX, y: e.clientY, on: name(e.target) });
  }, true);
  addEventListener('click', (e) => { if (rd.calibrating) { e.stopImmediatePropagation(); e.preventDefault(); } }, true);
  // The Narration's event stream is read with XMLHttpRequest (src/engine/narration/xhrStream.ts). Log each
  // arrival, with its bytes, at the moment the app's handler gets it, so a run can be lined up against a
  // loopback capture of what the Engine sent (how late each Block message reached the page). It reads
  // before the app's own onreadystatechange: once the app has `done` it cancels the body, which aborts
  // the request and empties responseText before a later listener could look.
  const b64 = (u8) => { let s = ''; for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]); return btoa(s); };
  const realOpen = XMLHttpRequest.prototype.open, realSend = XMLHttpRequest.prototype.send;
  let seq = 0;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.__tapUrl = String(url);
    return realOpen.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function (...a) {
    if (!/\/narrations\/[^/]+\/events/.test(this.__tapUrl || '')) return realSend.apply(this, a);
    const id = ++seq, xhr = this;
    let given = 0, saidEnd = false;
    const enc = new TextEncoder();
    log.push({ k: 'tap', e: 'req', t: now(), id });
    const take = () => {
      if (xhr.readyState < 3) return;
      const text = xhr.responseText;
      if (text.length > given) {
        const v = enc.encode(text.slice(given)); given = text.length;
        log.push({ k: 'tap', e: 'chunk', t: now(), id, done: false, n: v.length, b64: b64(v) });
      }
      if (xhr.readyState === 4 && !saidEnd) { saidEnd = true; log.push({ k: 'tap', e: 'chunk', t: now(), id, done: true, n: 0, b64: null }); }
    };
    const app = xhr.onreadystatechange;
    xhr.onreadystatechange = function (ev) { take(); return app ? app.call(this, ev) : undefined; };
    xhr.addEventListener('progress', take);
    return realSend.apply(this, a);
  };
  const words = () => document.querySelectorAll('.opened button.opened__block--seekable');
  let lastWord = -2;
  const word = () => {
    const el = document.querySelector('.opened [aria-current="true"]');
    if (!el) return -1;
    const all = words();
    for (let i = 0; i < all.length; i++) if (all[i] === el) return i;
    return -1;
  };
  new MutationObserver(() => {
    const i = word();
    if (i !== lastWord) {
      lastWord = i;
      const el = document.querySelector('.opened [aria-current="true"]');
      log.push({ k: 'hl', t: now(), i, text: el ? el.innerText : '', n: words().length });
    }
  }).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['aria-current'] });
  let lastState = '';
  setInterval(() => {
    const q = (s) => document.querySelector(s);
    const s = {
      toggle: q('.player__toggle') ? q('.player__toggle').getAttribute('aria-label') : null,
      clock: q('.player__clock') ? q('.player__clock').innerText.replace(/\s+/g, ' ') : null,
      speed: q('.player__speed') ? q('.player__speed').value : null,
      generation: q('.player__generation') ? q('.player__generation').innerText : null,
      notice: q('.player__notice') ? q('.player__notice').innerText : null,
    };
    const j = JSON.stringify(s);
    if (j !== lastState) { lastState = j; log.push({ k: 'state', t: now(), ...s }); }
  }, 40);
})()
"""


def desktop(*args):
    subprocess.run(["desktop", *map(str, args)], check=True, capture_output=True, timeout=30)


class Recorder:
    """The VM's sound output, recorded for the whole run by the probe's rec.py (mono float32, 48 kHz).
    Readable while it records: a sample's time on the VM's wall clock is the lower envelope of when
    its block arrived, which is how the probe's analyser maps samples to time.

    `sync` reads only the bytes and lines written since the last call into a buffer that doubles when
    full, so what a poll costs does not grow with how long the run has been going: the harness must not
    load the VM more as a run gets longer. `samples` is a view of what has been read."""

    def __init__(self, prefix, here):
        self.prefix = prefix
        self.proc = subprocess.Popen(["python3", os.path.join(here, "rec.py"), prefix])
        self._buf = np.zeros(FS * 60, np.float32)
        self._n = 0
        self._times_bytes = 0
        self.t0 = None  # wall ms of sample 0

    @property
    def samples(self):
        return self._buf[: self._n]

    def sync(self):
        try:
            with open(self.prefix + ".f32", "rb") as f:
                f.seek(self._n * 4)
                raw = f.read()
            with open(self.prefix + ".times", "rb") as f:
                f.seek(self._times_bytes)
                lines = f.read()
        except FileNotFoundError:
            return
        new = np.frombuffer(raw[: len(raw) // 4 * 4], dtype="<f4")
        while self._n + len(new) > len(self._buf):
            self._buf = np.concatenate((self._buf, np.zeros(len(self._buf), np.float32)))
        self._buf[self._n : self._n + len(new)] = new
        self._n += len(new)
        whole = lines[: lines.rfind(b"\n") + 1]
        self._times_bytes += len(whole)
        pairs = np.array(whole.split(), dtype=float).reshape(-1, 2)
        if len(pairs):
            t0 = float(np.min(pairs[:, 1] - pairs[:, 0] / FS * 1000))
            self.t0 = t0 if self.t0 is None else min(self.t0, t0)

    def index(self, wall_ms):
        return int((wall_ms - self.t0) / 1000 * FS)

    def wall(self, index):
        return self.t0 + index / FS * 1000

    def window(self, a_ms, b_ms):
        self.sync()
        return self.samples[max(self.index(a_ms), 0) : max(self.index(b_ms), 0)]

    def stop(self):
        self.proc.send_signal(signal.SIGTERM)
        self.proc.wait(timeout=20)
        self.sync()


class App:
    """One launch of an unpacked build (see prepare.sh). The Engine starts with the app, so each
    launch is a fresh Engine start."""

    def __init__(self, build, port=9222, unit="rd-app"):
        home = os.path.expanduser("~/rd")
        self.exe = f"{home}/builds/{build}/usr/bin/readily"
        self.data = f"{home}/data/{build}"
        self.port, self.unit = port, unit
        self.page = None
        self.log = []  # every observer event so far, in order
        self.offset = None

    def reset_data(self):
        """Forgets every Narration, History row and stored audio file of this build's scratch data folder, so the next
        Narration is synthesized cold: deletes everything in it except KEEP (models, the Engine's environment and
        caches, logs). Anything a build adds to the folder is therefore forgotten too, wherever it puts it."""
        base = os.path.join(self.data, "Readily")
        if not os.path.isdir(base):
            return
        for name in os.listdir(base):
            path = os.path.join(base, name)
            if name in KEEP:
                continue
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)

    def audio_store(self):
        """Every stored audio file in the data folder as {path: (size, mtime_ns)}: all files except KEEP and the
        database's own files. It reads no layout, so a build that stores its audio elsewhere is still seen."""
        base = os.path.join(self.data, "Readily")
        files = {}
        for root, dirs, names in os.walk(base):
            if root == base:
                dirs[:] = [d for d in dirs if d not in KEEP]
                names = [n for n in names if n not in KEEP]
            for n in names:
                if ".db" in n or n.endswith((".sqlite", ".sqlite3")):
                    continue
                st = os.stat(os.path.join(root, n))
                files[os.path.relpath(os.path.join(root, n), base)] = (st.st_size, st.st_mtime_ns)
        return files

    def launch(self):
        self.stop()
        subprocess.run(["systemctl", "--user", "reset-failed", self.unit], capture_output=True)
        subprocess.run(["systemd-run", "--user", f"--unit={self.unit}",
                        "-E", f"XDG_DATA_HOME={self.data}",
                        "-E", f"WEBKIT_INSPECTOR_HTTP_SERVER=127.0.0.1:{self.port}",
                        self.exe], check=True, capture_output=True)
        self.page = Page.connect(self.port, timeout=90)
        self.wait("document.readyState === 'complete' && document.body.innerText.length > 0", 60, "the window to load")
        self.page.eval(OBSERVER)
        self.calibrate()

    def running(self):
        r = subprocess.run(["systemctl", "--user", "is-active", self.unit], capture_output=True, text=True)
        return r.stdout.strip() == "active"

    def stop(self):
        subprocess.run(["systemctl", "--user", "stop", self.unit], capture_output=True)

    def drain(self):
        events = json.loads(self.page.eval("JSON.stringify(window.__rd.log.splice(0))") or "[]")
        self.log.extend(events)
        return events

    def js(self, expr):
        return self.page.eval(expr)

    def wait(self, expr, timeout, what, every=0.1):
        """Waits until a JavaScript expression is truthy. Returns its value; raises on timeout."""
        end = time.time() + timeout
        while True:
            value = self.page.eval(expr)
            if value:
                return value
            if time.time() > end:
                raise TimeoutError(f"timed out after {timeout:.0f} s waiting for {what}")
            time.sleep(every)

    def calibrate(self):
        """Finds how the page's coordinates sit on the screen, by pressing where the page swallows the press."""
        self.js("window.__rd.calibrating = true")
        for sx, sy in ((756, 491), (600, 400), (900, 600), (500, 300)):
            self.drain()
            desktop("click", sx, sy)
            time.sleep(0.5)
            downs = [e for e in self.drain() if e["k"] == "down"]
            if downs:
                self.offset = (sx - downs[-1]["x"], sy - downs[-1]["y"])
                break
        self.js("window.__rd.calibrating = false")
        if self.offset is None:
            raise RuntimeError("could not find the window on the screen")

    def centre(self, element_js, scroll=True):
        """Scrolls the element (a JavaScript expression) into view unless told not to; returns its centre as page
        coordinates plus its size."""
        return self.js(f"""(() => {{
          const el = {element_js};
          if (!el) return null;
          if ({'true' if scroll else 'false'}) el.scrollIntoView({{block: 'center', inline: 'nearest', behavior: 'instant'}});
          const r = el.getBoundingClientRect();
          return [r.x + r.width / 2, r.y + r.height / 2, r.width, r.height];
        }})()""")

    def click(self, element_js, what, still=True):
        """A real click on the element `element_js` evaluates to. Returns the page's own timestamp of the press (ms);
        `last_down` holds the press, including the name of what it landed on. A word in a Narration being read
        scrolls by itself, so with `still=False` the click goes at once instead of waiting for the element to hold
        still, and the caller checks where it landed."""
        c = self.centre(element_js, scroll=still)
        if c is None:
            raise LookupError(f"nothing to click for {what}")
        if not still:
            self.drain()
            desktop("click", round(c[0] + self.offset[0]), round(c[1] + self.offset[1]))
            return self._pressed(what)
        # The page may still be settling (a player bar sliding in, a scrollbar appearing): click once the
        # element has not moved for 150 ms and is what sits under the pointer.
        for _ in range(20):
            time.sleep(0.15)
            again = self.centre(element_js)
            on_top = self.js(f"(() => {{ const el = {element_js}; const e = document.elementFromPoint({again[0]}, {again[1]}); return !!el && (el === e || el.contains(e)); }})()")
            settled = again[:2] == c[:2]
            c = again
            if settled and on_top:
                break
        else:
            raise RuntimeError(f"{what} never held still under the pointer")
        self.drain()
        desktop("click", round(c[0] + self.offset[0]), round(c[1] + self.offset[1]))
        return self._pressed(what)

    def _pressed(self, what):
        end = time.time() + 5
        while time.time() < end:
            downs = [e for e in self.drain() if e["k"] == "down"]
            if downs:
                self.last_down = downs[-1]
                return downs[-1]["t"]
            time.sleep(0.02)
        raise RuntimeError(f"the click on {what} never reached the page")

    def screenshot(self, path):
        out = subprocess.run(["desktop", "screenshot"], capture_output=True, text=True).stdout.strip()
        if out:
            subprocess.run(["cp", out, path])
