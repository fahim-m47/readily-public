#!/usr/bin/env python3
"""Drives the real app in the VM like a user, records its sound, and writes the report.

Run inside the VM through run.sh (host side). Each step does something a user does with the mouse and
keyboard and then asserts what a user would see (the page) or hear (the recording). It never uses the
Engine's /v1 routes.

    drive.py --build main --model kokoro --source text --scope full --out DIR
    drive.py --build main --model kitten --source text --scope short --out DIR
    drive.py --build main --pass timing --out DIR   # click to first sound of two Narrations, one JSON line each
    drive.py --build main --install kokoro      # one-off: download a model through the app's own menu

Writes to DIR: report.txt, recording.f32 (+ .times), highlights.jsonl, clicks.jsonl, results.json, the
clean pass's Exports copied next to it, and the timing pass's timing.jsonl.

--plant NAME makes the drive do one thing wrong on purpose (see PLANTS), to show the step that should
catch it fails. Nothing else uses it.
"""
import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import traceback

import numpy as np

import compare
import limits
import ui
import words
from page import Closed

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
INPUTS = os.path.join(HERE, "inputs")
EXPORTS = os.path.join(HOME, "Documents", "Readily")

# How the model menu names each model, found by its text.
MODELS = {
    "kitten": "Kitten",
    "kokoro": "Kokoro",
    "supertonic66": "Supertonic 2",
    "supertonic99": "Supertonic 3",
}

# The dial the controls pass turns in Settings: a control every Voice Model offers, saved with each Narration.
DIAL = "pause_sentence_ms"

# The two committed inputs, copied from engine/tests/fixtures/narration by run.sh. The second Narration of a pass
# is the other one, so no Block is shared and the second cannot start on audio the first stored.
INPUTS_BY_NAME = {"check": "check-text.txt", "thesis": "thesis-source.txt"}
THESIS_HEAD_CHARS = 6000


def read_input(name):
    """An input's text; the thesis is its first THESIS_HEAD_CHARS characters (6,000 unless --thesis-chars), cut at a sentence end."""
    text = open(os.path.join(INPUTS, INPUTS_BY_NAME[name])).read()
    if name != "thesis":
        return text
    head = text[:THESIS_HEAD_CHARS]
    return head[: head.rfind(". ") + 1] if len(text) > THESIS_HEAD_CHARS else head

# Faults the drive can commit on purpose, to show the step that should catch each one does.
PLANTS = ("noseek", "nospeed", "silentreplay", "cut", "lostblock", "halflevel")

Q = lambda s: json.dumps(s)


class KnownFailure(Exception):
    """A failure the build is known to have (limits.KNOWN_FAILURES), shown as XFAIL and not as a failure."""

    def __init__(self, key, seen):
        super().__init__(seen)
        self.key = key


class Steps:
    """The ordered list of what was asserted, with how long each took and what it saw."""

    def __init__(self, out, known, after):
        self.rows, self.out, self.known, self.after = [], out, known, after
        self.log = open(os.path.join(out, "steps.log"), "w")

    def run(self, name, fn, fatal=True):
        """Runs one step. `after` runs when it ends, so the page's events are read between steps too."""
        t = time.time()
        try:
            seen = fn()
            row = ("ok", name, seen or "", time.time() - t)
        except KnownFailure as e:
            row = ("xfail", name, f"known on this build ({e.key}: {self.known[e.key]}): {e}", time.time() - t)
        except Exception as e:  # a failed assertion ends the scenario, and says so in the report
            row = ("FAIL", name, f"{type(e).__name__}: {e}", time.time() - t)
            self.log.write(traceback.format_exc() + "\n")
        self.after()
        self.rows.append(row)
        print(f"{row[0]:4s} {name} ({row[3]:.1f}s) {row[2]}", flush=True)
        self.log.write(f"{row[0]} {name}: {row[2]}\n")
        self.log.flush()
        if row[0] == "FAIL" and fatal:
            raise StopIteration(name)
        return row[0] != "FAIL"


class Drive:
    def __init__(self, a):
        self.a = a
        os.makedirs(a.out, exist_ok=True)
        known = {} if a.plant == "silentreplay" else limits.KNOWN_FAILURES.get(a.build, {})
        self.steps = Steps(a.out, known, self.drain)
        self.app = ui.App(a.build)
        self.rec = None
        self.clicks = []
        self.results = {"build": a.build, "model": a.model, "source": a.source, "scope": a.scope, "pass": a.pass_, "narrations": []}

    # -- helpers ---------------------------------------------------------------------------------

    def js(self, e):
        return self.app.js(e)

    def q(self, selector):
        return f"document.querySelector({Q(selector)})"

    def by_text(self, selector, pattern):
        return f"[...document.querySelectorAll({Q(selector)})].find(e => /{pattern}/.test(e.innerText))"

    def click(self, what, element, still=True):
        t = self.app.click(element, what, still)
        self.clicks.append({"what": what, "wall_ms": t, "rec_s": self.rec_s(t)})
        return t

    def rec_s(self, wall_ms):
        self.rec.sync()
        return (wall_ms - self.rec.t0) / 1000 if self.rec.t0 else None

    def state(self):
        return json.loads(self.js("""JSON.stringify({
          toggle: (document.querySelector('.player__toggle') || {getAttribute: () => null}).getAttribute('aria-label'),
          clock: ((document.querySelector('.player__clock') || {}).innerText || '').replace(/\\s+/g, ' ') || null,
          speed: (document.querySelector('.player__speed') || {}).value || null,
          opened: !!document.querySelector('.opened'),
          word: [...document.querySelectorAll('.opened button.opened__block--seekable')].findIndex(e => e.getAttribute('aria-current') === 'true'),
          words: document.querySelectorAll('.opened button.opened__block--seekable').length })"""))

    def seconds(self, clock):
        """The played position in a clock like '0:19 of 1:04'."""
        m = re.match(r"(\d+):(\d+)", clock or "")
        return int(m[1]) * 60 + int(m[2]) if m else None

    def rms(self, a_ms, b_ms):
        x = self.rec.window(a_ms, b_ms)
        return float(np.sqrt(np.mean(x**2))) if len(x) else 0.0

    def drain(self):
        """Reads the page's events since the last read into the app's log; quietly nothing once the app is gone."""
        try:
            return self.app.drain()
        except (Closed, OSError, RuntimeError):
            return []

    def wait_sound(self, after_ms, timeout, what):
        """Time (VM wall ms) of the first sound in the recording after a moment, and in `sound_index` its sample.
        Each poll looks only at the samples that arrived since the last, so waiting costs the same however far
        into the run it starts."""
        end = time.time() + timeout
        scanned = None
        while time.time() < end:
            self.rec.sync()
            if self.rec.t0 is not None:
                scanned = max(self.rec.index(after_ms), 0) if scanned is None else scanned
                i = compare.first_sound(self.rec.samples, ui.FS, scanned)
                if i is not None:
                    self.sound_index = i
                    return self.rec.wall(i)
                scanned = max(scanned, len(self.rec.samples))
            time.sleep(0.05)
        raise TimeoutError(f"no sound within {timeout:.0f} s of {what}")

    def screenshot(self, name):
        self.app.screenshot(os.path.join(self.a.out, name + ".png"))

    # -- steps -------------------------------------------------------------------------------------

    def launch(self):
        self.app.launch()
        self.rec.sync()
        self.app.wait("!!document.querySelector('input[type=checkbox], textarea.composer__source')", 60, "the first screen")
        if self.js("!!document.querySelector('input[type=checkbox]')"):
            self.click("accept the terms", self.q("input[type=checkbox]"))
            self.app.wait(self.q("textarea.composer__source") + " !== null", 900, "the first-run download to finish and the composer to show")
        return f"offset {self.app.offset}"

    def pick_model(self, key):
        """Opens the model menu, picks a model by name, asserts the pill says so."""
        pat = MODELS[key]
        self.click("model pill", self.q("button.model-menu__pill"))
        self.app.wait(self.q(".model-menu__list") + " !== null", 5, "the model menu")
        row = self.by_text(".model-menu__pick", pat)
        if not self.js(f"!!({row})"):
            raise LookupError(f"no model named like {pat} in the menu")
        self.click(f"model {pat}", row)
        self.app.wait(f"/{pat}/.test(({self.q('button.model-menu__pill')}||{{}}).getAttribute('aria-label')||'')", 5, "the pill to name the model")
        return self.js(self.q("button.model-menu__pill") + ".getAttribute('aria-label')")

    def install_model(self, key):
        """Downloads a model through its Download button in the model menu, and waits for the Delete button."""
        pat = MODELS[key]
        self.click("model pill", self.q("button.model-menu__pill"))
        self.app.wait(self.q(".model-menu__list") + " !== null", 5, "the model menu")
        btn = f"[...document.querySelectorAll('.model-menu__row')].find(r => /{pat}/.test(r.innerText))"
        if self.js(f"!!{btn}.querySelector('button[aria-label^=\"Delete\"]')"):
            return "already installed"
        self.click(f"download {pat}", f"{btn}.querySelector('button[aria-label^=\"Download\"]')")
        self.app.wait(f"!!({btn}).querySelector('button[aria-label^=\"Delete\"]')", 1500, "the download to finish")
        return "installed"

    def provide_text(self, text):
        self.click("composer", self.q("textarea.composer__source"))
        self.js(f"document.execCommand('selectAll'); document.execCommand('insertText', false, {Q(text)})")
        time.sleep(0.3)
        foot = self.js("document.body.innerText.match(/[\\d,]+ characters[^\\n]*/)?.[0] || ''")
        n = f"{len(text):,} characters"
        if n not in foot:
            raise AssertionError(f"the composer says {foot!r}, expected {n!r}")
        return foot

    def provide_pdf(self, path):
        """Open file, then the file chooser (ctrl+L, path, Enter), as a user would."""
        self.click("Open file", self.q("button[aria-label='Open file']"))
        time.sleep(1.5)
        ui.desktop("key", "ctrl+l")
        time.sleep(0.3)
        ui.desktop("type", path)
        time.sleep(0.3)
        ui.desktop("key", "Return")
        self.app.wait(f"{self.q('textarea.composer__source')}.value.length > 100", 60, "the PDF's text to appear in the composer")
        return self.js(f"{self.q('textarea.composer__source')}.value.length") and f"{self.js(self.q('textarea.composer__source') + '.value.length')} characters imported"

    def keep_head(self):
        """The whole thesis would take hours to narrate: replace the import with its first 6,000 characters (300 in a short run)."""
        head = read_input("thesis")
        if self.a.scope == "short":
            head = head.strip()[:300].rsplit(" ", 1)[0] + "."
        self.js(f"document.querySelector('textarea.composer__source').focus(); document.execCommand('selectAll'); document.execCommand('insertText', false, {Q(head)})")
        time.sleep(0.3)
        return self.js("document.body.innerText.match(/[\\d,]+ characters[^\\n]*/)?.[0] || ''")

    def narrate(self, n):
        """Presses Narrate for Narration n (1 or 2) and waits for the first sound. The click and the sound's sample
        go in results; write() turns them into seconds once the recording is whole."""
        record = {"n": n, "input": self.input_name(n), "model": self.a.model, "click_wall_ms": None, "sound_index": None, "presses": 0, "error": None}
        self.results["narrations"].append(record)
        try:
            for _ in range(3):
                record["presses"] += 1
                t = record["click_wall_ms"] = self.t_narrate = self.click("Narrate", self.q("button.composer__narrate"))
                if "Narrate" in (self.app.last_down["on"] or ""):
                    break
                time.sleep(1.0)  # the page was still moving: the press landed elsewhere, so press again
            else:
                raise AssertionError(f"three presses meant for Narrate landed on {self.app.last_down['on']!r}")
            self.app.wait(self.q(".opened") + " !== null", 30, "the Narration view")
            heard = self.wait_sound(t, self.a.first_sound_timeout, "Narrate")
        except Exception as e:
            record["error"] = f"{type(e).__name__}: {e}"
            raise
        record["sound_index"] = self.sound_index
        record["length_shown"] = self.state()["clock"]
        return f"first sound {(heard - t) / 1000:.2f} s after the click"

    def highlight_advances(self, seconds=8):
        """After playback starts the highlighted word moves forward, one word at a time, never backwards."""
        self.app.drain()
        time.sleep(seconds)
        hl = [e for e in self.app.drain() if e["k"] == "hl" and e["i"] >= 0]
        if len(hl) < 5:
            raise AssertionError(f"only {len(hl)} highlight changes in {seconds} s")
        idx = [e["i"] for e in hl]
        bad = words.out_of_order(idx)
        if bad:
            raise AssertionError(f"{bad} words highlighted out of order: {idx[:30]}")
        return f"{len(hl)} words highlighted in {seconds} s, in order"

    def pause_resume(self):
        t_pause = self.click("Pause", self.q(".player__toggle"))
        self.app.wait(f"{self.q('.player__toggle')}.getAttribute('aria-label') === 'Play'", 30, "the button to read Play")
        label_s = (time.time() * 1000 - t_pause) / 1000
        time.sleep(0.6)
        self.rec.sync()
        heard = self.rec.window(t_pause, time.time() * 1000)
        step = ui.FS // 10  # first 100 ms with no sound at all
        quiet_at = next((k / ui.FS for k in range(0, max(len(heard) - step, 0), step // 2) if float(np.abs(heard[k : k + step]).max()) < 0.001), None)
        self.pause_sound_stop_s = quiet_at
        a = self.state()["clock"]
        t0 = time.time() * 1000
        time.sleep(1.5)
        quiet = self.rms(t0, time.time() * 1000)
        b = self.state()["clock"]
        if a != b or quiet > 0.001:
            raise AssertionError(f"not paused: clock {a} -> {b}, level {quiet:.4f}")
        t = self.click("Play", self.q(".player__toggle"))
        self.wait_sound(t, 5, "Play after a pause")
        self.app.wait(f"{self.q('.player__toggle')}.getAttribute('aria-label') === 'Pause'", 5, "the button to read Pause")
        return f"paused at {a} (sound stopped {self.pause_sound_stop_s if self.pause_sound_stop_s is None else round(self.pause_sound_stop_s, 1)} s, button read Play {label_s:.1f} s after the press): clock still, silent (level {quiet:.5f}); sound back after Play"

    def seek_to_word(self, ahead):
        """Clicks a word (the button is display: contents, so its inner span is what has a place) that is on screen and `ahead` words past the highlighted one, as a reader would. The clock and
        the highlight should land on it and the sound go on."""
        s = self.state()
        pick = f"""(() => {{
          const all = [...document.querySelectorAll('.opened button.opened__block--seekable')];
          const cur = all.findIndex(e => e.getAttribute('aria-current') === 'true');
          const top = document.querySelector('.opened').getBoundingClientRect().top;
          const bottom = document.querySelector('.player').getBoundingClientRect().top;
          let best = -1;
          for (let k = cur + 1; k < all.length && k <= cur + {ahead}; k++) {{
            const r = all[k].firstElementChild.getBoundingClientRect();
            if (r.top > top + 20 && r.bottom < bottom - 20) best = k;
          }}
          return best;
        }})()"""
        cur = s["word"]
        i = self.js(pick)
        if i < 0:
            raise AssertionError("no later word on screen to click")
        el = f"document.querySelectorAll('.opened button.opened__block--seekable')[{i}].firstElementChild"
        before = self.seconds(s["clock"])
        before_at = time.time()
        want = self.js(f"{el}.innerText.trim().slice(0, 30)")
        if self.a.plant == "noseek":
            t = time.time() * 1000  # no click at all: the Narration just plays on
        else:
            for _ in range(4):
                t = self.click(f"word {i}", el, still=False)
                if (self.app.last_down["on"] or "").strip().startswith(want):
                    break
                i = self.js(pick)
                el = f"document.querySelectorAll('.opened button.opened__block--seekable')[{i}].firstElementChild"
                want = self.js(f"{el}.innerText.trim().slice(0, 30)")
            else:
                raise AssertionError(f"four clicks on a word landed on {self.app.last_down['on']!r}, wanted {want!r}")
        limit = limits.STEPS["seek_lands_s"][0]
        try:
            self.app.wait(f"{self.state_js_word()} >= {i}", limit, f"the highlight to reach word {i}")
        except TimeoutError:
            raise AssertionError(f"the highlight was at word {self.state()['word']}, not word {i}, {limit} s after the click: no seek happened")
        landed = (time.time() * 1000 - t) / 1000
        self.wait_sound(t, 10, "the seek")
        after = self.seconds(self.state()["clock"])
        passed = time.time() - before_at
        if after is None or after - before <= passed + 1:
            raise AssertionError(f"clock {before}s -> {after}s in {passed:.1f} s: it ran on, it did not jump")
        return f"word {cur} -> {i}: highlight there {landed:.1f} s after the click; clock {before}s -> {after}s in {passed:.1f} s"

    def state_js_word(self):
        return "[...document.querySelectorAll('.opened button.opened__block--seekable')].findIndex(e => e.getAttribute('aria-current') === 'true')"

    def clock_rate(self, seconds):
        """How many seconds of the Narration the player's clock advances per second of the wall clock, over a
        window of `seconds`. The clock shows whole seconds, so this reads the moment each one ticked in the
        page's own log (40 ms apart at worst) and takes the first tick to the last, which holds the error to
        about 1 % over 6 s; a count of the clock before and after would be wrong by 17 %."""
        self.drain()
        time.sleep(seconds)
        ticks = []
        for e in self.drain():
            sec = self.seconds(e.get("clock")) if e["k"] == "state" else None
            if sec is not None and (not ticks or sec != ticks[-1][1]):
                ticks.append((e["t"], sec))
        if len(ticks) < 4:
            raise AssertionError(f"the clock ticked {len(ticks)} times in {seconds} s")
        return (ticks[-1][1] - ticks[0][1]) / ((ticks[-1][0] - ticks[0][0]) / 1000)

    def change_speed(self):
        """Focuses the speed control and steps it up one with the keyboard. The select's value, the rate the player's
        clock runs at (against its own rate before) and the sound all change."""
        speeds = self.js("JSON.stringify([...document.querySelectorAll('select.player__speed option')].map(o => +o.value))")
        before = self.state()["speed"]
        steps = json.loads(speeds)
        want = steps[steps.index(float(before)) + 1]
        rate0 = self.clock_rate(6)
        self.js("document.querySelector('select.player__speed').focus()")
        time.sleep(0.3)
        if self.a.plant != "nospeed":
            ui.desktop("key", "Down")
        time.sleep(0.8)
        now = self.state()["speed"]
        if self.a.plant != "nospeed" and float(now) != want:
            ui.desktop("key", "Escape")
            raise AssertionError(f"speed {now}, wanted {want}")
        t0 = time.time() * 1000
        rate1 = self.clock_rate(6)
        level = self.rms(t0, time.time() * 1000)
        ratio = rate1 / rate0
        error = abs(ratio / (want / float(before)) - 1)
        if level < 0.003 or error > limits.STEPS["speed_ratio_error"][0]:
            raise AssertionError(f"speed {before} -> {want}: clock rate {rate0:.2f} -> {rate1:.2f} s/s, a factor of {ratio:.2f} (wanted {want / float(before):.2f}); level {level:.4f}")
        return f"speed {before} -> {now}; clock rate {rate0:.2f} -> {rate1:.2f} s/s, a factor of {ratio:.2f}; level {level:.4f}"

    def quit_mid(self):
        self.pos = self.state()["clock"]
        self.drain()
        ui.desktop("key", "alt+F4")
        end = time.time() + 20
        while self.app.running() and time.time() < end:
            self.drain()
            time.sleep(0.1)
        if self.app.running():
            raise AssertionError("the app was still running 20 s after Alt+F4")
        time.sleep(1)
        t0 = time.time() * 1000
        time.sleep(1.5)
        quiet = self.rms(t0, time.time() * 1000)
        if quiet > 0.001:
            raise AssertionError(f"sound continues after quit (level {quiet:.4f})")
        return f"quit at {self.pos}; silent afterwards"

    def open_history_row(self):
        self.app.wait(f"document.querySelectorAll('button.history__open').length > 0", 20, "History rows")
        n = self.js("document.querySelectorAll('button.history__open').length")
        self.click("History row", self.q("button.history__open"))
        self.app.wait(self.q(".opened") + " !== null", 20, "the Narration to open")
        self.app.wait(f"!/of\\s+0:00/.test(({self.q('.player__clock')}||{{innerText: ''}}).innerText)", 30, "the stored audio to load")
        self.opened_at = self.state()["clock"]
        a, b = self.seconds(self.pos), self.seconds(self.opened_at)
        limit = limits.STEPS["resume_within_s"][0]
        if a is None or b is None or abs(a - b) > limit:
            raise AssertionError(f"quit at {self.pos!r} but the Narration opened at {self.opened_at!r}")
        return f"{n} rows in History; opened the newest at {self.opened_at!r} (quit at {self.pos!r})"

    def replay(self, before):
        """Plays a stored Narration from History. It must make sound, and a whole one must make no new audio.
        Silence is a failure on every build except the ones limits.KNOWN_FAILURES names for a Narration the
        quit cut off mid-generation, which is shown as XFAIL."""
        s = self.state()
        if not before:
            raise AssertionError("the Narration stored no audio before the quit")
        whole = self.js(self.q(".player__cancel") + " === null")
        if self.a.plant == "silentreplay":
            t = time.time() * 1000  # Play never pressed
        else:
            t = self.click("Play", self.q(".player__toggle"))
        try:
            self.wait_sound(t, 15, "replay")
        except TimeoutError:
            if not whole and "silent_after_quit" in self.steps.known:
                raise KnownFailure("silent_after_quit", f"cut off mid-generation ({s['clock']}, Cancel still shown); Play made no sound in 15 s")
            raise
        self.highlight_advances(5)
        after = self.app.audio_store()
        if whole and after != before:
            raise AssertionError(f"stored audio changed: {len(before)} -> {len(after)} files")
        return f"toggle was '{s['toggle']}', clock {s['clock']}; {'whole' if whole else 'cut off mid-generation'}; {len(after)} stored audio files (was {len(before)})"

    def play_to_end(self, limit):
        """Lets a Narration play to its end."""
        ended = f"/Play again/.test(({self.q('.player__toggle')}||{{}}).getAttribute('aria-label')||'')"
        if self.results.get("stalled"):
            ended += " || /Waiting for the next part/.test(document.body.innerText)"
        self.app.wait(ended, limit, "the Narration to finish")
        time.sleep(1.0)
        return "finished"

    def export_latest(self, label):
        """Presses Export on the newest History row. The WAV it writes is what the recording is compared with."""
        before = set(glob.glob(os.path.join(EXPORTS, "*")))
        if not self.js("!!document.querySelector('button[aria-label^=Export]')"):
            self.click("sidebar", self.q("button.side__new"))
        self.click("Export", self.q("button[aria-label^=Export]"))
        end = time.time() + 120
        while time.time() < end:
            new = set(glob.glob(os.path.join(EXPORTS, "*"))) - before
            if new:
                f = sorted(new)[0]
                time.sleep(1)
                dest = os.path.join(self.a.out, f"{label}-export{os.path.splitext(f)[1]}")
                shutil.copy(f, dest)
                return dest
            time.sleep(0.5)
        raise TimeoutError("no Export file appeared in " + EXPORTS)

    def compare_with_export(self, label, a_ms, b_ms, export):
        self.rec.sync()
        mine = self.rec.window(a_ms, b_ms)
        wav, rate = compare.read_wav(export)
        wav = self.damaged(wav, rate)
        r = compare.compare(mine, ui.FS, wav, rate)
        self.results.setdefault("compare", {})[label] = r
        return r

    def damaged(self, wav, rate):
        """The Export as it is, or with the fault --plant asks for: 30 ms cut out, 10 s lost, or half the level."""
        at = len(wav) // 3
        if self.a.plant == "cut":
            return np.concatenate((wav[:at], wav[at + rate * 30 // 1000 :]))
        if self.a.plant == "lostblock":
            return np.concatenate((wav[:at], wav[at + rate * 10 :]))
        if self.a.plant == "halflevel":
            return wav * np.float32(0.5)
        return wav

    # -- scenarios -----------------------------------------------------------------------------------

    def input_name(self, n):
        """Which committed input Narration n narrates: --first for the first, the other one for the second."""
        names = list(INPUTS_BY_NAME)
        return self.a.first if n == 1 else names[1 - names.index(self.a.first)]

    def text_for(self, n):
        t = read_input(self.input_name(n))
        if self.a.scope == "short":
            t = t.strip()[:300].rsplit(" ", 1)[0] + "."
        return t

    def controls(self):
        s = self.steps
        s.run("launch the app (fresh Engine)", self.launch)
        s.run(f"pick {self.a.model}", lambda: self.pick_model(self.a.model))
        if self.a.source == "pdf":
            s.run("open the PDF", lambda: self.provide_pdf(os.path.join(INPUTS, "thesis.pdf")))
            s.run("keep the start of the imported text", self.keep_head)
        else:
            s.run("paste the check text", lambda: self.provide_text(self.text_for(1)))
        s.run("change a dial in Settings", self.change_dial)
        s.run("Narrate; first sound", lambda: self.narrate(1))
        s.run("the Narration used the changed dial", self.dial_used)
        s.run("highlight follows the voice", lambda: self.highlight_advances(8))
        if self.a.scope == "full":
            s.run("pause and play", self.pause_resume)
            s.run("seek by clicking a later word", lambda: self.seek_to_word(60))
            s.run("change speed", self.change_speed)
        self.stored = self.app.audio_store()
        s.run("quit mid-Narration", self.quit_mid)
        s.run("reopen the app", self.launch)
        s.run("open History and the Narration", self.open_history_row)
        s.run("replay: sound, highlight, no new audio", lambda: self.replay(self.stored))

    def new_narration(self, n):
        """Narration n: the composer with its text, then Narrate and the first sound."""
        s = self.steps
        s.run(f"paste text {n} ({self.input_name(n)})", lambda: self.provide_text(self.text_for(n)))
        if n == 2:
            self.stored = self.app.audio_store()
        s.run(f"Narrate {n}; first sound", lambda: self.narrate(n))
        if n == 2:
            s.run("the second Narration replayed nothing the first stored", self.nothing_replayed)

    def nothing_replayed(self):
        """What the first Narration stored is exactly as it was, so the second did not touch it. It starts on
        audio of its own only because its text shares no Block with the first (shared_blocks.py shows that)."""
        now = self.app.audio_store()
        if not self.stored:
            raise AssertionError("the first Narration stored no audio")
        changed = [p for p, v in self.stored.items() if now.get(p) != v]
        if changed:
            raise AssertionError(f"{len(changed)} stored files of the first Narration changed: {changed[:3]}")
        return f"{len(self.stored)} stored files unchanged; {len(now) - len(self.stored)} new at the second's first sound"

    def clean(self):
        """One or two Narrations (--narrations) on one Engine start, each played straight through and compared with its Export."""
        s = self.steps
        s.run("launch the app (fresh Engine)", self.launch)
        s.run(f"pick {self.a.model}", lambda: self.pick_model(self.a.model))
        for n in range(1, self.a.narrations + 1):
            if n == 2:
                s.run("New Narration", lambda: self.click("New Narration", self.q("button.side__new")) and "ok")
                self.app.wait(self.q("textarea.composer__source") + " !== null", 10, "the composer")
            self.new_narration(n)
            s.run(f"play {n} to the end", lambda: self.play_to_end(self.a.play_limit))
            self.window = (self.t_narrate, time.time() * 1000)
            x = {}
            s.run(f"Export {n}", lambda: x.setdefault("p", self.export_latest(f"n{n}")))
            s.run(f"recording {n} against its Export", lambda: self.report_compare(f"n{n}", x["p"]))

    def generated(self, limit=600):
        """Waits until the Engine has finished every Block as the page shows it: each Block of the text is either
        playable (its words are buttons) or marked skipped, and none is still plain text. Cancel is no signal, since
        it shows whenever the player is preparing or playing. The page has no element for the stream's done, so this
        is the nearest thing it shows; the last Block's message arrives just before done."""
        pending = f"""(() => {{
          const blocks = [...document.querySelectorAll('.opened__source > span.opened__block')];
          return blocks.length > 0 && blocks.every(b => b.querySelector('button.opened__block--seekable, mark.opened__skipped'));
        }})()"""
        try:
            self.app.wait(pending, limit, "every Block to be playable or skipped")
        except TimeoutError:
            states = self.js("""JSON.stringify([...document.querySelectorAll('.opened__source > span.opened__block')].map(b => b.querySelector('mark') ? 'skipped' : b.querySelector('button') ? 'ready' : 'plain'))""")
            if self.a.tolerate_stall:
                held = json.loads(states)
                self.results["stalled"] = {"states": held, "readout": self.readout()}
                return f"STALLED: {held.count('ready')} of {len(held)} Blocks reached the page after {limit:.0f} s"
            requests = self.js("""JSON.stringify(performance.getEntriesByType('resource').filter(e => /narrations/.test(e.name)).map(e => [e.name.replace(/^.*narrations/, ''), Math.round(e.startTime), Math.round(e.responseEnd), e.transferSize]).slice(-14))""")
            raise AssertionError(f"after {limit:.0f} s the Blocks read {states}; readout {self.readout()}; the page's requests (path, start ms, end ms, bytes) {requests}")
        return self.js("document.querySelectorAll('.opened__source > span.opened__block').length")

    def stop_narration(self):
        """Stops the Narration with the app's own control: Cancel while it is being generated, Pause once the
        Engine has made all of it, then New Narration if the composer has not come back. The sound must stop."""
        if self.a.stop == "wait":
            self.generated(600)
            self.click("Pause", self.q(".player__toggle"))
            how = "waited for generation to finish, then Pause"
        elif self.js(self.q(".player__cancel") + " !== null"):
            self.click("Cancel", self.q(".player__cancel"))
            how = "Cancel"
        else:
            self.click("Pause", self.q(".player__toggle"))
            how = "Pause"
        if not self.js(self.q("textarea.composer__source") + " !== null"):
            try:
                self.app.wait(self.q("textarea.composer__source") + " !== null", 5, "the composer after the stop")
            except TimeoutError:
                self.click("New Narration", self.q("button.side__new"))
                self.app.wait(self.q("textarea.composer__source") + " !== null", 30, "the composer")
                how += ", then New Narration"
        time.sleep(1.0)
        t0 = time.time() * 1000
        time.sleep(1.5)
        quiet = self.rms(t0, time.time() * 1000)
        if quiet > 0.001:
            raise AssertionError(f"sound continues after {how} (level {quiet:.4f})")
        return f"stopped with {how}; silent afterwards"

    def open_settings(self):
        """Opens the Settings panel, where the dials, the clean-up settings and the readout all are."""
        self.click("Settings", self.q("button.side__settings"))
        self.app.wait(self.q("dialog.sheet[open]") + " !== null", 5, "the Settings panel")

    def close_settings(self):
        self.click("Done", self.q("dialog.sheet[open] button.sheet__close"))
        self.app.wait(self.q("dialog.sheet[open]") + " === null", 5, "the Settings panel to close")

    def in_settings(self, read):
        """`read()` with the Settings panel open, closing it again if this call opened it."""
        opened = not self.js(self.q("dialog.sheet[open]") + " !== null")
        if opened:
            self.open_settings()
        try:
            return read()
        finally:
            if opened:
                self.close_settings()

    def readout(self):
        """The readout's rows in the Settings panel as text, by name; empty before a Narration has started."""
        return self.in_settings(lambda: json.loads(self.js("""JSON.stringify(Object.fromEntries([...document.querySelectorAll('dl.diagnostics__metrics > div')]
          .map(d => [d.querySelector('dt').innerText.trim(), d.querySelector('dd').innerText.trim()])))""")))

    def first_audio_readout(self):
        """The readout's time to first audio in seconds, waiting for it to show a number."""
        def read():
            self.app.wait("/seconds/.test(([...document.querySelectorAll('dl.diagnostics__metrics > div')].find(d => /Time to first audio/.test(d.innerText)) || {innerText: ''}).innerText)", 30, "the readout's time to first audio")
            return self.js("[...document.querySelectorAll('dl.diagnostics__metrics > div')].find(d => /Time to first audio/.test(d.innerText)).querySelector('dd').innerText.trim()")
        text = self.in_settings(read)
        self.results["narrations"][-1]["readout_first_audio_s"] = float(text.split()[0])
        return text

    def change_dial(self):
        """Opens Settings, types a new value into the Sentence pause dial, leaves it, and checks the panel now calls
        it the reader's own. The next Narration is then made with it; dial_used reads that back."""
        self.open_settings()
        field = self.q(f"#control-{DIAL}")
        self.app.wait(f"{field} !== null", 15, "the Sentence pause dial")
        preset = int(self.js(f"{field}.value"))
        new = 900 if preset != 900 else 1100
        self.click("the Sentence pause dial", field)
        self.js(f"{field}.select(); document.execCommand('insertText', false, '{new}')")
        typed = self.js(f"{field}.value")
        if typed != str(new):
            raise AssertionError(f"typed {new} into the dial and it holds {typed!r}")
        self.click("the Controls title", self.q("dialog.sheet[open] .controls__title"))  # leaving the dial saves it
        self.app.wait(f"/Your setting/.test(({field}.closest('.control') || {{innerText: ''}}).innerText)", 10, "the panel to call the dial the reader's own")
        shown = self.js(f"{field}.value")
        self.close_settings()
        self.dial_value = new
        return f"{DIAL}: preset {preset}, now {new}; the panel shows {shown} as the reader's own"

    def dial_used(self):
        """The newest Narration in the database was made with the value change_dial set."""
        found = glob.glob(os.path.join(self.app.data, "Readily", "**", "narrations.db"), recursive=True)
        if len(found) != 1:
            raise AssertionError(f"expected one narrations.db in the data folder, found {found}")
        db = sqlite3.connect(f"file:{found[0]}?mode=ro", uri=True)
        try:
            row = db.execute("SELECT controls FROM narrations ORDER BY created_at DESC, id DESC LIMIT 1").fetchone()
        finally:
            db.close()
        controls = json.loads(row[0]) if row else None
        if not controls or controls.get(DIAL) != self.dial_value:
            raise AssertionError(f"the Narration holds {controls!r}, expected {DIAL} = {self.dial_value}")
        return f"the Narration was made with {DIAL} = {controls[DIAL]}"

    def keep_blocks(self):
        """Copies the Block files the Engine wrote for this Narration out of the data folder, before the app stops."""
        src = os.path.join(self.app.data, "Readily", "narrations")
        dest = os.path.join(self.a.out, "blocks")
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(src, dest)
        files = sorted(glob.glob(os.path.join(dest, "*", "*.wav")))
        return f"{len(files)} Block files in {os.path.relpath(os.path.dirname(files[0]), dest) if files else '?'}"

    def cancel_flow(self):
        """A second Narration stopped with Cancel: the sound must stop and the composer must come back."""
        s = self.steps
        s.run("New Narration; the composer comes back", self.new_narration_click)
        s.run("paste text for the Cancel flow", lambda: self.provide_text(self.text_for(1)))
        s.run("Narrate again; first sound", lambda: self.narrate(1))
        s.run("let it sound for 3 s", lambda: time.sleep(3) or "ok")
        s.run("Cancel", self.cancel_now)

    def new_narration_click(self):
        """Presses New Narration and waits for the composer; says what the page shows instead (a Stop prompt, say)."""
        self.click("New Narration", self.q("button.side__new"))
        try:
            self.app.wait(self.q("textarea.composer__source") + " !== null", 10, "the composer")
        except TimeoutError:
            seen = self.js("(document.querySelector('dialog[open]') || document.body).innerText.replace(/\\s+/g, ' ').slice(0, 200)")
            raise AssertionError(f"no composer after New Narration; the page shows: {seen}")
        return "composer back"

    def cancel_now(self):
        self.click("Cancel", self.q(".player__cancel"))
        self.app.wait(self.q("textarea.composer__source") + " !== null", 10, "the composer after Cancel")
        time.sleep(1.0)
        t0 = time.time() * 1000
        time.sleep(1.5)
        quiet = self.rms(t0, time.time() * 1000)
        if quiet > 0.001:
            raise AssertionError(f"sound continues after Cancel (level {quiet:.4f})")
        return "Cancel: composer back, silent afterwards"

    def proof(self):
        """Milestone A: narrate pasted text, highlight, then the --flows asked for (pause, seek, speed),
        wait for the Engine to finish, keep its Block files, play to the end, and Cancel a second Narration."""
        s, flows = self.steps, set(self.a.flows.split(","))
        s.run("launch the app (fresh Engine)", self.launch)
        s.run(f"pick {self.a.model}", lambda: self.pick_model(self.a.model))
        s.run("paste the check text", lambda: self.provide_text(self.text_for(1)))
        s.run("Narrate; first sound", lambda: self.narrate(1))
        s.run("readout: time to first audio", self.first_audio_readout)
        if "highlight" in flows:
            s.run("highlight follows the voice", lambda: self.highlight_advances(8))
        if "pause" in flows:
            s.run("pause and play", self.pause_resume)
        if "seek" in flows:
            s.run("seek by clicking a later word", lambda: self.seek_to_word(60))
        if "speed" in flows:
            s.run("change speed", self.change_speed)
        s.run("the Engine finished every Block", lambda: self.generated(self.a.generated_limit))
        s.run("keep the Block files", self.keep_blocks)
        if "end" in flows:
            s.run("play to the end", lambda: self.play_to_end(self.a.play_limit))
            self.results["window_ms"] = [self.t_narrate, time.time() * 1000]
            self.results["readout_end"] = self.readout()
        if "cancel" in flows:
            self.cancel_flow()

    def timing(self):
        """One Engine start: Narration 1 to its first sound, sounding for about 10 s, stopped with the app's own
        control; Narration 2 (the other input) to its first sound. write() turns it into one JSON line each."""
        s = self.steps
        s.run("launch the app (fresh Engine)", self.launch)
        s.run(f"pick {self.a.model}", lambda: self.pick_model(self.a.model))
        self.new_narration(1)
        s.run("let it sound for 3 s", lambda: time.sleep(3) or "ok")
        s.run("stop the first Narration", self.stop_narration)
        self.new_narration(2)

    def report_compare(self, label, export):
        r = self.compare_with_export(label, *self.window, export)
        shown = json.dumps({k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items() if k in ("offset_ms", "unplayed_tail_ms", "jumps", "departures", "agreement_db", "band_db", "level_db", "max_lag_jump_ms")})
        control = [float(x) for x in self.a.control_band_db.split(",")] if self.a.control_band_db else None
        bad = limits.judge(r, self.a.model, self.input_name(int(label.lstrip("n"))), control_band_db=control)
        if bad:
            raise AssertionError("; ".join(bad) + " " + shown)
        return shown

    # -- main ------------------------------------------------------------------------------------------

    def main(self):
        a = self.a
        self.rec = ui.Recorder(os.path.join(a.out, "recording"), HERE)
        if not a.keep_data and not a.install:
            self.app.reset_data()
        time.sleep(1)
        try:
            if a.install:
                self.steps.run("launch", self.launch)
                self.steps.run(f"install {a.install}", lambda: self.install_model(a.install))
            else:
                getattr(self, a.pass_)()
        except StopIteration:
            self.screenshot("failure")
        finally:
            self.rec.stop()
            if not (a.hold_on_failure and any(r[0] == "FAIL" for r in self.steps.rows)):
                self.app.stop()
            self.write()
        return 0 if all(r[0] != "FAIL" for r in self.steps.rows) else 1

    def write(self):
        a = self.a
        for r in self.results["narrations"]:
            if r["sound_index"] is not None:
                r["click_to_first_sound_s"] = round((self.rec.wall(r["sound_index"]) - r["click_wall_ms"]) / 1000, 3)
        with open(os.path.join(a.out, "highlights.jsonl"), "w") as f:
            for e in self.app.log:
                if e["k"] in ("hl", "state", "player"):
                    e = {**e, "rec_s": self.rec_s(e["t"])}
                    f.write(json.dumps(e) + "\n")
        with open(os.path.join(a.out, "page-log.jsonl"), "w") as f:
            for e in self.app.log:
                f.write(json.dumps(e) + "\n")
        with open(os.path.join(a.out, "clicks.jsonl"), "w") as f:
            for c in self.clicks:
                f.write(json.dumps(c) + "\n")
        self.results["pause_sound_stop_s"] = getattr(self, "pause_sound_stop_s", None)
        self.results["highlight_events"] = sum(e["k"] == "hl" for e in self.app.log)
        self.results["steps"] = [list(r) for r in self.steps.rows]
        json.dump(self.results, open(os.path.join(a.out, "results.json"), "w"), indent=1)
        if a.pass_ == "timing":
            self.write_timing()

    def write_timing(self):
        """timing.jsonl: one JSON line per Narration (build, model, input, first or second, seconds, error, how many presses
        the Narrate step needed, and the length the player showed at first sound: the audio seconds the Engine had made or projected then), and the same lines on stdout. A Narration never reached has seconds null and the failed step as its error."""
        failed = next((f"{r[1]}: {r[2]}" for r in self.steps.rows if r[0] == "FAIL"), "not reached")
        by_n = {r["n"]: r for r in self.results["narrations"]}
        with open(os.path.join(self.a.out, "timing.jsonl"), "w") as f:
            for n, order in ((1, "first"), (2, "second")):
                r = by_n.get(n, {"input": self.input_name(n), "error": failed})
                line = json.dumps({"build": self.a.build, "model": self.a.model, "input": r["input"], "order": order,
                                   "seconds": r.get("click_to_first_sound_s"), "audio_length_shown_at_first_sound": r.get("length_shown"),
                                   "presses": r.get("presses"), "error": r["error"],
                                   "run": os.path.basename(self.a.out.rstrip("/"))})
                f.write(line + "\n")
                print("TIMING " + line, flush=True)


def parse():
    global THESIS_HEAD_CHARS
    p = argparse.ArgumentParser()
    p.add_argument("--build", default="main")
    p.add_argument("--model", default="kokoro", choices=MODELS)
    p.add_argument("--source", default="text", choices=("text", "pdf"))
    p.add_argument("--scope", default="full", choices=("full", "short"))
    p.add_argument("--pass", dest="pass_", default="controls", choices=("controls", "clean", "timing", "proof"))
    p.add_argument("--flows", default="highlight,pause,seek,end,cancel", help="proof pass: which flows run after Narrate (highlight, pause, seek, speed, end, cancel)")
    p.add_argument("--control-band-db", default="", help="proof pass: band_db of a native player's recording of the same Export through the same sink in this VM, comma separated; the bands are then judged against it, and band_db is still printed")
    p.add_argument("--thesis-chars", type=int, default=THESIS_HEAD_CHARS, help="how many characters of the thesis the thesis input holds, cut at a sentence end; about 16 characters make a second of speech")
    p.add_argument("--first", default="check", choices=INPUTS_BY_NAME, help="which input the first Narration narrates; the second narrates the other")
    p.add_argument("--stop", default="cancel", choices=("cancel", "wait"), help="timing pass: stop the first Narration with Cancel, or wait for its generation to finish")
    p.add_argument("--plant", choices=PLANTS, help="commit one fault on purpose, to show the step that should catch it fails")
    p.add_argument("--install", choices=MODELS)
    p.add_argument("--keep-data", action="store_true", help="keep History and stored audio from earlier runs")
    p.add_argument("--narrations", type=int, default=2, choices=(1, 2), help="clean pass: how many Narrations to play and compare; 1 plays only the --first input")
    p.add_argument("--hold-on-failure", action="store_true", help="leave the app running when a step fails, to look at it by hand")
    p.add_argument("--tolerate-stall", action="store_true", help="proof pass: when a Block never reaches the page, note it in results.json and play what the page has")
    p.add_argument("--generated-limit", type=float, default=120, help="proof pass: seconds to wait for the Engine to finish every Block")
    p.add_argument("--first-sound-timeout", type=float, default=300)
    p.add_argument("--play-limit", type=float, default=900)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    THESIS_HEAD_CHARS = a.thesis_chars
    if a.source == "pdf" and a.pass_ != "controls":
        p.error("the PDF source runs in the controls pass only")
    return a


if __name__ == "__main__":
    sys.exit(Drive(parse()).main())
