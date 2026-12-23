"""Does the comparison see the faults it is meant to find?

Plants known faults in a copy of a clean recording and checks that `limits.judge` fails each one and
passes an untouched copy. A recording that is faithful but stops dead early must pass the judge with no tail limit
(the contract for main's recordings; limits.MAX_UNPLAYED_TAIL_MS is still unset) and report the stop as
`unplayed_tail_ms`, about the size of the stop; a full copy reports about 0. The same stop must fail, naming the
unplayed ending, when a tail limit is given to the judge (TAIL_LIMIT_MS here, whatever the real limit becomes), and a
full copy must pass under it. A clipped opening must fail naming the start. A lost Block must not be called an unplayed
ending: its tail is unknown or small. A fault found at a point (a gap, a cut, a repeat) must also be found in the
right place: a gap as a departure within 0.15 s of it; a cut or a repeat, which only moves the lag, as a
lag jump of about its size whose second (the jump is placed between two one-second windows) holds the
fault, or as a departure within 1 s of it. A lost Block, a Block replaced by silence and a halved level
are judged over the whole recording. Exits 1 when a planted fault is missed or the clean copy is accused.

    python3 selftest.py                      # a synthetic speech-like signal, no models needed
    python3 selftest.py export.wav [more]    # each real Export (or any clean speech WAV) as the clean copy
"""
import sys

import numpy as np

import compare
import limits

RATE = 48000
# A tail limit handed to the judge for the cases that exercise it; independent of limits.MAX_UNPLAYED_TAIL_MS.
TAIL_LIMIT_MS = 50.0


def synthetic(seconds: int = 24) -> np.ndarray:
    """Speech-like: voiced syllables with a moving pitch, fricative bursts, and pauses between phrases."""
    rng = np.random.default_rng(7)
    out, t0 = [], 0.0
    while t0 < seconds:
        for _ in range(int(rng.integers(5, 9))):
            n = int(rng.uniform(0.12, 0.22) * RATE)
            t = np.arange(n) / RATE
            f0 = rng.uniform(110, 180) * (1 + 0.1 * np.sin(2 * np.pi * 3 * t))
            phase = 2 * np.pi * np.cumsum(f0) / RATE
            voiced = sum(np.sin(k * phase) / k for k in range(1, 12))
            shaped = voiced * np.sin(np.pi * t / t[-1]) ** 2
            out.append(0.3 * shaped / np.abs(shaped).max())
            if rng.random() < 0.4:
                burst = rng.normal(0, 1, int(0.06 * RATE)) * np.hanning(int(0.06 * RATE))
                out.append(0.08 * burst)
        out.append(np.zeros(int(rng.uniform(0.25, 0.6) * RATE)))
        t0 = sum(len(x) for x in out) / RATE
    return np.concatenate(out).astype(np.float32)


def voiced_at(pcm: np.ndarray, after: float) -> int:
    """A sample index in the middle of loud speech, at least `after` seconds in."""
    frame = RATE // 50
    start = int(after * RATE) // frame
    level = np.abs(pcm[: len(pcm) // frame * frame]).reshape(-1, frame).mean(axis=1)
    return (start + int(np.argmax(level[start : start + 250]))) * frame + frame // 2


def voiced_before_end(pcm: np.ndarray, before: float) -> int:
    """A sample index in loud speech about `before` seconds ahead of the last sound."""
    last = compare.sound_span(pcm, RATE, compare.quiet_floor(pcm, RATE))[1]
    frame = RATE // 50
    start = (last - int((before + 0.15) * RATE)) // frame
    level = np.abs(pcm[start * frame : (start + 15) * frame]).reshape(15, frame).mean(axis=1)
    return (start + int(np.argmax(level))) * frame + frame // 2


def run(clean: np.ndarray, name: str) -> int:
    """Plants every fault in `clean` and prints one line per case. Returns how many went wrong."""
    at = voiced_at(clean, 8.0)
    first = compare.sound_span(clean, RATE, compare.quiet_floor(clean, RATE))[0]
    point = (at - first) / RATE
    print(f"{name}: {len(clean) / RATE:.1f} s clean copy; faults planted at {at / RATE:.3f} s ({point:.3f} s into the sound)")

    def zeros_at(index: int, ms: float) -> np.ndarray:
        x = clean.copy()
        x[index : index + round(ms * RATE / 1000)] = 0
        return x

    def zeros(ms: float) -> np.ndarray:
        return zeros_at(at, ms)

    end = voiced_before_end(clean, 0.35)
    end_point = (end - first) / RATE

    # A millisecond long: a tick of a few samples is a 4 to 6 ms departure, under the limit anywhere in a recording.
    def tick_near_end() -> np.ndarray:
        x = clean.copy()
        x[end : end + 48] += np.float32(0.5 * np.abs(clean).max())
        return x

    stop = compare.sound_span(clean, RATE, compare.quiet_floor(clean, RATE))[1] - int(0.4 * RATE)

    block = 10 * RATE
    # What a sink that takes the top of the spectrum off every player does: the 10 to 16 kHz band, cut off above 10 kHz.
    spectrum = np.fft.rfft(clean)
    spectrum[int(10000 / RATE * len(clean)) :] = 0
    rolled_off = np.fft.irfft(spectrum, len(clean)).astype(np.float32)
    # (name, recording, where): where is a size in ms for a gap, a signed lag step for a cut or repeat,
    # and None for a fault judged over the whole recording.
    cases = [
        ("clean copy", clean.copy(), "clean"),
        ("full tail played", clean.copy(), ("tail", 0.0)),
        ("full tail, under a limit", clean.copy(), ("tail", 0.0, TAIL_LIMIT_MS)),
        ("stops 0.4 s early", clean[:stop].copy(), ("tail", 400.0)),
        ("stops 0.4 s early, limit", clean[:stop].copy(), ("tail", 400.0, TAIL_LIMIT_MS)),
        ("stops 0.4 s early, default", clean[:stop].copy(), ("tail", 400.0, "default")),
        ("end not placed", clean.copy(), ("unplaced",)),
        ("first 0.4 s missing", clean[first + int(0.4 * RATE) :].copy(), ("start", "starts")),
        ("first 20 ms missing", clean[first + int(0.02 * RATE) :].copy(), ("start", "starts")),
        ("2 ms gap in a word", zeros(2), ("gap", 2)),
        ("5 ms gap in a word", zeros(5), ("gap", 5)),
        ("20 ms gap in a word", zeros(20), ("gap", 20)),
        ("30 ms cut out of a word", np.concatenate((clean[:at], clean[at + RATE * 30 // 1000 :])), ("step", -30)),
        ("40 ms played twice", np.concatenate((clean[: at + RATE // 25], clean[at:])), ("step", 40)),
        ("10 s Block lost", np.concatenate((clean[:at], clean[at + block :])), ("lost",)),
        ("10 s Block silent", np.concatenate((clean[:at], np.zeros(block, np.float32), clean[at + block :])), None),
        ("half the level", clean * np.float32(0.5), None),
        ("top rolled off, like its control", rolled_off, ("control",)),
        ("20 ms gap near the end", zeros_at(end, 20), ("gap", 20, end_point)),
        ("tick near the end", tick_near_end(), ("gap", 0, end_point)),
    ]
    failed = 0
    for case, recording, where in cases:
        r = compare.compare(recording, RATE, clean, RATE)
        kind = where[0] if isinstance(where, tuple) else None
        limit = where[2] if kind == "tail" and len(where) > 2 else TAIL_LIMIT_MS if kind == "lost" else None
        if kind == "control":
            # Against the Export the rolled-off top fails the band; against a control rolled off the same way it
            # passes; against a control that kept its top (the clean copy) it fails again, naming the control.
            alone = limits.judge(r, tail_limit_ms=None)
            like = limits.judge(r, tail_limit_ms=None, control_band_db=r["band_db"])
            unlike = limits.judge(r, tail_limit_ms=None, control_band_db=[0.0] * len(r["band_db"]))
            ok = any("dB off" in b for b in alone) and not like and any("native control" in b for b in unlike)
            failed += not ok
            print(f"  {'ok  ' if ok else 'MISS'} {case:24s} alone: {'; '.join(alone) or 'passes'}; like its control: {'; '.join(like) or 'passes'}; unlike: {'; '.join(unlike) or 'passes'}")
            continue
        if kind == "unplaced":
            # The judge when the ending could not be placed: fails under a limit naming that, passes without one.
            r["unplayed_tail_ms"] = None
            under = limits.judge(r, tail_limit_ms=TAIL_LIMIT_MS)
            without = limits.judge(r, tail_limit_ms=None)
            ok = any("could not be placed" in b for b in under) and not without
            failed += not ok
            print(f"  {'ok  ' if ok else 'MISS'} {case:24s} under a limit: {'; '.join(under) or 'passes'}; without: {'; '.join(without) or 'passes'}")
            continue
        # "default" goes through the judge's own default, which reads limits.MAX_UNPLAYED_TAIL_MS (None today):
        # the case expects what that constant makes of it, so it holds the contract whether or not it is set.
        bad = limits.judge(r) if limit == "default" else limits.judge(r, tail_limit_ms=limit)
        if limit == "default":
            limit = limits.MAX_UNPLAYED_TAIL_MS
        if isinstance(where, tuple) and where[0] == "tail":
            figure = r.get("unplayed_tail_ms")
            worst = max((ms for _, ms in r["departures"]), default=0.0)
            named = any("never played" in b for b in bad)
            if figure is None:
                ok, how = False, "unplayed tail unknown"
            else:
                ok = abs(figure - where[1]) <= 20 and (named if limit is not None and where[1] > limit else not bad)
                how = f"unplayed tail {figure:.0f} ms (expected {where[1]:.0f}), departure {worst:.0f} ms" + (
                    f"; limit {limit:.0f}: " + ("failed naming the tail" if named else "passes" if not bad else "failed, tail not named: " + "; ".join(bad)) if limit is not None else ("" if not bad else "; ACCUSED: " + "; ".join(bad)))
        elif isinstance(where, tuple) and where[0] == "start":
            ok = any(where[1] in b for b in bad)
            how = "failed naming the start: " + "; ".join(b for b in bad if where[1] in b) if ok else "MISSED: " + ("failed, but not for the start: " + "; ".join(bad) if bad else "judged fine")
        elif isinstance(where, tuple) and where[0] == "lost":
            figure = r.get("unplayed_tail_ms")
            ok = bool(bad) and (figure is None or figure < 1000) and not any("never played" in b for b in bad)
            how = f"unplayed tail {'unknown' if figure is None else format(figure, '.0f') + ' ms'}; failed: " + "; ".join(bad)
        elif where == "clean":
            ok, how = not bad, "passes" if not bad else "ACCUSED: " + "; ".join(bad)
        elif not bad:
            ok, how = False, "MISSED: judged fine"
        elif where is None:
            ok, how = True, "failed: " + "; ".join(bad)
        elif where[0] == "gap":
            spot = where[2] if len(where) > 2 else point
            near = [d for d in r["departures"] if abs(d[0] - spot) < 0.15]
            ok, how = bool(near), f"departure at {near[0][0]:.3f} s" if near else "failed, but no departure within 0.15 s of it"
        else:
            right = [(s, ms) for s, ms in r.get("jumps", []) if s - 0.01 <= point <= s + 2.0 and abs(ms - where[1]) <= 10]
            near = [d for d in r["departures"] if abs(d[0] - point) < 1.0]
            ok = bool(right or near)
            how = f"lag step {right[0][1]:+.0f} ms in the second at {right[0][0]:.0f} s" if right else (
                "departure within 1 s" if near else "failed, but not in the right second")
        failed += not ok
        print(f"  {'ok  ' if ok else 'MISS'} {case:24s} {how}")
    return failed


def main() -> int:
    sources = []
    for path in sys.argv[1:]:
        wav, rate = compare.read_wav(path)
        sources.append((path.rsplit("/", 1)[-1], compare.at_rate(wav, rate, RATE)))
    failed = sum(run(clean, name) for name, clean in sources or [("synthetic", synthetic())])
    print("self-test " + ("passed" if not failed else f"FAILED: {failed} case(s)"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
