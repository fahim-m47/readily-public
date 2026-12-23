#!/usr/bin/env python3
"""Median, range and error count of the timed VM baseline, from the raw files alone (standard library).

    python3 scripts/vm/baseline_summary.py timing TIMING.jsonl
    python3 scripts/vm/baseline_summary.py recordings RESULTS_DIR [PREFIX]

`timing` reads the lines scripts/vm/run.sh appends to TIMING_LOG: click to first sound per build, model,
input and order (first or second Narration of one Engine start). A line with no seconds is an error. A line
whose Narrate step needed more than one press (the "presses" field; older lines have none) is printed as such.
`recordings` reads the results.json of each clean-pass folder in RESULTS_DIR whose name starts with PREFIX
(default "clean-check") and prints, per model and build, the figures of the recording against its Export.
"""
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path


def spread(values: list[float], digits: int = 2) -> str:
    if not values:
        return "no data"
    return f"{statistics.median(values):.{digits}f} ({min(values):.{digits}f}-{max(values):.{digits}f}, n={len(values)})"


def timing(path: Path) -> None:
    cells: dict[tuple, list[dict]] = defaultdict(list)
    for line in path.read_text().splitlines():
        r = json.loads(line)
        cells[(r["model"], r["input"], r["order"], r["build"])].append(r)
    for (model, source, order, build), rows in sorted(cells.items()):
        ok = [r["seconds"] for r in rows if r["seconds"] is not None and not r["error"]]
        shown = sorted({r["audio_length_shown_at_first_sound"] for r in rows if r["audio_length_shown_at_first_sound"]})
        pressed = [r["presses"] for r in rows if (r.get("presses") or 1) > 1]
        retried = f" PRESSED MORE THAN ONCE: {pressed} presses in {len(pressed)} run(s)" if pressed else ""
        print(f"{model:13} {source:6} {order:6} {build:5} first sound s: {spread(ok, 1)} errors={len(rows) - len(ok)} length shown: {', '.join(shown[:3])}{retried}")


def recordings(folder: Path, prefix: str) -> None:
    cells: dict[tuple, list[dict]] = defaultdict(list)
    failed: dict[tuple, int] = defaultdict(int)
    for d in sorted(folder.glob(prefix + "-*")):
        res = json.loads((d / "results.json").read_text())
        key = (res["model"], res["build"])
        got = res.get("compare", {})
        if not got or any(s[0] == "FAIL" for s in res["steps"]):
            failed[key] += 1
        cells[key].extend(got.values())
    for (model, build), rs in sorted(cells.items()):
        dep = [max((ms for _, ms in r["departures"]), default=0.0) for r in rs if "error" not in r]
        jump = [r.get("max_lag_jump_ms", 0.0) for r in rs if "error" not in r]
        share = [r["windows_placed"] / max(r["windows"], 1) for r in rs if "error" not in r]
        diff = [abs(r["recording_sound_s"] - r["export_sound_s"]) for r in rs if "error" not in r]
        band = [max((abs(b) for b in r.get("band_db", [])), default=0.0) for r in rs if "error" not in r]
        level = [abs(r.get("level_db", 0.0)) for r in rs if "error" not in r]
        off = [r["offset_ms"] for r in rs if "error" not in r]
        print(f"{model:13} {build:5} runs={len(rs)} failed={failed[(model, build)]}")
        for name, v, d in (("offset ms", off, 1), ("worst departure ms", dep, 1), ("lag jump ms", jump, 1), ("share placed", share, 3), ("length diff s", diff, 2), ("worst band dB", band, 2), ("level dB", level, 2)):
            print(f"    {name:20} {spread(v, d)}")


if __name__ == "__main__":
    if sys.argv[1] == "timing":
        timing(Path(sys.argv[2]))
    else:
        recordings(Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else "clean-check")
