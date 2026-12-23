#!/usr/bin/env python3
"""Record the default sink monitor (mono float32, 48 kHz) to OUT.f32 and a clock map to OUT.times.

OUT.times lines are "samples_received wall_ms": arrival times of each block, used by analyze.py to
map a sample index to wall clock (lower envelope of arrival time). Stops on SIGTERM/SIGINT.
Usage: rec.py OUT

Copied from the web-audio probe. Each write is flushed so a reader can follow the recording while it runs.
"""
import signal, subprocess, sys, time

out = sys.argv[1]
p = subprocess.Popen(["parec", "-d", "auto_null.monitor", "--raw", "--format=float32le", "--rate=48000",
                      "--channels=1", "--latency-msec=5"], stdout=subprocess.PIPE)
stop = False
def on_sig(*_):
    global stop
    stop = True
signal.signal(signal.SIGTERM, on_sig)
signal.signal(signal.SIGINT, on_sig)
n = 0
with open(out + ".f32", "wb") as f, open(out + ".times", "w") as t:
    while not stop:
        b = p.stdout.read1(4096)
        if not b:
            break
        f.write(b)
        f.flush()
        n += len(b)
        t.write(f"{n // 4} {time.time() * 1000:.3f}\n")
        t.flush()
p.terminate()
p.wait()
