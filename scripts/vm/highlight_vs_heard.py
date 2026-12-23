"""When the app highlighted each word, against when the recording says it.

    uv run --project engine python scripts/vm/highlight_vs_heard.py RESULTS_DIR [--recognizer-error FILE]

RESULTS_DIR is one drive's results folder (recording.f32, highlights.jsonl, clicks.jsonl, results.json).
The recognizer runs here on the host over the whole recording (cached in RESULTS_DIR/heard.jsonl); the
VM only recorded. Per unbroken highlight run (a seek or a new Narration starts another) it prints the
median and range of (highlight time minus heard time), the share of highlighted words found in what was
heard, and the words never matched. Positive means the highlight came after the word was heard.

The recognizer's own word times sit a roughly constant amount away from the Engine's. recognizer_error.json holds
that bias and the spread for each model, measured once against Export word times by a script since removed with
the old Export path; the output takes the bias off the median.
A model with no measured bias (Supertonic: every word is timed by estimate) is printed as UNCALIBRATED.
"""

import argparse
import json
import statistics
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "engine" / "tools")]

from report import highlight_runs, lines  # noqa: E402
from words import compare_words  # noqa: E402

# How drive.py names a model, and the Catalog id recognizer_error.json holds it under.
CATALOG_ID = {"kitten": "kitten-tts:15m", "kokoro": "kokoro:82m", "supertonic66": "supertonic:66m", "supertonic99": "supertonic:99m"}
RATE = 48000
MIN_WORDS = 5
MARGIN_S = 1.5


def recording_wav(folder: Path) -> Path:
    """The recording (mono float32, 48 kHz) as a 16-bit WAV beside it, for the recognizer."""
    target = folder / "recording.wav"
    samples = np.fromfile(folder / "recording.f32", dtype="<f4")
    with wave.open(str(target), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return target


def heard_words(folder: Path) -> list[dict]:
    """The words the recognizer hears in the recording; run once, then read back from heard.jsonl."""
    cache = folder / "heard.jsonl"
    if not cache.exists():
        from transcribe import transcribe

        words = [{"word": w.word, "start": w.start, "end": w.end} for w in transcribe(recording_wav(folder))]
        cache.write_text("".join(json.dumps(w) + "\n" for w in words))
    return lines(cache)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("results", type=Path)
    parser.add_argument("--recognizer-error", type=Path, default=HERE / "recognizer_error.json")
    args = parser.parse_args()
    res = json.loads((args.results / "results.json").read_text())
    heard = heard_words(args.results)
    runs = highlight_runs(lines(args.results / "highlights.jsonl"), lines(args.results / "clicks.jsonl"))
    known = json.loads(args.recognizer_error.read_text()) if args.recognizer_error.exists() else {}
    error = known.get(CATALOG_ID.get(res["model"], ""))

    print(f"Highlight against the recording: build {res['build']}, model {res['model']}, {len(heard)} words heard in {len(runs)} highlight runs")
    if error and "bias_ms" in error:
        print(f"Recognizer's own error for this model (against the Engine's word times, {error['matched']} words, {'/'.join(error['word_timing'])}): "
              f"bias {error['bias_ms']:+.0f} ms, typical {error['median_abs_ms']:.0f} ms, 95% within {error['p95_abs_ms']:.0f} ms, worst {error['worst_abs_ms']:.0f} ms")
    elif error:
        print(f"Recognizer's own error for this model: no word in the Export has a time from the Engine except estimates ({error['estimated_words_left_out']} estimated), so it could not be measured; everything below is uncalibrated")
    else:
        print("Recognizer's own error for this model: NOT MEASURED (no entry in recognizer_error.json); everything below is uncalibrated")
    for n, run in enumerate(runs, 1):
        if not run:
            continue
        if len(run) < MIN_WORDS:
            print(f"run {n}: {len(run)} highlighted words, too few to compare")
            continue
        first, last = run[0]["rec_s"], run[-1]["rec_s"]
        window = [w for w in heard if first - MARGIN_S <= w["start"] <= last + MARGIN_S]
        r = compare_words([{"word": e["text"], "start": e["rec_s"]} for e in run], window)
        share = r["matched"] / r["highlighted"]
        line = f"run {n}: {r['highlighted']} words highlighted from {first:.1f} s to {last:.1f} s on the recording, {share:.0%} matched ({r['matched']})"
        if not r["matched"]:
            print(line + ", none matched")
            continue
        gaps = r["gaps_ms"]
        print(f"{line}; highlight minus heard: median {statistics.median(gaps):+.0f} ms, range {min(gaps):+.0f} to {max(gaps):+.0f} ms")
        print(f"        never matched: {' '.join(r['unmatched']) or 'none'}")
        if error and "bias_ms" in error:
            print(f"        minus the gap the recognizer itself shows against the Engine's word times ({error['bias_ms']:+.0f} ms, from one run): median {statistics.median(gaps) - error['bias_ms']:+.0f} ms; a negative figure is a highlight ahead of the sound")
            print(f"        a single word's time is only good to {error['p95_abs_ms']:.0f} ms (95%); the median of many words is much tighter, but the bias itself is one measurement")
        else:
            print("        UNCALIBRATED: the recognizer's gap against the Engine's word times is unknown for this model, so this figure does not say how far the highlight is from the sound")
    return 0


sys.exit(main())
