"""Highlighted words against recognized words.

`compare_words(highlights, heard)` takes two lists and needs nothing else.
  highlights: [{"word": str, "start": seconds}]  from the highlight log (drive.py), on the recording's clock
  heard:      [{"word": str, "start": seconds, "end": seconds}]  from a speech recognizer run on the recording

highlight_vs_heard.py feeds it a run's highlight log and the words the recognizer hears in its recording.
This file's tests prove the comparison itself on made-up data (python3 words.py).

It lines the two lists up by word text (difflib), then reports, for the words both have, the median and
worst gap between when the app highlighted the word and when it was heard, and how many words the app
highlighted that were not heard (or the reverse).
"""
import difflib
import re
import statistics
import sys


def _norm(word: str) -> str:
    return re.sub(r"[^a-z0-9']", "", word.lower())


def compare_words(highlights: list[dict], heard: list[dict]) -> dict:
    """Median, worst and count of (highlight start minus heard start), in ms; positive means the highlight is late."""
    a = [_norm(h["word"]) for h in highlights]
    b = [_norm(h["word"]) for h in heard]
    match = difflib.SequenceMatcher(None, a, b, autojunk=False)
    gaps = []
    matched = set()
    for block in match.get_matching_blocks():
        for k in range(block.size):
            if a[block.a + k]:
                matched.add(block.a + k)
                gaps.append((highlights[block.a + k]["start"] - heard[block.b + k]["start"]) * 1000)
    out = {"gaps_ms": gaps, "unmatched": [h["word"] for i, h in enumerate(highlights) if i not in matched],
           "highlighted": len(a), "heard": len(b), "matched": len(gaps),
           "highlighted_not_heard": len(a) - len(gaps), "heard_not_highlighted": len(b) - len(gaps)}
    if gaps:
        out["median_ms"] = statistics.median(gaps)
        out["worst_ms"] = max(gaps, key=abs)
        out["spread_ms"] = max(gaps) - min(gaps)
    return out


def out_of_order(indices: list[int]) -> int:
    """How many highlight steps go backwards in a run that should only move forward."""
    return sum(1 for x, y in zip(indices, indices[1:]) if y < x)


def selftest() -> int:
    words = "the tide pool is a small world of its own".split()
    heard = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3} for i, w in enumerate(words)]
    late = [{"word": w, "start": i * 0.4 + 0.12} for i, w in enumerate(words)]
    r = compare_words(late, heard)
    checks = [
        ("every word matched", r["matched"] == len(words)),
        ("constant 120 ms lateness is the median", abs(r["median_ms"] - 120) < 1e-6),
        ("no spread when the lateness is constant", r["spread_ms"] < 1e-6),
        ("a word the recognizer missed is counted", compare_words(late, heard[:4] + heard[5:])["highlighted_not_heard"] == 1),
        ("backward steps counted", out_of_order([0, 1, 2, 1, 2, 3]) == 1 and out_of_order([0, 1, 2]) == 0),
    ]
    for name, ok in checks:
        print(("ok   " if ok else "FAIL ") + name)
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(selftest())
