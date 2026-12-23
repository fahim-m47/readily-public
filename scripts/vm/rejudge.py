#!/usr/bin/env python3
"""Judge the clean-pass recordings already on disk again with the current limits, without a VM.

    uv run --project engine python scripts/vm/rejudge.py RESULTS_DIR [PREFIX]
    uv run --project engine python scripts/vm/rejudge.py RESULTS_DIR PREFIX --plant-silence 2 5 10
        # also, per recording, each length of silence zeroed at 10, 20 ... 90 % of its sound

A recording is cut from the Narrate click to the next click (or its end), as drive.py cuts it, and compared
with its n{N}-export.wav. The planted silence is the self-test's "Block silent" put into the recording itself,
so it shows whether the limits would catch a Block that played nothing. Prints one line per recording, then a
table per model and input: for each length of silence, how many of that cell's recordings it was missed in at
each position ("." when none; a "v" line under it counts the plants that took no sound out because the
recording is already silent there, which are no fault and not judged). Returns 1 when a clean recording fails
or a planted silence that took sound out passes.
"""
import argparse
import json
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np

import compare
import limits

RATE = 48000
POSITIONS = tuple(range(10, 100, 10))


def recording_of(folder: Path) -> tuple[np.ndarray, float]:
    """The folder's whole recording and the wall time of its sample 0 (ui.Recorder's rule)."""
    samples = np.fromfile(folder / "recording.f32", dtype="<f4")
    pairs = np.loadtxt(folder / "recording.times", dtype=float).reshape(-1, 2)
    return samples, float(np.min(pairs[:, 1] - pairs[:, 0] / RATE * 1000))


def narrations(folder: Path):
    """Each Narration's label, input, model and its slice of the recording."""
    results = json.loads((folder / "results.json").read_text())
    samples, t0 = recording_of(folder)
    clicks = [n["click_wall_ms"] for n in results["narrations"]]
    for i, n in enumerate(results["narrations"]):
        end = clicks[i + 1] if i + 1 < len(clicks) else None
        a = max(int((clicks[i] - t0) / 1000 * RATE), 0)
        b = len(samples) if end is None else int((end - t0) / 1000 * RATE)
        export, rate = compare.read_wav(folder / f"n{n['n']}-export.wav")
        yield n["n"], n["input"], results["model"], samples[a:b], export, rate


def planted(recording: np.ndarray, seconds: float, share: float) -> tuple[np.ndarray, bool]:
    """`recording` with `seconds` of it zeroed, starting `share` of the way through its sound, and whether that
    took any sound out: a stretch the recording already holds as silence (a pause) is no fault to find."""
    first, last = compare.sound_span(recording, RATE, compare.quiet_floor(recording, RATE))
    at = first + int((last - first) * share)
    out = recording.copy()
    span = slice(at, at + int(seconds * RATE))
    out[span] = 0
    return out, bool(np.sqrt(np.mean(recording[span] ** 2)) >= 1e-3)


def judged(folder: Path, plants: list[float]) -> list[dict]:
    """One row per case of every Narration in `folder`: the clean recording, then each silence length at each position."""
    rows = []
    for n, source, model, mine, export, rate in narrations(folder):
        cases = [("clean", None, None, mine, True)] + [
            (f"{int(s * 100)}% silent {p:g} s", p, s, *planted(mine, p, s)) for p in plants for s in (x / 100 for x in POSITIONS)
        ]
        for name, length, share, rec, took_sound in cases:
            r = compare.compare(rec, RATE, export, rate)
            # These are main's recordings, which stop 0.3 to 0.5 s early by main's own defect: judge the silences, not the ending.
            bad = limits.judge(r, model, source, tail_limit_ms=None)
            rows.append({
                "folder": folder.name, "n": n, "model": model, "source": source, "name": name, "length": length,
                "share": share, "bad": bad, "void": not took_sound, "departure": max((ms for _, ms in r["departures"]), default=0.0),
                "tail": r.get("unplayed_tail_ms"),
                "level": r.get("level_db", 0.0),
            })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("prefix", nargs="?", default="clean-check")
    ap.add_argument("--plant-silence", type=float, nargs="+", default=[], metavar="SECONDS")
    ap.add_argument("--jobs", type=int, default=3, help="a thesis recording takes about 4 GB while it is compared")
    a = ap.parse_args()
    folders = sorted(a.folder.glob(a.prefix + "-*"))
    with Pool(a.jobs, maxtasksperchild=1) as pool:
        rows = [row for part in pool.starmap(judged, [(d, a.plant_silence) for d in folders]) for row in part]
    wrong = 0
    for row in rows:
        wrong += bool(row["bad"]) != (row["length"] is not None) and not row["void"]
        tail = "unknown" if row["tail"] is None else f"{row['tail']:5.0f} ms"
        print(f"{row['folder']} n{row['n']} {row['name']:24s} departure {row['departure']:5.0f} ms unplayed tail {tail} level {row['level']:+.2f} dB: "
              + ("fails" if row["bad"] else "passes") + (f" ({'; '.join(row['bad'])})" if row["bad"] else "")
              + (" [void: the recording is already silent there]" if row["void"] else ""))
    for model, source in sorted({(r["model"], r["source"]) for r in rows}):
        cell = [r for r in rows if (r["model"], r["source"]) == (model, source)]
        clean = [r for r in cell if r["length"] is None]
        print(f"\n{model} {source}: {len(clean)} clean recordings, {sum(not r['bad'] for r in clean)} pass; silences missed per position")
        print("  length " + "".join(f"{p:>5}%" for p in POSITIONS))
        for length in a.plant_silence:
            at = [[r for r in cell if r["length"] == length and r["share"] == p / 100] for p in POSITIONS]
            print(f"  {length:>4g} s " + "".join(f"{str(sum(not r['bad'] and not r['void'] for r in rs) or '.'):>6}" for rs in at)
                  + ("   (v = void: nothing to silence)" if any(r["void"] for rs in at for r in rs) else ""))
            voids = [sum(r["void"] for r in rs) for rs in at]
            if any(voids):
                print("         " + "".join(f"{(str(v) + 'v') if v else '':>6}" for v in voids))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
