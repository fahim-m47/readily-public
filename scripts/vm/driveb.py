#!/usr/bin/env python3
"""Milestone B drive: every model, History, Export, speed, seeking and a dead Engine, as a reader does them.

Run inside the VM like drive.py. Each --scenario is one flow with its own launch, so a fault in one does
not hide the next. A step that fails is written down with its page state and a screenshot; the scenario
goes on where it can. Nothing here fixes anything: it records what a reader meets.

    driveb.py --build pr2b3 --scenario models --out DIR
    driveb.py --build pr2b3 --scenario history --make --out DIR

Scenarios: models, playexport (play a text to its end and Export it; also runs on main), history, resume,
export, speed, seek, kill, cancel, timing. Results: steps.log, results.json (with a `trace` of page samples where a
scenario sampled), the screenshots and the recording, beside drive.py's own files.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

import numpy as np

import compare
import ui
from drive import Drive, MODELS, Q, EXPORTS, INPUTS
from page import Closed

# How the page reads at one moment: every figure a reader sees around a Narration.
STATE_JS = r"""(() => {
  const q = (s) => document.querySelector(s);
  const t = (e) => (e ? e.innerText.replace(/\s+/g, ' ').trim() : null);
  const blocks = [...document.querySelectorAll('.opened__source > span.opened__block')];
  const tg = q('.player__toggle'), ex = q('button.main__export, button[aria-label^=Export]'), sc = q('input.player__scrubber');
  const cur = q('.opened button[aria-current="true"]');
  const curBlock = cur ? blocks.findIndex((b) => b.contains(cur)) : -1;
  return JSON.stringify({
    toggle: tg ? tg.getAttribute('aria-label') : null, toggleOff: tg ? tg.disabled : null,
    clock: t(q('.player__clock')), speed: q('select.player__speed') ? q('select.player__speed').value : null,
    cancel: !!q('.player__cancel'), playnow: t(q('.player__playnow')),
    problem: t(q('.player__problem')), generation: t(q('p.player__generation:not(.visually-hidden)')),
    notice: t(q('.player__notice')), line: t(q('.narration__line')),
    title: t(q('.main__title-text')), composer: !!q('textarea.composer__source'), opened: !!q('.opened'),
    blocks: blocks.length,
    ready: blocks.filter((b) => b.querySelector('button[title^="Play from"]')).length,
    pending: blocks.filter((b) => b.querySelector('button[title^="Make this part"]')).length,
    skipped: blocks.filter((b) => b.querySelector('mark.opened__skipped')).length,
    curBlock, prompt: t(q('.sheet--prompt')), gaps: t(q('.opened__gaps')),
    exportBtn: ex ? { off: ex.disabled, title: ex.title, text: t(ex) } : null,
    scrub: sc ? { max: +sc.max, value: +sc.value, off: sc.disabled, text: sc.getAttribute('aria-valuetext') } : null,
    rows: [...document.querySelectorAll('.history__row')].map((r) => t(r.querySelector('.history__open'))),
    histNotice: t(q('.history__notice')), composerNotice: t(q('.composer__notice, .composer__hint')),
  });
})()"""

GEN_DONE_JS = r"""(() => {
  const bs = [...document.querySelectorAll('.opened__source > span.opened__block')];
  return bs.length > 0 && bs.every((b) => !b.querySelector('button[title^="Make this part"]'));
})()"""


class DriveB(Drive):
    def __init__(self, a):
        super().__init__(a)
        if a.data:
            self.app.data = os.path.expanduser(a.data)
        self.results["trace"] = []
        self.new_path = a.build != "main"

    # -- reading the page -----------------------------------------------------------------------

    def st(self):
        return json.loads(self.js(STATE_JS))

    def shot(self, name):
        self.screenshot(name)

    def note(self, key, value):
        self.results.setdefault("notes", {})[key] = value

    def trace_until(self, until, seconds, every=0.2, label=""):
        """Samples the page every `every` s until `until(state)` or `seconds` pass; returns the samples."""
        out, end = [], time.time() + seconds
        while time.time() < end:
            try:
                s = self.st()
            except (Closed, OSError, RuntimeError):
                s = {"gone": True}
            s["t"] = time.time() * 1000
            out.append(s)
            self.results["trace"].append({"label": label, **s})
            if until(s):
                break
            time.sleep(every)
        return out

    def generated_b(self, limit=600):
        """Every Block is made (or marked skipped) and, on the new path, Export has turned on (the stream is done)."""
        if not self.new_path:
            return self.generated(limit)
        self.app.wait(GEN_DONE_JS, limit, "every Block to be made")
        return f"{self.st()['ready']} of {self.st()['blocks']} Blocks ready, {self.st()['skipped']} skipped"

    def thesis(self, chars):
        t = open(os.path.join(INPUTS, "thesis-source.txt")).read()[:chars]
        return t[: t.rfind(". ") + 1]

    def check_text(self):
        return open(os.path.join(INPUTS, "check-text.txt")).read()

    def new_narration_b(self, wait_composer=10):
        self.click("New Narration", self.q("button.side__new"))
        self.app.wait(self.q("textarea.composer__source") + " !== null", wait_composer, "the composer")

    def start(self, key, text, readout=False):
        """Model, text, Narrate, first sound: the reader's first minute. Returns the seconds to first sound."""
        self.pick_model(key)
        self.provide_text(text)
        n = len(self.results["narrations"]) + 1
        r = self.narrate(1)
        self.results["narrations"][-1]["n"] = n
        self.results["narrations"][-1]["model"] = key
        self.results["narrations"][-1]["chars"] = len(text)
        return r

    def window_rms(self, seconds):
        t0 = time.time() * 1000
        time.sleep(seconds)
        return self.rms(t0, time.time() * 1000)

    def set_speed_key(self, key):
        """Focuses the speed control and presses a key on it (Home is the first choice, End the last, Down the next)."""
        self.js("document.querySelector('select.player__speed').focus()")
        time.sleep(0.3)
        ui.desktop("key", key)
        time.sleep(0.8)
        return self.st()["speed"]

    def engine_pids(self):
        """(pid, command) of every process in the app's unit, so the Engine can be told from the shell and its helpers."""
        cg = subprocess.run(["systemctl", "--user", "show", self.app.unit, "-p", "ControlGroup", "--value"], capture_output=True, text=True).stdout.strip()
        procs = open(f"/sys/fs/cgroup{cg}/cgroup.procs").read().split()
        rows = []
        for pid in procs:
            try:
                cmd = open(f"/proc/{pid}/cmdline").read().replace("\0", " ").strip()
                ppid = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1]
            except OSError:
                continue
            rows.append((int(pid), int(ppid), cmd))
        return rows

    # -- scenarios ------------------------------------------------------------------------------

    def models(self):
        """1. A Narration with each runnable model: first sound, Blocks made, any failure text. Then the models the VM cannot run."""
        s = self.steps
        s.run("launch the app (fresh Engine)", self.launch)
        s.run("model menu: every Catalog entry", self.menu_rows)
        for key in self.a.models.split(","):
            if not s.run(f"{key}: Narrate to every Block made", lambda key=key: self.one_model(key), fatal=False):
                self.shot(f"fail-{key}")
                s.run(f"{key}: relaunch after a failure", self.launch, fatal=False)
        s.run("an MLX-only model: what the reader meets", self.pick_unrunnable, fatal=False)

    def menu_rows(self):
        self.click("model pill", self.q("button.model-menu__pill"))
        self.app.wait(self.q(".model-menu__list") + " !== null", 5, "the model menu")
        rows = json.loads(self.js("JSON.stringify([...document.querySelectorAll('.model-menu__row')].map(r => ({text: r.innerText.replace(/\\s+/g, ' ').trim(), unrunnable: r.className.includes('unrunnable'), installed: !!r.querySelector('button[aria-label^=\"Delete\"]')})))"))
        self.note("menu_rows", rows)
        self.shot("model-menu")
        self.click("model pill", self.q("button.model-menu__pill"))
        return f"{len(rows)} entries: " + "; ".join(f"{r['text'][:40]} [{'cannot run here' if r['unrunnable'] else 'installed' if r['installed'] else 'not installed'}]" for r in rows)

    def one_model(self, key):
        got = self.start(key, self.check_text())
        r = self.results["narrations"][-1]
        self.first_audio_readout()
        done = self.generated_b(self.a.generated_limit)
        ro = self.readout()
        s = self.st()
        self.results.setdefault("models", {})[key] = {"click_to_first_sound_s": None, "readout": ro, "state": s, "first": got}
        self.shot(f"model-{key}")
        self.new_narration_b()
        return f"{got}; {done}; readout {ro}; problem {s['problem']!r}; line {s['line']!r}; gaps {s['gaps']!r}"

    def pick_unrunnable(self):
        self.click("model pill", self.q("button.model-menu__pill"))
        self.app.wait(self.q(".model-menu__list") + " !== null", 5, "the model menu")
        row = "[...document.querySelectorAll('.model-menu__row--unrunnable')][0]"
        name = self.js(f"({row}).innerText.replace(/\\s+/g, ' ').trim()")
        pick = f"({row}).querySelector('.model-menu__pick')"
        self.click("an MLX-only model", pick if self.js(f"!!{pick}") else row)
        time.sleep(1.0)
        self.shot("unrunnable-picked")
        seen = self.js("document.body.innerText.replace(/\\s+/g, ' ').slice(0, 700)")
        return f"clicked {name!r}; page then reads: {seen}"

    def playexport(self):
        """Narrates a text, plays it to its end, Exports it and compares the recording with the Export. Runs on main too."""
        s = self.steps
        text = open(self.a.text_file).read() if self.a.text_file else self.check_text()
        s.run("launch the app (fresh Engine)", self.launch)
        s.run(f"{self.a.model}: Narrate; first sound", lambda: self.start(self.a.model, text))
        s.run("readout: time to first audio", self.first_audio_readout, fatal=False)
        if self.new_path:
            s.run("every Block made", lambda: self.generated_b(self.a.generated_limit))
            s.run("keep the Block files", self.keep_blocks)
        s.run("play to the end", lambda: self.play_to_end(self.a.play_limit))
        self.window = (self.t_narrate, time.time() * 1000)
        self.results["readout_end"] = self.readout() or None
        x = {}
        s.run("Export", lambda: x.setdefault("p", self.export_latest("n1")))
        s.run("recording against its Export", lambda: self.show_compare("n1", x["p"]), fatal=False)

    def export_latest(self, label):
        before = set(glob.glob(os.path.join(EXPORTS, "*")))
        sel = "button.main__export, button[aria-label^=Export]"
        if not self.js(f"!!document.querySelector({Q(sel)})"):
            self.click("sidebar", self.q("button.side__new"))
        self.click("Export", self.q(sel))
        end = time.time() + 180
        while time.time() < end:
            new = set(glob.glob(os.path.join(EXPORTS, "*"))) - before
            if new:
                f = sorted(new)[0]
                time.sleep(1)
                dest = os.path.join(self.a.out, f"{label}-export{os.path.splitext(f)[1]}")
                shutil.copy(f, dest)
                self.note(f"{label}_export_notice", self.st().get("notice"))
                return dest
            time.sleep(0.5)
        raise TimeoutError("no Export file appeared in " + EXPORTS)

    def show_compare(self, label, export):
        r = self.compare_with_export(label, *self.window, export)
        return json.dumps({k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items() if k in ("offset_ms", "unplayed_tail_ms", "jumps", "departures", "agreement_db", "band_db", "level_db", "max_lag_jump_ms")})

    # -- History ----------------------------------------------------------------------------------

    def rows_js(self, i):
        return f"document.querySelectorAll('button.history__open')[{i}]"

    def history(self):
        """3. History (--make first makes three rows): open a row (paused), Play, finish, replay; move between rows; delete a row."""
        s = self.steps
        s.run("launch", self.launch)
        if self.a.make:
            for key, n in (("kokoro", 0), ("kitten", 1), ("supertonic66", 2)):
                text = self.thesis(1200)[n * 300 : n * 300 + 300].strip().rsplit(" ", 1)[0] + "."
                s.run(f"make row {n + 1}: {key}", lambda key=key, text=text: self.start(key, text))
                s.run("every Block made", lambda: self.generated_b(300))
                s.run("play to the end", lambda: self.play_to_end(300))
                s.run("New Narration", self.new_narration_b)
        s.run("History rows", self.list_rows)
        s.run("open the first row: paused at its saved place", lambda: self.open_row(0))
        s.run("Play; sound", self.play_row)
        s.run("play it to the end", lambda: self.play_to_end(300))
        s.run("replay from Play again", self.replay_b)
        s.run("move to row 2 while row 1 is on screen", lambda: self.move_to(1))
        s.run("move to row 3 straight after, without playing row 2", lambda: self.move_to(2))
        s.run("New Narration from an opened-only row", lambda: self.new_and_back())
        s.run("delete the last row: two presses", self.delete_row)

    def list_rows(self):
        self.app.wait("document.querySelectorAll('button.history__open').length > 0", 30, "History rows")
        st = self.st()
        self.shot("history-rows")
        return f"{len(st['rows'])} rows: {st['rows']}; notice {st['histNotice']!r}"

    def open_row(self, i):
        self.click(f"History row {i}", self.rows_js(i))
        self.app.wait(self.q(".opened") + " !== null", 20, "the Narration to open")
        time.sleep(1.5)
        st = self.st()
        self.shot(f"opened-row{i}")
        quiet = self.window_rms(1.5)
        if st["prompt"]:
            raise AssertionError(f"a prompt came up: {st['prompt']!r}")
        return f"toggle {st['toggle']!r} (disabled {st['toggleOff']}), clock {st['clock']}, blocks {st['ready']} ready / {st['pending']} pending / {st['skipped']} skipped, speed {st['speed']}, silent level {quiet:.5f}, line {st['line']!r}, problem {st['problem']!r}"

    def play_row(self):
        t = self.click("Play", self.q(".player__toggle"))
        first = {}
        samples = self.trace_until(lambda s: s.get("toggle") == "Pause" or s.get("problem"), 20, label="play-row")
        self.wait_sound(t, 180, "Play on a History row")
        st = self.st()
        self.shot("row-playing")
        return f"sound {(self.rec.wall(self.sound_index) - t) / 1000:.1f} s after Play; toggle {st['toggle']!r}, clock {st['clock']}, generation {st['generation']!r}, ready {st['ready']}/{st['blocks']}"

    def replay_b(self):
        t = self.click("Play again", self.q(".player__toggle"))
        self.wait_sound(t, 60, "replay")
        self.highlight_advances(5)
        return f"sound {(self.rec.wall(self.sound_index) - t) / 1000:.1f} s after Play again; clock {self.st()['clock']}"

    def move_to(self, i):
        before = self.st()
        self.click(f"History row {i}", self.rows_js(i))
        time.sleep(1.5)
        st = self.st()
        if st["prompt"]:
            self.shot(f"prompt-row{i}")
            raise AssertionError(f"a prompt came up moving to row {i}: {st['prompt']!r}")
        if st["title"] == before["title"]:
            raise AssertionError(f"the title did not change: {st['title']!r}")
        return f"title {before['title']!r} -> {st['title']!r}; toggle {st['toggle']!r}, clock {st['clock']}, no prompt"

    def new_and_back(self):
        self.new_narration_b(5)
        if self.st()["prompt"]:
            raise AssertionError("a prompt came up")
        return "composer back, no prompt"

    def delete_row(self):
        n = len(self.st()["rows"])
        i = n - 1
        d = f"document.querySelectorAll('button.history__delete')[{i}]"
        self.click("Delete", d)
        time.sleep(0.4)
        armed = self.js(f"({d}).getAttribute('aria-label')")
        mid = len(self.st()["rows"])
        self.click("Delete again", d)
        time.sleep(1.5)
        after = self.st()
        if len(after["rows"]) != n - 1:
            raise AssertionError(f"rows {n} -> {len(after['rows'])} after two presses (armed label {armed!r})")
        return f"{n} rows -> {len(after['rows'])}; after the first press the button read {armed!r} and {mid} rows stayed"

    def resume(self):
        """3 (last). A Narration is quit mid-way; the app reopens; its row opens where it was and Play finishes it."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("kokoro: Narrate a long text", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("sound for 20 s", lambda: self.highlight_advances(20))
        s.run("quit mid-Narration", self.quit_b)
        s.run("reopen the app", self.launch)
        s.run("open the newest row", lambda: self.open_row(0))
        s.run("Play; sound", self.play_row)
        s.run("the rest is made", lambda: self.generated_b(self.a.generated_limit))
        s.run("play to the end", lambda: self.play_to_end(self.a.play_limit))

    def quit_b(self):
        st = self.st()
        self.pos = st["clock"]
        self.note("quit_state", st)
        self.drain()
        ui.desktop("key", "alt+F4")
        end = time.time() + 20
        while self.app.running() and time.time() < end:
            time.sleep(0.2)
        if self.app.running():
            raise AssertionError("the app was still running 20 s after Alt+F4")
        return f"quit at {self.pos}; Blocks {st['ready']} ready / {st['pending']} pending"

    # -- Export -----------------------------------------------------------------------------------

    def export(self):
        """4. The Export button mid-way and after done; the file; what Linux shows and the user agent."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("user agent and Export on the first screen", lambda: self.js("navigator.userAgent"))
        s.run("kokoro: Narrate a long text", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("Export mid-way is disabled", self.export_midway)
        s.run("every Block made", lambda: self.generated_b(self.a.generated_limit))
        s.run("Export is enabled; the menu is one button", self.export_menu)
        x = {}
        s.run("Export", lambda: x.setdefault("p", self.export_latest("x1")))
        s.run("the file", lambda: self.wav_facts(x["p"]))
        s.run("pending Blocks 0 and the notice", lambda: f"notice {self.st()['notice']!r}")

    def export_midway(self):
        st = self.st()
        if st["exportBtn"] is None:
            raise AssertionError("no Export button on the Narration")
        self.shot("export-midway")
        if not st["exportBtn"]["off"]:
            raise AssertionError(f"Export enabled while {st['pending']} Blocks are still pending: {st['exportBtn']}")
        return f"disabled with {st['ready']} ready / {st['pending']} pending; title {st['exportBtn']['title']!r}"

    def export_menu(self):
        st = self.st()
        self.shot("export-ready")
        if st["exportBtn"] is None or st["exportBtn"]["off"]:
            raise AssertionError(f"Export not enabled: {st['exportBtn']}")
        return f"enabled: {st['exportBtn']}; user agent {self.js('navigator.userAgent')}; choices after a click: see Export step"

    def wav_facts(self, path):
        pcm, rate = compare.read_wav(path)
        return f"{os.path.basename(path)}: {rate} Hz, {len(pcm) / rate:.2f} s, peak {float(np.abs(pcm).max()):.3f}, {os.path.getsize(path)} bytes"

    # -- speed ------------------------------------------------------------------------------------

    def speed(self):
        """5. A speed chosen, the app restarted, the speed kept."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("speed before", lambda: self.speed_of_first_row())
        s.run("kokoro: Narrate", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("every Block made", lambda: self.generated_b(self.a.generated_limit))
        s.run(f"set the speed with the keys ({self.a.speed_keys})", lambda: self.press_keys(self.a.speed_keys))
        s.run("clock runs at the new rate", lambda: f"{self.clock_rate(6):.2f} s per s; level {self.window_rms(0.5):.4f}")
        s.run("quit", self.quit_b)
        s.run("reopen", self.launch)
        s.run("open the newest row and read its speed", lambda: self.open_row(0))
        s.run("speed after restart", lambda: f"speed {self.st()['speed']}")

    def press_keys(self, keys):
        self.js("document.querySelector('select.player__speed').focus()")
        time.sleep(0.3)
        for k in keys.split(","):
            ui.desktop("key", k)
            time.sleep(0.5)
        time.sleep(0.5)
        return f"speed now {self.st()['speed']}"

    def speed_of_first_row(self):
        st = self.st()
        return f"composer up; rows {len(st['rows'])}"

    def speedread(self):
        """Where the saved speed shows: on an opened row, after Play on it, and on a new Narration."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("open the first row", lambda: self.open_row(0))
        s.run("Play on the opened row; speed shown", lambda: self.play_row() + f"; speed {self.st()['speed']}")
        s.run("New Narration; kokoro; Narrate; speed shown", self.new_and_narrate)

    def new_and_narrate(self):
        """New Narration (answering the Still generating prompt with its stop button when it comes up), then a short Narration."""
        self.click("New Narration", self.q("button.side__new"))
        time.sleep(1.0)
        st = self.st()
        if st["prompt"]:
            self.note("prompt_on_new", st["prompt"])
            self.shot("prompt-on-new")
            self.click("Stop and continue", self.q("button.sheet__stop"))
        self.app.wait(self.q("textarea.composer__source") + " !== null", 20, "the composer")
        self.start("kokoro", self.check_text()[:300].rsplit(" ", 1)[0] + ".")
        return f"prompt {st['prompt']!r}; speed {self.st()['speed']}"

    def set_speed_to(self, want):
        """Presses Home on the speed control, then Down until it reads `want`."""
        got = self.set_speed_key("Home")
        for _ in range(12):
            if float(got) == float(want):
                break
            got = self.set_speed_key("Down")
        return f"speed now {got}"

    def extremes(self):
        """5. 0.5x and 3x play: the clock's rate and the level, on a Narration that is fully made."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("kokoro: Narrate", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("every Block made", lambda: self.generated_b(self.a.generated_limit))
        for key, want in (("Home", 0.5), ("End", 3.0)):
            s.run(f"speed {want}", lambda key=key, want=want: self.at_speed(key, want), fatal=False)

    def fast(self):
        """3x again, with the clock sampled every 0.25 s, to see whether it runs steadily short of 3 s per s."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("kokoro: Narrate", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("every Block made", lambda: self.generated_b(self.a.generated_limit))
        s.run("seek to the start", lambda: self.click("rewind", self.q("button[aria-label*=Back], button[aria-label*=ack]")) and "")
        s.run("speed 3", lambda: self.set_speed_key("End"))
        s.run("clock samples", self.clock_samples)
        s.run("play to the end at 3x; whole-Narration rate", self.whole_rate)

    def whole_rate(self):
        """Audio seconds the clock says remain, over the wall seconds the player took to finish them."""
        st = self.st()
        p0, n = (self.seconds(st["clock"]), self.seconds(st["clock"].split(" of ")[1]))
        t0 = time.time()
        self.play_to_end(300)
        t1 = time.time() - 1.0
        return f"clock {st['clock']} at 3x: {n - p0} s left finished in {t1 - t0:.1f} s wall = {(n - p0) / (t1 - t0):.2f} s per s; speed {self.st()['speed']}"

    def clock_samples(self):
        end = time.time() + 12
        pts = []
        while time.time() < end:
            st = self.st()
            pts.append((time.time(), self.seconds(st["clock"]), st["toggle"], st["line"]))
            time.sleep(0.25)
        first = next(p for p in pts if p[1] is not None)
        last = pts[-1]
        mid = [(round(p[0] - first[0], 1), p[1], p[2]) for p in pts[::6]]
        return f"{(last[1] - first[1]) / (last[0] - first[0]):.2f} s per s overall; samples {mid}"

    def at_speed(self, key, want):
        got = self.set_speed_key(key)
        t0 = time.time() * 1000
        rate = self.clock_rate(8)
        level = self.rms(t0, time.time() * 1000)
        self.shot(f"speed-{want}")
        st = self.st()
        if float(got) != want or abs(rate / want - 1) > 0.1 or level < 0.003:
            raise AssertionError(f"speed {got}, clock {rate:.2f} s/s (wanted {want}), level {level:.4f}, toggle {st['toggle']!r}, generation {st['generation']!r}")
        return f"speed {got}: clock {rate:.2f} s per s, level {level:.4f}"

    # -- seeking ----------------------------------------------------------------------------------

    def seek(self):
        """6. Click a pending Block, then drag the scrubber into text not made yet: the bar says preparing and sound starts there."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("kokoro: Narrate a long text", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("a pending Block exists", self.some_pending)
        s.run("click the last pending Block", lambda: self.click_pending(-1))
        s.run("drag the scrubber to 90 %", lambda: self.drag_scrubber(0.9))
        s.run("let it finish", lambda: self.generated_b(self.a.generated_limit), fatal=False)

    def dom(self):
        """What the first and the last Block look like in the DOM while most are pending."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("kokoro: Narrate a long text", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("DOM", lambda: self.js("""JSON.stringify([...document.querySelectorAll('.opened__source > span.opened__block')].filter((b, i, a) => i < 3 || i == a.length - 1).map(b => b.outerHTML.slice(0, 400)))"""))
        s.run("pending buttons", lambda: self.js("""JSON.stringify([...document.querySelectorAll('button[title^="Make this part"]')].map(b => [b.className, b.getBoundingClientRect().height, getComputedStyle(b).display, b.innerText.slice(0, 30)]).slice(0, 5))"""))

    def some_pending(self):
        st = self.st()
        if st["pending"] < 3:
            raise AssertionError(f"only {st['pending']} pending Blocks")
        return f"{st['ready']} ready, {st['pending']} pending of {st['blocks']}; scrubber {st['scrub']}"

    def click_pending(self, which):
        btn = f"[...document.querySelectorAll('.opened__source > span.opened__block button[title^=\"Make this part\"]')].at({which})"
        n = self.js(f"[...document.querySelectorAll('.opened__source > span.opened__block')].findIndex(b => b.contains({btn}))")
        before = self.st()
        self.js(f"({btn}).querySelector('.opened__words').scrollIntoView({{block: 'center'}})")
        time.sleep(0.6)
        self.note(f"pending_{n}_rect", self.js(f"JSON.stringify(({btn}).querySelector('.opened__words').getBoundingClientRect())"))
        t = self.click(f"pending Block {n}", f"(() => {{ const w = ({btn}).querySelector('.opened__words'); const r = [...w.getClientRects()].pop(); return {{getBoundingClientRect: () => r}}; }})()", still=False)
        return self.watch_seek(t, n, before)

    def watch_seek(self, t, block, before):
        samples = self.trace_until(lambda s: s.get("curBlock") == block and s.get("toggle") == "Pause" and not s.get("generation"), 90, every=0.15, label=f"seek-{block}")
        saw = [s for s in samples if s.get("generation") or (s.get("line") and "prepar" in s["line"].lower())]
        try:
            self.wait_sound(t, 60, "the seek")
            sound = (self.rec.wall(self.sound_index) - t) / 1000
        except TimeoutError:
            sound = None
        st = self.st()
        self.shot(f"seek-{block}")
        first = saw[0] if saw else None
        said = sorted({(s.get("generation") or "") + " | " + (s.get("line") or "") for s in saw})[:4]
        if first is None:
            raise AssertionError(f"the bar never said preparing (states: {samples[:3]}); sound after {sound}")
        if sound is None or st["curBlock"] != block:
            raise AssertionError(f"sound {sound}, current Block {st['curBlock']} (wanted {block}); said {said}")
        return f"click on Block {block}: bar said {said} for {(samples[-1]['t'] - t) / 1000:.1f} s; sound {sound:.1f} s after the click; current Block {st['curBlock']}, clock {st['clock']}, ready {st['ready']}/{st['blocks']}"

    def drag_scrubber(self, frac):
        r = json.loads(self.js("JSON.stringify((() => { const e = document.querySelector('input.player__scrubber'); const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height, +e.value, +e.max]; })())"))
        x, y, w, h, value, mx = r
        ox, oy = self.app.offset
        x0 = x + w * (value / mx if mx else 0) + ox
        x1 = x + w * frac + ox
        y0 = y + h / 2 + oy
        before = self.st()
        self.drain()
        ui.desktop("drag", round(x0), round(y0), round(x1), round(y0))
        t = time.time() * 1000
        time.sleep(0.5)
        st = self.st()
        pend = f"pending {st['pending']} of {st['blocks']}"
        samples = self.trace_until(lambda s: s.get("toggle") == "Pause" and not s.get("generation"), 90, every=0.15, label="drag")
        saw = sorted({(s.get("generation") or "") + " | " + (s.get("line") or "") for s in samples if s.get("generation")})[:4]
        try:
            self.wait_sound(t, 60, "the drag")
            sound = (self.rec.wall(self.sound_index) - t) / 1000
        except TimeoutError:
            sound = None
        after = self.st()
        self.shot("drag")
        if not saw:
            raise AssertionError(f"the bar never said preparing after the drag; scrubber {before['scrub']} -> {after['scrub']}; sound {sound}")
        if sound is None:
            raise AssertionError(f"no sound after the drag; said {saw}")
        return f"drag {x0:.0f}->{x1:.0f}: scrubber {before['scrub']} -> {after['scrub']}; {pend} at release; bar said {saw}; sound {sound:.1f} s after release; current Block {after['curBlock']}"

    # -- a dead Engine ----------------------------------------------------------------------------

    def kill(self):
        """7. The Engine is killed mid-Narration: what the reader sees and hears, and how long until sound or a message."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("kokoro: Narrate a long text", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("sound for 8 s", lambda: self.highlight_advances(8))
        s.run("kill the Engine", self.kill_engine)

    def kill_engine(self):
        procs = self.engine_pids()
        self.note("processes_before", procs)
        mine = [p for p in procs if "bin/python" in p[2] and "readily-engine" in p[2]]
        if not mine:
            raise AssertionError(f"no Engine process found in {procs}")
        top = min(mine, key=lambda p: p[0])
        logs0 = self.engine_logs()
        pids = [p[0] for p in mine]
        t_kill = time.time() * 1000
        before = self.st()
        for pid in pids:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        self.drain()
        samples = self.trace_until(lambda s: False, self.a.watch, every=0.25, label="kill")
        changes, last = [], None
        for sm in samples:
            key = (sm.get("toggle"), sm.get("line"), sm.get("problem"), sm.get("generation"), sm.get("notice"), sm.get("prompt"), sm.get("composer"), sm.get("ready"), sm.get("pending"), sm.get("cancel"))
            if key != last:
                changes.append(f"+{(sm['t'] - t_kill) / 1000:.1f}s toggle={sm.get('toggle')!r} line={sm.get('line')!r} problem={sm.get('problem')!r} gen={sm.get('generation')!r} ready={sm.get('ready')}/{sm.get('blocks')} cancel={sm.get('cancel')} composer={sm.get('composer')}")
                last = key
        t0 = t_kill
        quiet_at = back_at = None
        self.rec.sync()
        heard = self.rec.window(t_kill, time.time() * 1000)
        step = ui.FS // 10
        for k in range(0, max(len(heard) - step, 0), step // 2):
            loud = float(np.abs(heard[k : k + step]).max()) >= 0.001
            if quiet_at is None and not loud:
                quiet_at = k / ui.FS
            elif quiet_at is not None and loud:
                back_at = k / ui.FS
                break
        after_procs = self.engine_pids()
        logs1 = self.engine_logs()
        self.note("processes_after", after_procs)
        self.note("log_delta", logs1[len(logs0):][-4000:] if logs1.startswith(logs0) else logs1[-4000:])
        self.shot("after-kill")
        final = self.st()
        new = [p for p in after_procs if "bin/python" in p[2] and "readily-engine" in p[2]]
        return (f"killed pids {pids} ({len(mine)} procs) with {before['ready']}/{before['blocks']} Blocks ready, clock {before['clock']}; sound stopped {quiet_at if quiet_at is None else round(quiet_at, 1)} s after and came back {back_at if back_at is None else round(back_at, 1)} s after; "
                f"engine procs after: {[p[0] for p in new]}; page changes: {changes[:14]}; final: toggle {final.get('toggle')!r} line {final.get('line')!r} problem {final.get('problem')!r} ready {final.get('ready')}/{final.get('blocks')}")

    def engine_logs(self):
        text = ""
        for f in sorted(glob.glob(os.path.join(self.app.data, "Readily", "logs", "*"))):
            try:
                text += f"== {os.path.basename(f)}\n" + open(f, errors="replace").read()[-6000:]
            except OSError:
                pass
        return text

    def kill_resume(self):
        """After the kill: the reader presses Play (or New Narration) and what then happens."""
        st = self.st()
        return f"state {st}"

    # -- cancel -----------------------------------------------------------------------------------

    def cancel(self):
        """9. Cancel while the Engine is still generating: Cancel is shown, sound stops, the composer comes back with its text."""
        s = self.steps
        s.run("launch", self.launch)
        s.run("kokoro: Narrate a long text", lambda: self.start("kokoro", self.thesis(self.a.chars)))
        s.run("cancel_shown: Cancel is on the player while generating", self.cancel_shown)
        s.run("sound for 4 s", lambda: time.sleep(4) or "ok")
        s.run("press Cancel", self.cancel_b)
        s.run("the next Narration starts clean", self.after_cancel, fatal=False)

    def cancel_shown(self):
        st = self.st()
        if not st["cancel"]:
            raise AssertionError(f"no Cancel button; state {st}")
        return f"Cancel shown with {st['ready']} ready / {st['pending']} pending; toggle {st['toggle']!r}"

    def cancel_b(self):
        t = self.click("Cancel", self.q(".player__cancel"))
        samples = self.trace_until(lambda s: s.get("composer"), 20, label="cancel")
        st = self.st()
        if not st["composer"]:
            self.shot("cancel-fail")
            raise AssertionError(f"no composer after Cancel: {st}")
        text_back = self.js("document.querySelector('textarea.composer__source').value.length")
        time.sleep(1.0)
        quiet = self.window_rms(1.5)
        self.shot("cancel-done")
        if quiet > 0.001:
            raise AssertionError(f"sound continues after Cancel (level {quiet:.4f})")
        return f"composer back {(samples[-1]['t'] - t) / 1000:.1f} s after the press with {text_back} characters in it; silent (level {quiet:.5f}); sidebar rows {len(st['rows'])}"

    def after_cancel(self):
        st = self.st()
        self.click("Narrate", self.q("button.composer__narrate"))
        self.app.wait(self.q(".opened") + " !== null", 30, "the Narration view")
        self.wait_sound(time.time() * 1000, 60, "a Narration after Cancel")
        st = self.st()
        return f"second Narration sounds; clock {st['clock']}; ready {st['ready']}/{st['blocks']}"

    # -- numbers ----------------------------------------------------------------------------------

    def timing(self):
        """10. One Narration on a cold data folder: click to first sound (heard), the readout's first audio and throughput once made."""
        s = self.steps
        text = self.check_text() if not self.a.text_file else open(self.a.text_file).read()
        s.run("launch", self.launch)
        s.run(f"{self.a.model}: Narrate; first sound", lambda: self.start(self.a.model, text))
        s.run("readout: first audio", self.first_audio_readout)
        s.run("every Block made", lambda: self.generated_b(self.a.generated_limit))
        s.run("readout at the end", lambda: json.dumps(self.record_readout()))

    def record_readout(self):
        ro = self.readout()
        self.results["readout_final"] = ro
        return ro

    # -- main -------------------------------------------------------------------------------------

    def main(self):
        self.a.pass_ = self.a.scenario
        return super().main()


def parse():
    p = argparse.ArgumentParser()
    p.add_argument("--build", default="pr2b3")
    p.add_argument("--data", default="", help="data folder (default ~/rd/data/BUILD)")
    p.add_argument("--scenario", required=True)
    p.add_argument("--model", default="kokoro", choices=MODELS)
    p.add_argument("--models", default="kokoro,kitten,supertonic66,supertonic99")
    p.add_argument("--text-file", default="")
    p.add_argument("--chars", type=int, default=4000, help="characters of the thesis for long Narrations")
    p.add_argument("--speed-keys", default="Down,Down,Down")
    p.add_argument("--make", action="store_true", help="history: make three Narrations first")
    p.add_argument("--watch", type=float, default=40)
    p.add_argument("--keep-data", action="store_true")
    p.add_argument("--generated-limit", type=float, default=600)
    p.add_argument("--first-sound-timeout", type=float, default=300)
    p.add_argument("--play-limit", type=float, default=900)
    p.add_argument("--control-band-db", default="")
    p.add_argument("--hold-on-failure", action="store_true")
    p.add_argument("--out", required=True)
    a = p.parse_args()
    a.source, a.scope, a.pass_, a.first, a.plant, a.install = "text", "full", a.scenario, "check", None, None
    a.narrations, a.tolerate_stall, a.flows, a.stop, a.thesis_chars = 1, False, "", "cancel", 6000
    return a


if __name__ == "__main__":
    sys.exit(DriveB(parse()).main())
