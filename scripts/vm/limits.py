"""What the drive judges: how far a recording may depart from its Export, and the known failures of builds.

`judge` is the one place a recording is called good or bad. Every limit is a bound on a figure of
`compare.compare`; none may be widened to make a run pass.

Where the limits come from (the refactor baseline has the tables: `git show b76c589:docs/refactor-baseline.md`).
Each is set against two measured
numbers: the worst figure in the 40 clean check-text runs (5 per build per model, 4 models, main and PR 299;
raw lines outside git) and the smallest planted fault the self-test finds, from the 4 reference Exports
(selftest.py). The rule: a limit sits a third of the way from the worst clean figure to the smallest planted
fault that moves that figure, rounded up to what the figure resolves, and an existing limit that is already
tighter is kept. The self-test plants faults into the Export itself, so its clean floor is 0 ms; a clean
recording through the sink leaves up to 2 ms.

              worst clean   smallest planted fault   limit
departure     2 ms          10 ms (2 ms gap)         6 ms   (rule gives 6: figures come in 2 ms steps)
lag jump      0 ms          30 ms (30 ms cut)        3 ms   (kept: tighter than the rule's 10)
placed share  1.000         0.19 (a lost Block)      0.95   (kept: tighter than the rule's 0.73)
length diff   0.52 s        10.0 s (a lost Block)    1.0 s  (kept: tighter than the rule's 3.7)
start offset  5.4 ms        15.6 ms (first 20 ms missing)    8.8 ms (rule: 5.4 + (15.6 - 5.4) / 3 = 8.8; 15.6 is the smallest of
                            13 sources, a 20 ms clip reads +15.6 to +21.8; the 0.4 s clip, 399.6, is kept as a case)
band          1.04 dB       none: every planted fault is at most 0.65 dB, under a clean Kitten run, so no
                            band limit separates them; 1.5 dB only guards against a gross tilt
level         0.007 dB      0.45 dB (10 s Block silent; halving gives 6.02)   0.2 dB (was 1.0)
"""

from typing import Literal

# name: (limit, worst figure in 40 clean check runs, what the margin is)
LIMITS = {
    # Longest stretch where the recording departs from the Export once the lined-up Export is taken away.
    # A 2 ms gap cut into a word shows as 10 to 20 ms here.
    "max_departure_ms": (6.0, 2.0, "26 of 40 clean runs show none; 14 show a 2 ms edge effect in the first window"),
    # Largest step of the lag between the recording and the Export from one second to the next.
    "max_lag_jump_ms": (3.0, 0.0, "all 40 clean runs hold the lag constant to the sample"),
    # Share of one-second windows that could be placed in the Export at all.
    "min_placed_share": (0.95, 1.0, "all 40 clean runs place every window; a lost Block leaves a fifth of them"),
    # Recording's seconds of sound against the Export's.
    "max_length_diff_s": (1.0, 0.52, "main stops 0.324 to 0.520 s before the Export ends, by model, by this judge's own unplayed_tail_ms (n=48; the 20 clean PR 299 runs show the same cut; reports/pr1g-tailcause.md: the recording equals the Export to its last sample, then digital zero)"),
    # Where the recording starts inside the Export's sound, either way. Judges the opening; the length limit
    # above cannot, because the head and the tail share it. 48 clean recordings read -5.4 to +3.7 ms; a clipped
    # opening of 20 ms reads +15.6 to +21.8 ms, one of 0.4 s reads 399.6 ms.
    "max_offset_ms": (8.8, 5.4, "48 clean recordings read -5.4 to +3.7 ms; first 20 ms missing reads at least +15.6 ms"),
    # Level per band, recording minus Export, each band in dB.
    "max_band_db": (1.5, 1.04, "the 10 to 16 kHz band reads 0.7 dB (Kokoro) to 1.0 dB (Kitten) low through the sink"),
    # Level of the whole recording against the Export, in dB (a halved level is -6).
    "max_level_db": (0.2, 0.007, "the sink passes the level through to 0.01 dB"),
}

# The most sound of the Export that may come after the end of the recording's sound, in ms
# (compare.compare's unplayed_tail_ms). Main stops 0.324 to 0.520 s before the Export ends on every Narration,
# n=48 (a defect of main's playback code, reports/pr1g-tailcause.md), so main's own recordings fail this limit
# by design. The player of PR 2 plays the whole ending: 12 straight runs of the check text on Kokoro in the VM
# read 0.0 ms (10 runs) and 9.9 ms (2 runs). By the rule above the limit sits a third of the way from the worst
# clean figure to the planted 0.4 s stop (selftest.py "stops 0.4 s early"): 9.9 + (400 - 9.9) / 3 = 139.9, 140 ms.
# What it cannot see: a stop under 140 ms early passes.
MAX_UNPLAYED_TAIL_MS = 140.0

# Model and input pairs with their own departure limit in ms, and why. The Export of Supertonic 99M on the
# thesis text has 1 to 1.5 s stretches of low-level hiss (RMS 0.001 to 0.01) where a faithful recording leaves
# a quarter of the hiss behind: both builds show 96 and 98 ms there at the same Export times, so the 6 ms limit
# fails clean runs. The limit sits where the rule above puts it against this cell's own figures: worst clean
# 98 ms; smallest planted fault a 2 s silence, which shows as 1000 ms (a silent second the Export has speech in
# counts whole, compare.follow), so 98 + (1000 - 98) / 3 = 399, and the earlier 154 ms is tighter, so it is
# kept (it was set against a 10 s silence at three positions: 262 ms). Proof: scripts/vm/rejudge.py
# --plant-silence 2 5 10 puts 2, 5 and 10 s of silence at 10, 20 ... 90 % of the sound of both clean
# recordings of this cell; all 54 fail, and both clean recordings pass (98 and 96 ms).
# What this limit cannot see here: a 2 to 20 ms gap (10 to 78 ms on this model) is under the hiss and passes.
# Two clean recordings is all there is: more clean runs on this cell could move the worst figure up.
DEPARTURE_LIMIT_MS = {("supertonic99", "thesis"): 154.0}

# What the controls steps require, as (limit, why).
STEPS = {
    # A seek must move the highlight onto the clicked word this soon; playing on takes tens of seconds.
    "seek_lands_s": (2.5, "real seeks landed in 0.13 s in the earlier runs"),
    # The player's clock after a speed change, against its clock before, as a share of the factor wanted
    # (1.25 from 1.0 is 20 % from no change).
    "speed_ratio_error": (0.08, "the clock's tick times hold the rate to about 1 % over 6 s"),
    # The position a Narration reopens at, against where the app was quit.
    "resume_within_s": (2.0, "the clock shows whole seconds"),
}

# Failures a build is known to have, by build name. A step that fails the way a build is known to fail
# is shown as XFAIL with the reason; the same failure on any other build is a failure.
KNOWN_FAILURES = {
    "main": {
        "silent_after_quit": "a Narration quit mid-generation reopens showing Play and Cancel, and Play makes no sound (lib.rs and supervisor.rs end the Engine group on exit)",
    },
    "pr299": {
        "silent_after_quit": "the same behaviour as main: a Narration quit mid-generation stays silent after reopening",
    },
}


def judge(
    r: dict,
    model: str = "",
    source: str = "",
    tail_limit_ms: float | None | Literal["default"] = "default",
    control_band_db: list[float] | None = None,
) -> list[str]:
    """The ways one comparison (compare.compare's dict) breaks the limits; empty when it passes. `model` and
    `source` name what was narrated, for the pairs in DEPARTURE_LIMIT_MS. `tail_limit_ms` is the unplayed-tail
    limit: "default" reads MAX_UNPLAYED_TAIL_MS now (so setting it at run time counts); None means no limit.
    With a tail limit set, an ending that could not be placed (unplayed_tail_ms None) fails.
    `control_band_db` is band_db of a native player's recording of the same Export through the same sink in the
    same VM. Given, each band is judged against the control's (the 24 to 48 kHz resampler of the sink takes the
    top of the spectrum off every player, so the files' own band figure is not the player's to meet) and the
    absolute figure stops failing; without it the band is judged against the Export as before."""
    if "error" in r:
        return [r["error"]]
    bad = []
    worst_departure = max((ms for _, ms in r["departures"]), default=0.0)
    departure_limit = DEPARTURE_LIMIT_MS.get((model, source), LIMITS["max_departure_ms"][0])
    if worst_departure > departure_limit:
        bad.append(f"departure of {worst_departure:.0f} ms (limit {departure_limit:.0f})")
    tail = r.get("unplayed_tail_ms")
    if tail_limit_ms == "default":
        tail_limit_ms = MAX_UNPLAYED_TAIL_MS
    if tail_limit_ms is not None and tail is None:
        bad.append(f"the end of the recording could not be placed in the Export (tail limit {tail_limit_ms:.0f} ms)")
    elif tail_limit_ms is not None and tail > tail_limit_ms:
        bad.append(f"the last {tail:.0f} ms of the Export never played (limit {tail_limit_ms:.0f})")
    offset = r.get("offset_ms", 0.0)
    if abs(offset) > LIMITS["max_offset_ms"][0]:
        bad.append(f"the recording starts {offset:+.0f} ms into the Export's sound (limit {LIMITS['max_offset_ms'][0]:.1f})")
    if r.get("max_lag_jump_ms", 0.0) > LIMITS["max_lag_jump_ms"][0]:
        bad.append(f"lag jump of {r['max_lag_jump_ms']:.0f} ms (limit {LIMITS['max_lag_jump_ms'][0]:.0f})")
    share = r["windows_placed"] / max(r["windows"], 1)
    if share < LIMITS["min_placed_share"][0]:
        bad.append(f"only {share:.0%} of windows placed (limit {LIMITS['min_placed_share'][0]:.0%})")
    diff = abs(r["recording_sound_s"] - r["export_sound_s"])
    if diff > LIMITS["max_length_diff_s"][0]:
        bad.append(f"sound is {diff:.1f} s longer or shorter than the Export (limit {LIMITS['max_length_diff_s'][0]:.1f})")
    bands = r.get("band_db", [])
    if control_band_db is None:
        worst_band = max((abs(b) for b in bands), default=0.0)
        if worst_band > LIMITS["max_band_db"][0]:
            bad.append(f"a band is {worst_band:.1f} dB off (limit {LIMITS['max_band_db'][0]:.1f})")
    else:
        apart = max((abs(b - c) for b, c in zip(bands, control_band_db)), default=0.0)
        if apart > LIMITS["max_band_db"][0]:
            bad.append(f"a band is {apart:.1f} dB away from the native control's (limit {LIMITS['max_band_db'][0]:.1f})")
    if abs(r.get("level_db", 0.0)) > LIMITS["max_level_db"][0]:
        bad.append(f"level is {r['level_db']:+.1f} dB against the Export (limit {LIMITS['max_level_db'][0]:.1f})")
    return bad
