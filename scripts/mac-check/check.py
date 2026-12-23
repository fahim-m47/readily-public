#!/usr/bin/env python3
"""The Mac check for PR 2. Run it through ../mac-check.sh, which installs what it needs.

It narrates the fixed thesis (11,000 characters of the committed fixture, about ten minutes of Kokoro) in
cells: a quiet machine, then 4 and 8 busy threads that the script starts and stops by PID. Each Narration is
played by Readily's own player (src/player) in a WKWebView, the web engine the app's window uses, against a
scratch Engine on a copy of the models. Nothing in the owner's data folder is written.

What each figure can show on macOS is printed in the report, per figure. The short version: macOS cannot
record what an app plays without a loopback driver, and the player's own log saw none of the Linux drops, so a
clean player log is no proof of clean sound. The evidence that can see a drop is the unified log's CoreAudio
lines and the owner's ear.

    ./scripts/mac-check.sh                                  the whole check
    ./scripts/mac-check.sh --ear "quiet=clean,busy8=clicks"  adds ear answers to the last report, no rerun
    ./scripts/mac-check.sh --runs 5                          every cell five times, alternating
    ./scripts/mac-check.sh --self-test                       plants faults in the analyser's input
"""

import argparse
import datetime
import http.server
import json
import os
import platform
import re
import secrets
import select
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
STORE = Path.home() / "readily-check-mac"
PAGE_PORT = 1420  # the one browser origin the Engine admits with READILY_ENGINE_ALLOW_DEV_ORIGIN=1
MODEL, VOICE, RATE = "kokoro:82m", "af_heart", 24000
THESIS_CHARS = 11000  # what the VM proof narrated
THESIS = REPO / "engine/tests/fixtures/narration/thesis-source.txt"
CELLS = {"quiet": 0, "busy4": 4, "busy8": 8}
EAR_CELLS = ("quiet", "busy8")
EAR_SECONDS = 180
AUDIO_SECONDS = 580  # what the proof's Narration came to; only used for the time estimate
CELL_DEADLINE = 40 * 60
STALL_GAP = 0.05  # seconds of silence between two scheduled Blocks that count as a gap
MAX_POST = 8 * 2**20  # the most bytes the page server reads from one POST
ENGINE_START = 180  # seconds the Engine gets to answer /health
DOWNLOAD_LIMIT = 3600  # seconds a model download gets
OVERLOAD = re.compile(r"overload|skipping cycle|glitch|overrun|underrun|dropout|xrun|missed deadline", re.I)
LOG_PREDICATE = 'process == "coreaudiod" OR process == "readily-check-host" OR process BEGINSWITH "com.apple.WebKit"'
NO_LOG = {"lines": 0, "hits": 0, "examples": [], "read": False}


class CellError(RuntimeError):
    """A failure inside one cell. It is recorded against that cell and the check goes on."""


def say(text: str) -> None:
    print(f"[{datetime.datetime.now():%H:%M:%S}] {text}", flush=True)


def fail(text: str) -> None:
    print(f"MAC-CHECK FAILED: {text}", flush=True)
    sys.exit(1)


# ---- analysis: pure functions of the rows the page posts and the log lines the unified log gave -------------


def buffering_episodes(rows: list[dict]) -> tuple[int, float]:
    """Entries into `buffering` after the first `playing`, and the seconds spent there."""
    states = [r for r in rows if r.get("k") == "state"]
    started = next((i for i, r in enumerate(states) if r["kind"] == "playing"), None)
    if started is None:
        return 0, 0.0
    count, seconds = 0, 0.0
    for before, after in zip(states[started:], states[started + 1 :] + [{"kind": "end", "t": states[-1]["t"]}], strict=True):
        if before["kind"] == "buffering":
            count += 1
            seconds += (after["t"] - before["t"]) / 1000
    return count, seconds


def schedule_gaps(rows: list[dict]) -> list[float]:
    """Silence the player itself scheduled: seconds between a Block's end and the next Block's start, over STALL_GAP."""
    plays = sorted((r for r in rows if r.get("k") == "player" and r.get("kind") == "scheduled"), key=lambda r: r["at"])
    return [
        nxt["at"] - (prev["at"] + prev["seconds"])
        for prev, nxt in zip(plays, plays[1:], strict=False)
        if nxt["at"] - (prev["at"] + prev["seconds"]) > STALL_GAP
    ]


def analyse_rows(rows: list[dict]) -> dict:
    """Every figure of one run that comes from the page. Missing figures are None, never zero."""
    player = [r for r in rows if r.get("k") == "player"]
    blocks = [r for r in rows if r.get("k") == "block"]
    ready = [b for b in blocks if b["state"]["kind"] == "ready"]
    making = [b for b in blocks if b["state"]["kind"] == "making"]
    first = next((r for r in rows if r.get("k") == "firstSound"), None)
    audio = sum(b["state"]["speechSec"] + b["state"]["pauseSec"] for b in ready)
    window = (ready[-1]["t"] - making[0]["t"]) / 1000 if ready and making else 0
    ended = [r["clock"] - r["expected"] for r in player if r.get("kind") == "ended"]
    latency = [r["latency"] for r in rows if r.get("k") == "clock"]
    buffering, buffering_s = buffering_episodes(rows)
    gaps = schedule_gaps(rows)
    finished = next((r for r in rows if r.get("k") == "finished"), None)
    return {
        "firstSoundSec": first["sec"] if first else None,
        "blocksFinished": len(ready),
        "blocksFailed": sum(1 for b in blocks if b["state"]["kind"] == "failed"),
        "blocksTotal": next((r["blocks"] for r in rows if r.get("k") == "snapshot"), None),
        "audioSeconds": audio,
        "generationSpeed": audio / window if window > 0 else None,
        "stalls": buffering,
        "stallSeconds": buffering_s,
        "late": sum(1 for r in player if r.get("kind") == "late"),
        "scheduleGaps": len(gaps),
        "worstGapMs": max(gaps) * 1000 if gaps else 0.0,
        "worstEndLateMs": max(ended) * 1000 if ended else None,
        "outputLatencyMs": (min(latency) * 1000, max(latency) * 1000) if latency else None,
        "contextStates": [r["state"] for r in player if r.get("kind") == "context"],
        "errors": [r["message"] for r in rows if r.get("k") == "error"],
        "finished": finished["state"] if finished else None,
    }


def log_lines(text: str) -> dict:
    """What the unified log showed during a cell: every line that stream gave, and those that name an overload."""
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith(("Filtering", "Timestamp"))]
    hits = [line for line in lines if OVERLOAD.search(line)]
    return {"lines": len(lines), "hits": len(hits), "examples": [h[:200] for h in hits[:5]], "read": True}


# ---- the report -----------------------------------------------------------------------------------------------


def span(values: list[float], digits: int = 1) -> str:
    """One value, or median (min-max) with the run count."""
    values = [v for v in values if v is not None]
    if not values:
        return "no data"
    if len(values) == 1:
        return f"{values[0]:.{digits}f} (n=1)"
    return f"{statistics.median(values):.{digits}f} ({min(values):.{digits}f}-{max(values):.{digits}f}, n={len(values)})"


def figure(runs: list[dict], key: str, digits: int = 1) -> str:
    return span([r["figures"][key] for r in runs if r.get("figures") and r["figures"].get(key) is not None], digits)


def total(runs: list[dict], key: str) -> str:
    done = [r["figures"][key] for r in runs if r.get("figures")]
    return f"{sum(done)} in {len(done)} runs" if done else "no data"


def unfinished(result: dict) -> list[str]:
    """Names of the runs that did not play to the end: an error, or a player that did not reach `ended`."""
    return [
        f"{cell} run {n}"
        for cell, runs in result["cells"].items()
        for n, run in enumerate(runs, 1)
        if run.get("error") or (run.get("figures") or {}).get("finished") != "ended"
    ]


def log_text(runs: list[dict]) -> str:
    unread = sum(1 for r in runs if not r["log"]["read"])
    if unread == len(runs):
        return "log not read"
    return f"{sum(r['log']['hits'] for r in runs)} of {sum(r['log']['lines'] for r in runs)} log lines" + (
        f" (log not read in {unread} of {len(runs)} runs)" if unread else ""
    )


def ear_text(ear: dict, cell: str) -> str:
    if cell not in EAR_CELLS:
        return "not asked"
    return ear.get(cell) or "not answered"


def render(result: dict) -> str:
    m, ear = result["machine"], result.get("ear", {})
    out = [
        "READILY MAC CHECK, PR 2: does the player lose sound while the Engine generates?",
        f"started {result['started']}   ran {result['minutes']:.0f} min   runs per cell: {result['runsPerCell']}",
        "",
        "MACHINE (measured)",
        f"  model {m['model']}, chip {m['chip']}, {m['cores']}, memory {m['memory']}",
        f"  macOS {m['macos']}   power: {m['power']}",
        f"  output device: {m['output']}",
        f"  build: {m['commit']} on {m['branch']} ({m['dirty']}), Narration: thesis, {result['chars']} characters, {MODEL}, {VOICE}, 1x",
        f"  player host: {m['host']}",
        "",
        "WHAT EACH FIGURE CAN SHOW ON macOS",
        "  first sound, generation speed, Blocks finished: measured by the page and the Engine's stream.",
        "  stalls (the player entering `buffering` after it started), late schedules (a Block handed to the output",
        "    after its start time), schedule gaps (silence the player itself scheduled): measured from the player's own log.",
        "    On Linux these were all zero in runs that lost sound, because the loss happened after the player handed the",
        "    audio over. Zero here is not evidence of clean sound; a non-zero count is evidence the player itself is late.",
        "  output latency: what WebKit reports for AudioContext.outputLatency (baseLatency when it reports none).",
        "    It is a setting of the buffer, not a count of losses.",
        "  CoreAudio overload lines: the unified log is read live for coreaudiod, the window program and every com.apple.WebKit",
        "    process (any WebKit app on the Mac, hence: quit Safari and other WebKit apps). A line naming an overload is direct evidence. No line is not proof: debug messages need not be kept, and",
        "    no overload has been seen in this log on any machine yet. Quit other audio apps and Safari first.",
        "  lost output cycles (the Linux measure): CANNOT be measured on macOS without a loopback driver. Not asked for.",
        "  the ear: the only check of the last hop. Asked in the quiet and 8-thread cells, first three minutes.",
        "  the player runs in a plain WebKit window, not the app: no React rendering, no highlight or level reads,",
        "    and the window is kept visible. The app's own main thread does more work, so late schedules may be understated.",
        "",
    ]
    for cell, runs in result["cells"].items():
        out += [
            f"CELL {cell}  ({CELLS[cell]} busy threads)",
            f"  time to first sound, s: {figure(runs, 'firstSoundSec')}",
            f"  generation speed, x real time: {figure(runs, 'generationSpeed', 2)}",
            f"  Blocks finished: {figure(runs, 'blocksFinished', 0)} of {figure(runs, 'blocksTotal', 0)}   failed: {total(runs, 'blocksFailed')}",
            f"  player stalls: {total(runs, 'stalls')}   seconds stalled: {figure(runs, 'stallSeconds', 1)}",
            f"  late schedules: {total(runs, 'late')}   schedule gaps over {STALL_GAP * 1000:.0f} ms: {total(runs, 'scheduleGaps')}",
            f"  worst Block-end lateness, ms: {figure(runs, 'worstEndLateMs')}",
            f"  CoreAudio overload lines: {log_text(runs)}",
            f"  the ear: {ear_text(ear, cell)}",
        ]
        for n, run in enumerate(runs, 1):
            f = run.get("figures") or {}
            out.append(
                f"  run {n}: load before {run['loadBefore']:.1f}, thermal limit {run['thermal']}, "
                f"output latency ms {f.get('outputLatencyMs')}, context {f.get('contextStates')}, finished {f.get('finished')}"
            )
            out += [f"    ERROR {e}" for e in (f.get("errors") or [])] + ([f"    ERROR {run['error']}"] if run.get("error") else [])
            out += [f"    log: {example}" for example in run["log"]["examples"]]
            if run.get("busy"):
                out.append(f"    busiest before the run: {run['busy']}")
        out.append("")
    out += ["HOW TO READ IT", *verdict(result), "", f"report written to {result['path']}"]
    return "\n".join(out)


def verdict(result: dict) -> list[str]:
    """Plain statements from the figures. They never say sound is clean, and say nothing clean while a run is unfinished."""
    runs = [r for cell in result["cells"].values() for r in cell]
    evidence = {
        "late schedules": sum((r.get("figures") or {}).get("late", 0) for r in runs),
        "player stalls": sum((r.get("figures") or {}).get("stalls", 0) for r in runs),
        "schedule gaps": sum((r.get("figures") or {}).get("scheduleGaps", 0) for r in runs),
        "CoreAudio overload lines": sum(r["log"]["hits"] for r in runs),
    }
    heard = {cell: answer for cell, answer in result.get("ear", {}).items() if answer}
    log_unread = not any(r["log"]["read"] for r in runs)
    lines = [f"  {name}: {'not read' if log_unread and name.startswith('CoreAudio') else count}" for name, count in evidence.items()]
    lines.append(f"  ear answers: {heard or 'none yet (add them with --ear \"quiet=clean,busy8=clicks\")'}")
    bad = [name for name, count in evidence.items() if count]
    ear_bad = [cell for cell, answer in heard.items() if not answer.startswith("clean")]
    stopped = unfinished(result)
    if bad or ear_bad:
        lines.append(f"  The machine shows evidence of lost or late sound: {', '.join(bad + ['ear in ' + c for c in ear_bad])}.")
    if stopped:
        lines.append(f"  {len(stopped)} of {len(runs)} runs did not finish: {', '.join(stopped)}. This check gives no clean answer.")
    elif not (bad or ear_bad):
        if heard:
            lines.append("  No figure and no ear answer shows lost sound. That is the evidence there is, and not a recording.")
        else:
            lines.append("  No figure shows lost sound. The ear answers are still missing, and they decide.")
    return lines


# ---- the page server -----------------------------------------------------------------------------------------


class Pages(http.server.ThreadingHTTPServer):
    """Serves the built page and collects what it posts. `rows` holds every row of the current run. `nonce` is
    this run's secret: the window program gets it in its URL, and every /rd route wants it in X-Rd-Nonce."""

    allow_reuse_address = True

    def __init__(self, bundle: Path, source: str) -> None:
        super().__init__(("127.0.0.1", PAGE_PORT), Handler)
        self.bundle, self.source = bundle, source
        self.nonce = secrets.token_urlsafe(16)
        self.config: dict = {}
        self.rows: list[dict] = []
        self.done = threading.Event()
        self.lock = threading.Lock()

    def begin(self, config: dict) -> None:
        with self.lock:
            self.config, self.rows = config, []
        self.done.clear()


class Handler(http.server.BaseHTTPRequestHandler):
    server: Pages

    def log_message(self, *_args) -> None:
        pass

    def reply(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self) -> bool:
        """Only the page's own origin (a rebound DNS name sends another Host), and the /rd routes only with the nonce."""
        if self.headers.get("Host") != f"127.0.0.1:{PAGE_PORT}":
            self.send_error(403)
            return False
        if urllib.parse.urlsplit(self.path).path.startswith("/rd/") and not secrets.compare_digest(
            self.headers.get("X-Rd-Nonce", ""), self.server.nonce
        ):
            self.send_error(403)
            return False
        return True

    def do_GET(self) -> None:
        if not self.allowed():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            self.reply(b"<!doctype html><meta charset=utf-8><title>loading</title><script src=/bundle.js></script>", "text/html")
        elif path == "/bundle.js":
            self.reply(self.server.bundle.read_bytes(), "text/javascript")
        elif path == "/rd/config":
            self.reply(json.dumps(self.server.config).encode(), "application/json")
        elif path == "/rd/source":
            self.reply(self.server.source.encode(), "text/plain; charset=utf-8")
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        if not self.allowed():
            return
        path = urllib.parse.urlsplit(self.path).path
        length = self.headers.get("Content-Length") or "0"
        if path not in ("/rd/log", "/rd/done"):
            self.send_error(404)
            return
        if not length.isdigit() or int(length) > MAX_POST:
            self.send_error(413)
            return
        body = self.rfile.read(int(length))
        if path == "/rd/log":
            with self.server.lock:
                self.server.rows.extend(json.loads(body))
        else:
            self.server.done.set()
        self.reply(b"ok", "text/plain")


# ---- the machine, the build, the Engine, the hog, the log --------------------------------------------------------


def run(*command: str, timeout: int = 30) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        return (done.stdout + done.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"unavailable ({error})"


def parse_output_device(text: str) -> str:
    """The default output device of `system_profiler SPAudioDataType`. Device names sit at 8 spaces of indent
    and their properties at 10, so a line indented 10 or more is never a name."""
    name, found, rates = "", "", {}
    for line in text.splitlines():
        if line.strip().endswith(":") and not line.startswith(" " * 10):
            name = line.strip().rstrip(":")
        if "Default Output Device: Yes" in line:
            found = name
        if rate := re.search(r"Current SampleRate: (\d+)", line):
            rates[name] = rate[1]
    return f"{found or 'not found in system_profiler'}" + (f" at {rates[found]} Hz" if found in rates else "")


def output_device() -> str:
    return parse_output_device(run("system_profiler", "SPAudioDataType", timeout=60))


def machine(host_note: str) -> dict:
    power = run("pmset", "-g", "batt").splitlines()[0:2]
    mode = run("pmset", "-g")
    low = re.search(r"lowpowermode\s+(\d)", mode)
    return {
        "model": run("sysctl", "-n", "hw.model"),
        "chip": run("sysctl", "-n", "machdep.cpu.brand_string"),
        "cores": f"{run('sysctl', '-n', 'hw.perflevel0.physicalcpu')} performance + {run('sysctl', '-n', 'hw.perflevel1.physicalcpu')} efficiency cores",
        "memory": f"{int(run('sysctl', '-n', 'hw.memsize') or 0) / 2**30:.0f} GB" if run("sysctl", "-n", "hw.memsize").isdigit() else "unknown",
        "macos": run("sw_vers", "-productVersion"),
        "power": " | ".join(power) + f" | low power mode {low[1] if low else 'unknown'}",
        "output": output_device(),
        "commit": run("git", "-C", str(REPO), "rev-parse", "--short", "HEAD"),
        "branch": run("git", "-C", str(REPO), "rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": "uncommitted changes" if run("git", "-C", str(REPO), "status", "--porcelain") else "clean checkout",
        "host": host_note,
    }


def thermal() -> str:
    match = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", run("pmset", "-g", "therm"))
    return f"{match[1]}%" if match else "not reported on Apple silicon"


def busiest() -> str:
    top = run("ps", "-Ao", "pcpu,comm", "-r").splitlines()[1:4]
    return "; ".join(" ".join(line.split()[:1] + [Path(line.split(None, 1)[1]).name]) for line in top if len(line.split()) > 1)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Engine:
    """One scratch Engine from this checkout, on a data folder the script owns. Stopped by its PID only. It is
    started the app's own way (READILY_ENGINE_SUPERVISED with a stdin pipe this script holds), so it exits when
    the script dies by any signal."""

    def __init__(self, data: Path, folder: Path) -> None:
        self.port, self.token = free_port(), secrets.token_hex(16)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.log = open(folder / "engine.log", "w")
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR") if k in os.environ}
        env |= {
            "READILY_DATA_DIR": str(data),
            "READILY_AUDIO_DIR": str(folder / "exports"),
            "READILY_ENGINE_PORT": str(self.port),
            "READILY_ENGINE_TOKEN": self.token,
            "READILY_ENGINE_ALLOW_DEV_ORIGIN": "1",
            "READILY_ENGINE_SUPERVISED": "1",
            "PYTHONPATH": str(REPO / "engine/src"),
        }
        self.process = subprocess.Popen(
            [sys.executable, "-c", "from readily_engine.main import main; main()"],
            cwd=REPO / "engine", env=env, stdin=subprocess.PIPE, stdout=self.log, stderr=subprocess.STDOUT,
        )
        self.folder = folder
        deadline = time.monotonic() + ENGINE_START
        while True:
            if self.process.poll() is not None:
                raise CellError(f"the Engine exited at start. Its log ends:\n{self.tail()}")
            try:
                self.call("/health")
                return
            except (OSError, urllib.error.URLError):
                if time.monotonic() > deadline:
                    self.stop()
                    raise CellError(f"the Engine did not answer in {ENGINE_START} s. Its log ends:\n{self.tail()}") from None
                time.sleep(0.25)

    def tail(self) -> str:
        return "\n".join((self.folder / "engine.log").read_text(errors="replace").splitlines()[-15:])

    def call(self, path: str, body: dict | None = None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        with self.opener.open(request, timeout=30) as response:
            return json.loads(response.read() or b"null")

    def installed(self) -> bool:
        return any(m["id"] == MODEL and m["state"]["kind"] == "installed" for m in self.call("/models")["models"])

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdin.close()
        self.log.close()


def forget_narrations(data: Path) -> None:
    """Deletes everything in the scratch folder but the models, so each cell narrates cold."""
    for item in data.iterdir():
        if item.name in ("models", "hf-home"):
            continue
        shutil.rmtree(item) if item.is_dir() and not item.is_symlink() else item.unlink()


def ensure_models(data: Path, models: Path | None, folder: Path) -> None:
    """Copies Kokoro from the app's data folder (copy-on-write where the disk allows),
    reading it and writing nothing there. Without it the first Engine downloads it into the scratch folder."""
    (data / "models").mkdir(parents=True, exist_ok=True)
    kokoro = data / "models" / "kokoro"
    if models and (models / "kokoro").is_dir() and not kokoro.exists():
        say(f"copying {models / 'kokoro'} into the scratch folder")
        if subprocess.run(["cp", "-cR", str(models / "kokoro"), str(data / "models")], capture_output=True).returncode:
            shutil.rmtree(kokoro, ignore_errors=True)
            shutil.copytree(models / "kokoro", kokoro)


def download_if_missing(engine: Engine) -> None:
    if engine.installed():
        return
    say(f"{MODEL} is not installed in the scratch folder; the Engine downloads it (this can take minutes)")
    # The pull stream ends when the download does, so one request is the wait.
    with engine.opener.open(
        urllib.request.Request(
            f"http://127.0.0.1:{engine.port}/models/{MODEL}/pull",
            data=b"",
            headers={"Authorization": f"Bearer {engine.token}"},
        ),
        timeout=DOWNLOAD_LIMIT,
    ) as stream:
        stream.read()
    if not engine.installed():
        raise CellError(f"{MODEL} did not finish downloading")


BUSY_LOOP = "import os\np = os.getppid()\nwhile os.getppid() == p:\n    for _ in range(10**6): pass"


class Hog:
    """N busy loops at normal priority, started and stopped by PID. Each ends by itself when its parent changes,
    which is what happens when this script is killed."""

    def __init__(self, count: int) -> None:
        self.processes = [subprocess.Popen([sys.executable, "-c", BUSY_LOOP]) for _ in range(count)]

    def stop(self) -> None:
        for process in self.processes:
            process.terminate()
        for process in self.processes:
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


# Waits for its stdin to close (this script ended however it ended), then sends SIGINT to the PID it was given.
WATCHER = "import os, signal, sys\nsys.stdin.buffer.read()\nos.kill(int(sys.argv[1]), signal.SIGINT)"


class LogStream:
    """`log stream` for coreaudiod, the window program and com.apple.WebKit processes, written to `path`. A watcher process stops it with
    SIGINT if this script dies. `stop` says whether it ran the whole time; a stream that failed is "log not read"."""

    def __init__(self, path: Path, command: list[str] | None = None) -> None:
        self.path = path
        self.sink = open(path, "w")
        command = command or ["log", "stream", "--level", "debug", "--style", "compact", "--predicate", LOG_PREDICATE]
        self.process = subprocess.Popen(command, stdout=self.sink, stderr=self.sink, stdin=subprocess.DEVNULL)
        self.watcher = subprocess.Popen([sys.executable, "-c", WATCHER, str(self.process.pid)], stdin=subprocess.PIPE)
        time.sleep(1.5)
        if self.process.poll() is not None:
            say(f"the unified log could not be read: {path.read_text()[:200].strip()}")

    def stop(self) -> bool:
        """Sends SIGINT, waits for the last lines to be written, and says whether the stream ran throughout."""
        ran = self.process.poll() is None
        self.watcher.kill()
        self.watcher.wait()
        if ran:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.sink.close()
        return ran


def build(folder: Path) -> tuple[Path, str]:
    """The page's bundle and the window program. Returns the bundle and a note on the host."""
    bundle = folder / "bundle.js"
    done = subprocess.run(
        ["bun", "build", str(HERE / "page.ts"), "--target=browser", f"--outfile={bundle}"], capture_output=True, text=True, cwd=REPO
    )
    if done.returncode:
        fail(f"bun build of the page failed:\n{done.stdout}{done.stderr}")
    host = folder / "readily-check-host"
    done = subprocess.run(
        ["swiftc", "-O", "-swift-version", "5", str(HERE / "host.swift"), "-o", str(host)], capture_output=True, text=True
    )
    if done.returncode:
        fail(f"swiftc could not build the window program (xcode-select --install may be needed):\n{done.stderr[-1500:]}")
    return bundle, f"WKWebView window built by swiftc ({run('swiftc', '--version').splitlines()[0]}); Safari WebKit {run('defaults', 'read', '/Applications/Safari.app/Contents/Info', 'CFBundleShortVersionString')}"


# ---- one cell ---------------------------------------------------------------------------------------------


def listen(cell: str) -> None:
    """Announces the listening moment on stdout, with times, for whoever is beside the Mac."""
    now = datetime.datetime.now()
    end = now + datetime.timedelta(seconds=EAR_SECONDS)
    say(f"LISTEN NOW ({cell}): clicks, gaps or dropouts, from {now:%H:%M:%S} to {end:%H:%M:%S} (the first {EAR_SECONDS // 60} minutes)")


def ask_ear(cell: str, ear: dict, interactive: bool) -> None:
    """With a terminal, waits up to 120 s for clean, clicks or gaps and stores a real answer. Without a terminal,
    with no answer in time, or with an answer already given by --ear, it stores nothing: no answer is not a fault."""
    if cell in ear or not interactive:
        return
    say(f"EAR ({cell}): type clean, clicks or gaps, with a note if you like, then Enter (120 s)")
    ready, _, _ = select.select([sys.stdin], [], [], 120)
    if answer := sys.stdin.readline().strip() if ready else "":
        ear[cell] = answer


def run_cell(cell: str, number: int, pages: Pages, bundle: Path, data: Path, folder: Path, ear: dict, interactive: bool) -> dict:
    result: dict = {"loadBefore": os.getloadavg()[0], "thermal": thermal(), "busy": busiest(), "log": NO_LOG}
    folder.mkdir(parents=True, exist_ok=True)
    forget_narrations(data)
    hog = Hog(CELLS[cell])
    engine = log = host = None
    try:
        say(f"cell {cell} run {number}: {CELLS[cell]} busy threads started (PIDs {[p.pid for p in hog.processes]})")
        time.sleep(3 if CELLS[cell] else 0)
        engine = Engine(data, folder)
        download_if_missing(engine)
        pages.begin({"port": engine.port, "token": engine.token, "model": MODEL, "voice": VOICE, "sampleRate": RATE, "cell": f"{cell} run {number}"})
        log = LogStream(folder / "unified.log")
        hostlog = open(folder / "host.log", "w")
        host = subprocess.Popen(
            [str(folder.parent / "readily-check-host"), f"http://127.0.0.1:{PAGE_PORT}/?n={pages.nonce}"],
            stdout=hostlog, stderr=hostlog, stdin=subprocess.PIPE,
        )
        began = time.monotonic()
        listened = asked = False
        heard_from = 0.0
        while not pages.done.wait(5):
            elapsed = time.monotonic() - began
            if host.poll() is not None:
                result["error"] = f"the window program exited with {host.returncode}: {(folder / 'host.log').read_text()[-300:]}"
                break
            if engine.process.poll() is not None:
                result["error"] = f"the Engine exited during the run:\n{engine.tail()}"
                break
            started = any(r.get("k") == "click" for r in pages.rows)
            if elapsed > 90 and not started:
                result["error"] = "the page was never clicked in 90 s (the window program's click did not start audio)"
                break
            if started and not listened and cell in EAR_CELLS:
                listened = True
                listen(cell)
                heard_from = time.monotonic()
            if listened and not asked and time.monotonic() - heard_from > EAR_SECONDS:
                asked = True
                ask_ear(cell, ear, interactive)
            if elapsed > CELL_DEADLINE:
                result["error"] = f"no end after {CELL_DEADLINE // 60} min"
                break
            if int(elapsed) % 60 < 5:
                blocks = [r for r in pages.rows if r.get("k") == "block" and r["state"]["kind"] == "ready"]
                say(f"cell {cell} run {number}: {elapsed / 60:.0f} min, {len(blocks)} Blocks made, {len(pages.rows)} rows")
    except Exception as error:  # a failure in this cell is this cell's result; the others still run
        result["error"] = error.args[0] if isinstance(error, CellError) else f"{type(error).__name__}: {error}"
    finally:
        if host is not None:
            host.terminate()
        read = log.stop() if log is not None else False
        if engine is not None:
            engine.stop()
        hog.stop()
    with pages.lock:
        rows = list(pages.rows)
    (folder / "rows.json").write_text(json.dumps(rows))
    result["figures"] = analyse_rows(rows)
    if read:
        result["log"] = log_lines((folder / "unified.log").read_text(errors="replace"))
    return result


# ---- self-test ---------------------------------------------------------------------------------------------


def clean_rows() -> list[dict]:
    """A clean 40 s run on synthetic rows: ten 4 s Blocks scheduled back to back, a steady clock."""
    t0 = 1_000_000.0
    rows: list[dict] = [{"k": "click", "t": t0}, {"k": "state", "kind": "preparing", "t": t0 + 5}, {"k": "state", "kind": "playing", "t": t0 + 2000}]
    rows.append({"k": "firstSound", "t": t0 + 2000, "sec": 2.0})
    rows.append({"k": "snapshot", "t": t0, "blocks": 10})
    for n in range(10):
        rows.append({"k": "block", "t": t0 + 1000 * n, "n": n, "state": {"kind": "making"}})
        rows.append({"k": "block", "t": t0 + 1000 * n + 900, "n": n, "state": {"kind": "ready", "speechSec": 3.5, "pauseSec": 0.5, "madeInSec": 0.9}})
        rows.append({"k": "player", "t": t0 + 2000 + 4000 * n, "kind": "scheduled", "block": n, "speed": 1, "at": 2.0 + 4 * n, "clock": 1.0 + 4 * n, "seconds": 4.0})
        rows.append({"k": "player", "t": t0 + 6000 + 4000 * n, "kind": "ended", "block": n, "expected": 6.0 + 4 * n, "clock": 6.0 + 4 * n + 0.004})
    rows.append({"k": "finished", "t": t0 + 45000, "state": "ended"})
    for i in range(400):
        rows.append({"k": "clock", "t": t0 + 100 * i, "audio": 0.1 * i + 0.5 + (0.0003 if i % 7 == 0 else 0), "perf": 100.0 * i, "latency": 0.04})
    return rows


def self_test() -> int:
    """Plants each fault the analyser looks for in a clean run and checks the clean run reports none and each plant is seen."""
    problems = []
    clean = analyse_rows(clean_rows())
    for key in ("stalls", "late", "scheduleGaps", "errors"):
        if clean[key] not in (0, []):
            problems.append(f"clean run reports {key} = {clean[key]}")
    if clean["blocksFinished"] != 10 or clean["firstSoundSec"] != 2.0 or not clean["generationSpeed"]:
        problems.append(f"clean run's basic figures are wrong: {clean}")
    if log_lines("quiet line\nanother line")["hits"]:
        problems.append("a clean log reports an overload")
    plants = {
        "a late schedule": (lambda r: r.append({"k": "player", "t": 1, "kind": "late", "at": 1, "clock": 2}), "late", 1),
        "a buffering stall": (lambda r: r.__setitem__(slice(None), [x for x in r if x.get("k") != "state"] + [{"k": "state", "kind": "playing", "t": 1_000_000.0}, {"k": "state", "kind": "buffering", "t": 1_010_000.0}, {"k": "state", "kind": "playing", "t": 1_012_000.0}]), "stalls", 1),
        "a 150 ms schedule gap": (lambda r: [x.__setitem__("at", x["at"] + 0.15) for x in r if x.get("kind") == "scheduled" and x["block"] >= 5], "scheduleGaps", 1),
        "a page error": (lambda r: r.append({"k": "error", "t": 1, "message": "boom"}), "errors", ["boom"]),
    }
    for name, (plant, key, expected) in plants.items():
        rows = clean_rows()
        plant(rows)
        seen = analyse_rows(rows)[key]
        if seen != expected:
            problems.append(f"{name}: {key} was {seen}, expected {expected}")
    hits = log_lines("2026-01-01 coreaudiod HALC_ProxyIOContext::IOWorkLoop: skipping cycle due to overload\nfine")
    if hits["hits"] != 1:
        problems.append(f"an overload line was missed: {hits}")
    problems += verdict_text() + device_parse() + round_trip()
    if problems:
        print("SELF-TEST FAILED:\n  " + "\n  ".join(problems))
        return 1
    print("Self-test passed: a clean run reports nothing, and each planted fault (late schedule, stall, 150 ms gap, page error, overload line) is seen; the verdict, the output device, and the page server's refusals are checked on the text a reader sees.")
    return 0


def fake_result(**changes: dict) -> dict:
    """A one-run-per-cell result as main builds it, with `changes` merged into the quiet run."""
    def one(**over) -> dict:
        return {"loadBefore": 0.5, "thermal": "t", "busy": "", "figures": analyse_rows(clean_rows()), "log": log_lines("quiet line")} | over
    quiet = one(**changes)
    machine = dict.fromkeys(("model", "chip", "cores", "memory", "macos", "power", "output", "commit", "branch", "dirty", "host"), "x")
    return {
        "started": "t", "minutes": 1.0, "runsPerCell": 1, "chars": 1, "path": "p", "machine": machine, "ear": {},
        "cells": {"quiet": [quiet], "busy4": [one()], "busy8": [one()]},
    }


def verdict_text() -> list[str]:
    """The report a reader sees, in four cases: nothing answered, a run that did not finish, one real fault, one bad ear answer."""
    problems = []
    unattended: dict = {}
    ask_ear("quiet", unattended, interactive=False)
    if unattended:
        problems.append(f"a run with no terminal stored an ear answer: {unattended}")
    clean = render(fake_result())
    if "No figure shows lost sound" not in clean or "evidence of lost" in clean or "did not finish" in clean:
        problems.append("a clean run with no ear answer must read as no figure showing lost sound, and not as a fault")
    stopped = fake_result(error="page never clicked", figures=analyse_rows([]))
    text = render(stopped)
    stopped_lines = text.split("HOW TO READ IT")[1]
    if "1 of 3 runs did not finish: quiet run 1" not in stopped_lines or "No figure" in stopped_lines or "evidence of lost" in stopped_lines:
        problems.append(f"an unfinished run must be named, with no clean verdict:\n{stopped_lines}")
    late = fake_result(figures=analyse_rows(clean_rows() + [{"k": "player", "t": 1, "kind": "late", "at": 1, "clock": 2}]))
    if "evidence of lost or late sound: late schedules." not in render(late) or "No figure" in render(late):
        problems.append("one real late schedule must give a fault verdict")
    overloaded = fake_result(log=log_lines("coreaudiod: skipping cycle due to overload"))
    if "CoreAudio overload lines: 1" not in render(overloaded) or "evidence of lost or late sound: CoreAudio overload lines." not in render(overloaded):
        problems.append("one logged overload must give a fault verdict")
    never_ended = fake_result(figures=analyse_rows(clean_rows()) | {"finished": "playing"})
    if "1 of 3 runs did not finish" not in render(never_ended):
        problems.append("a player that never reached ended must count as unfinished")
    blind = fake_result()
    for cell_runs in blind["cells"].values():
        cell_runs[0]["log"] = NO_LOG
    unread = render(blind).split("HOW TO READ IT")[1]
    if "CoreAudio overload lines: not read" not in unread:
        problems.append(f"a log nobody read must not read as 0 overloads:\n{unread}")
    heard = fake_result() | {"ear": {"busy8": "clicks"}}
    if "evidence of lost or late sound: ear in busy8." not in render(heard):
        problems.append("a real ear answer of clicks must give a fault verdict")
    return problems


def device_parse() -> list[str]:
    """system_profiler lists device names at 8 spaces and their properties at 10."""
    sample = (
        "Audio:\n\n    Devices:\n\n        MacBook Air Microphone:\n\n          Default Input Device: Yes\n          Current SampleRate: 48000\n\n"
        "        MacBook Air Speakers:\n\n          Default Output Device: Yes\n          Current SampleRate: 44100\n"
    )
    got = parse_output_device(sample)
    return [] if got == "MacBook Air Speakers at 44100 Hz" else [f"the output device was read as {got!r}"]


def round_trip() -> list[str]:
    """The page server hands out its page, config and text, and keeps what is posted."""
    with tempfile.TemporaryDirectory() as folder:
        bundle = Path(folder) / "bundle.js"
        bundle.write_text("//")
        try:
            pages = Pages(bundle, "some text")
        except OSError as error:
            return [f"port {PAGE_PORT} is busy, so the page server could not start: {error}"]
        threading.Thread(target=pages.serve_forever, daemon=True).start()
        try:
            pages.begin({"cell": "x"})
            base = f"http://127.0.0.1:{PAGE_PORT}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            key = {"X-Rd-Nonce": pages.nonce}

            def post(path: str, data: bytes | None, headers: dict) -> None:
                opener.open(urllib.request.Request(f"{base}{path}", data=data, headers=headers, method="POST"), timeout=10)

            def status(path: str, headers: dict) -> int:
                try:
                    return opener.open(urllib.request.Request(f"{base}{path}", headers=headers), timeout=10).status
                except urllib.error.HTTPError as refused:
                    return refused.code

            bad = []
            if (status("/rd/config", {}), status("/rd/config", {"X-Rd-Nonce": "wrong"}), status("/rd/config", key | {"Host": "evil.example:1420"})) != (403, 403, 403):
                bad.append("the page server answered /rd/config without the nonce or for another Host")
            if status("/", {"Host": "evil.example:1420"}) != 403:
                bad.append("the page server answered another Host")
            if (status("/rd/source", {}), status("/rd/source", {"X-Rd-Nonce": "wrong"})) != (403, 403):
                bad.append("the page server answered /rd/source without the nonce")
            for path in ("/rd/log", "/rd/done"):
                try:
                    post(path, b"[]", {})
                    bad.append(f"the page server accepted a POST to {path} without the nonce")
                except urllib.error.HTTPError as refused:
                    if refused.code != 403:
                        bad.append(f"POST to {path} without the nonce got {refused.code}, not 403")
                except OSError as error:
                    bad.append(f"POST to {path} without the nonce failed: {error}")
            try:
                post("/rd/log", b"x", key | {"Content-Length": str(MAX_POST + 1)})
                bad.append("the page server read a POST over the size cap")
            except urllib.error.HTTPError:
                pass
            except OSError as error:
                bad.append(f"the page server did not refuse a POST over the size cap: {error}")
            got = json.loads(opener.open(urllib.request.Request(f"{base}/rd/config", headers=key), timeout=10).read())
            post("/rd/log", json.dumps([{"k": "click", "t": 1}]).encode(), key)
            with socket.create_connection(("127.0.0.1", PAGE_PORT), timeout=10) as raw:  # the page's own POST: no body, maybe no Content-Length
                raw.sendall(f"POST /rd/done HTTP/1.1\r\nHost: 127.0.0.1:{PAGE_PORT}\r\nX-Rd-Nonce: {pages.nonce}\r\nConnection: close\r\n\r\n".encode())
                if not raw.recv(64).startswith(b"HTTP/1.0 200"):
                    bad.append("the page server refused a POST with no Content-Length")
            if got != {"cell": "x"} or opener.open(urllib.request.Request(f"{base}/rd/source", headers=key), timeout=10).read() != b"some text":
                bad.append("the page server gave the wrong config or text")
            if pages.rows != [{"k": "click", "t": 1}] or not pages.done.is_set():
                bad.append("the page server lost a posted row or the end")
            return bad
        finally:
            pages.shutdown()
            pages.server_close()


# ---- main -------------------------------------------------------------------------------------------------


def parse_ear(text: str) -> dict:
    pairs = [part.split("=", 1) for part in text.split(",") if part.strip()]
    if not pairs or any(len(p) != 2 or p[0].strip() not in CELLS for p in pairs):
        fail(f'--ear wants answers like "quiet=clean,busy8=clicks"; cells are {", ".join(CELLS)}. Got: {text!r}')
    return {p[0].strip(): p[1].strip() for p in pairs}


def amend(answers: dict) -> int:
    latest = STORE / "latest.txt"
    if not latest.exists():
        fail(f"no earlier run to add answers to ({latest} is missing); run the check first")
    folder = Path(latest.read_text().strip())
    result = json.loads((folder / "result.json").read_text())
    result.setdefault("ear", {}).update(answers)
    (folder / "result.json").write_text(json.dumps(result))
    (folder / "report.txt").write_text(render(result))
    print(render(result))
    print(f"\n{folder / 'report.txt'}")
    return 0


def stop_on_signal(number: int, _frame: object) -> None:
    """SIGTERM and SIGHUP end the script through the same `finally` blocks as an error does."""
    print("MAC-CHECK FAILED: stopped by signal", flush=True)
    sys.exit(128 + number)


def main() -> int:
    """Runs the check; anything unexpected is reported as one MAC-CHECK line (with its traceback after it)."""
    try:
        return check()
    except Exception as error:
        print(f"MAC-CHECK FAILED: {type(error).__name__}: {error}\n{traceback.format_exc()}", flush=True)
        return 1


def check() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ear", help='answers, for example "quiet=clean,busy8=clicks"; alone, adds them to the last report')
    parser.add_argument("--runs", type=int, default=1, help="runs per cell, alternating (default 1)")
    parser.add_argument("--cells", default=",".join(CELLS), help="cells to run, comma separated")
    parser.add_argument("--models", type=Path, default=Path.home() / "Library/Application Support/Readily/models", help="where to copy Kokoro from (read only)")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.ear:
        return amend(parse_ear(args.ear))
    for number in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) is not signal.SIG_IGN:  # nohup ignores SIGHUP on purpose
            signal.signal(number, stop_on_signal)
    signal.signal(signal.SIGINT, signal.default_int_handler)  # a `&` launch leaves SIGINT ignored, and `log stream` would inherit that
    cells = [c.strip() for c in args.cells.split(",")]
    if any(c not in CELLS for c in cells) or args.runs < 1:
        fail(f"--cells must come from {', '.join(CELLS)}, and --runs must be at least 1")
    if platform.system() != "Darwin":
        fail("this check runs on macOS")
    if run("pgrep", "-x", "Readily"):
        fail("Readily is running. Quit it and run the check again.")
    try:
        pages_busy = socket.create_connection(("127.0.0.1", PAGE_PORT), timeout=1)
        pages_busy.close()
        fail(f"port {PAGE_PORT} is in use (a dev server?). Stop whatever listens there and run the check again.")
    except OSError:
        pass
    text = THESIS.read_text()
    head = text[:THESIS_CHARS]
    source = head[: head.rfind(". ") + 1]
    interactive = sys.stdin.isatty()
    runs = len(cells) * args.runs
    estimate = runs * (AUDIO_SECONDS + 90) / 60
    worst = (runs * (CELL_DEADLINE + ENGINE_START) + DOWNLOAD_LIMIT) / 60
    folder = STORE / datetime.datetime.now().strftime("run-%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    print(f"MAC-CHECK plan: {len(cells)} cell(s) x {args.runs} run(s): {', '.join(cells)}.")
    print(f"MAC-CHECK it plays a fictional thesis, spoken aloud through the Mac's current output device for about {AUDIO_SECONDS // 60} minutes per run.")
    print(f"MAC-CHECK expected total about {estimate:.0f} minutes (worst case {worst:.0f}: each run's {CELL_DEADLINE // 60} min deadline and {ENGINE_START} s Engine start, and one {DOWNLOAD_LIMIT // 60} min model download; it leaves out the build and the model copy, a few minutes).")
    print(f"MAC-CHECK ear moments: the first {EAR_SECONDS // 60} minutes of the {' and '.join(c for c in cells if c in EAR_CELLS)} cell(s); each is announced with a time stamp below.")
    print(f"MAC-CHECK keep the Mac awake and the small 'Readily check' window visible; results go to {folder}")
    started = time.monotonic()
    awake = subprocess.Popen(["caffeinate", "-dimsu", "-w", str(os.getpid())])
    try:
        bundle, host_note = build(folder)
        pages = Pages(bundle, source)
        threading.Thread(target=pages.serve_forever, daemon=True).start()
        data = folder / "data"
        ensure_models(data, args.models if args.models.is_dir() else None, folder)
        result = {
            "started": datetime.datetime.now().isoformat(timespec="seconds"), "chars": len(source), "runsPerCell": args.runs,
            "machine": machine(host_note), "cells": {c: [] for c in cells}, "ear": {}, "path": str(folder / "report.txt"), "minutes": 0,
        }
        for number in range(1, args.runs + 1):
            for cell in cells:
                result["cells"][cell].append(run_cell(cell, number, pages, bundle, data, folder / f"{cell}-{number}", result["ear"], interactive))
        pages.shutdown()
    finally:
        awake.terminate()
    result["minutes"] = (time.monotonic() - started) / 60
    (folder / "result.json").write_text(json.dumps(result))
    (STORE / "latest.txt").write_text(str(folder))
    report = render(result)
    (folder / "report.txt").write_text(report)
    print("\n" + report)
    stopped = unfinished(result)
    if stopped:
        print(f"\nMAC-CHECK FAILED: {len(stopped)} of {runs} runs did not finish")
    print(folder / "report.txt")
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
