#!/usr/bin/env python3
"""Turns one run's files into the plain-text report (runs on the host, standard library only).

    python3 report.py RESULTS_DIR

What the files prove, and what they cannot see, is printed at the end of every report.
"""
import json
import sys
from pathlib import Path

from words import out_of_order


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def highlight_runs(highlights: list[dict], clicks: list[dict]) -> list[list[dict]]:
    """Highlight events in runs that a user's seek (a click on a word) or a new Narration cuts apart,
    since only within a run must the highlight move forward."""
    cuts = sorted(c["wall_ms"] for c in clicks if c["what"].startswith(("word", "New Narration", "Narrate")))
    runs, run, k = [], [], 0
    for e in (h for h in highlights if h["k"] == "hl" and h["i"] >= 0):
        while k < len(cuts) and cuts[k] <= e["t"]:
            runs.append(run)
            run, k = [], k + 1
        run.append(e)
    return runs + [run]


def main(d: Path) -> None:
    res = json.loads((d / "results.json").read_text())
    hl = lines(d / "highlights.jsonl")
    clicks = lines(d / "clicks.jsonl")
    print(f"Readily VM drive: build {res['build']}, model {res['model']}, source {res['source']}, scope {res['scope']}")
    print("Steps (what a user would see or hear, asserted):")
    for status, name, seen, took in res["steps"]:
        print(f"  {status:4s} {name} [{took:.1f}s] {seen}")
    known = [row for row in res["steps"] if row[0] == "xfail"]
    failed = [row for row in res["steps"] if row[0] == "FAIL"]
    print(f"Verdict: {'FAIL' if failed else 'ok'}: {len(failed)} failed, {len(known)} expected failures (xfail: known on this build, listed in limits.py), {len(res['steps']) - len(failed) - len(known)} ok.")
    if res["narrations"]:
        print("Click to first sound (from the recording and the page's own click time; a smoke figure unless the run is part of a timed series):")
        for n in res["narrations"]:
            seconds = f"{n['click_to_first_sound_s']:.2f} s" if "click_to_first_sound_s" in n else f"none ({n['error']})"
            print(f"  Narration {n['n']} ({n['input']}): {seconds} ({n['model']})")
    for label, r in res.get("compare", {}).items():
        print(f"Recording against the Export, {label}:")
        for k, v in r.items():
            print(f"  {k}: {v}")
    runs = highlight_runs(hl, clicks)
    words = [e for e in hl if e["k"] == "hl" and e["i"] >= 0]
    back = sum(out_of_order([e["i"] for e in r]) for r in runs)
    print(f"Highlight log: {len(words)} highlight changes in {len(runs)} unbroken runs; {back} went backwards; log in highlights.jsonl on the recording's clock (rec_s).")
    print("Comparison with recognizer word times: run highlight_vs_heard.py on this folder (it runs the recognizer on the host).")
    print("""
Proves (for the runs listed above, nothing more): the real app, driven by real pointer and keyboard input, played sound
that the recording heard; the page showed what each step says; sound stopped when paused and on quit.
Cannot see: whether a highlighted word is the word being spoken (highlight_vs_heard.py checks that, to the recognizer's accuracy); anything the sink hides
(the recording is the VM's virtual sound card, so no real speaker or Bluetooth path); how long the sink takes to
pass sound on (a few ms, not calibrated). The inspector and observer run in the page and may shift timing by a few ms.""")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
