#!/usr/bin/env python3
"""Cuts one pair of WAVs across a mid-sentence Block join: the new path's Export and main's Export of the same
text, 3 s either side of the join. The join time is the sum of the new path's Block files before it; main's
clip is moved by the lag that best lines it up with the new clip, which is the 15 ms per join the plan expects.

    joinpairs.py NEW_RUN_DIR MAIN_RUN_DIR OUT_DIR LABEL JOIN_AFTER_BLOCK [JOIN_AFTER_BLOCK ...]
"""
import glob
import os
import sys
import wave

import numpy as np

import compare

new_dir, main_dir, out, label, *joins = sys.argv[1:]
os.makedirs(out, exist_ok=True)
newest = max(glob.glob(os.path.join(new_dir, "blocks", "*")), key=os.path.getmtime)
frames = []
for n in range(len(glob.glob(os.path.join(newest, "*.wav")))):
    pcm, rate = compare.read_wav(os.path.join(newest, f"{n}.wav"))
    frames.append(len(pcm))
new, rate = compare.read_wav(os.path.join(new_dir, "n1-export.wav"))
old, orate = compare.read_wav(os.path.join(main_dir, "n1-export.wav"))
assert rate == orate, (rate, orate)
print(f"{label}: Blocks {frames} frames at {rate} Hz; Export frames new {len(new)} main {len(old)} (new - main {1000 * (len(new) - len(old)) / rate:+.1f} ms)")


def write(path, x):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


for j in map(int, joins):
    seam = sum(frames[: j + 1])
    a, b = max(seam - 3 * rate, 0), seam + 3 * rate
    clip = new[a:b]
    best = max(range(-int(0.06 * rate), int(0.06 * rate) + 1, 4), key=lambda k: float(np.dot(clip, old[a + k : b + k])) if a + k >= 0 and len(old[a + k : b + k]) == len(clip) else -1e9)
    write(os.path.join(out, f"{label}-join{j}-new.wav"), clip)
    write(os.path.join(out, f"{label}-join{j}-main.wav"), old[a + best : b + best])
    print(f"  join after Block {j}: seam at {seam / rate:.2f} s; main lines up with a {1000 * best / rate:+.1f} ms shift")
