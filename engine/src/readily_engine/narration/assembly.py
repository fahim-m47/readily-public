"""Trim a Block to its speech and ramp the edges it exposes (ADR 0002 §4).

Voice Models pad every utterance with silence of their own choosing, so the
pause a listener hears at a seam is authored by the Block file, as data from
the Catalog entry's tunables, never left to whatever the model emitted. These
are the pure pieces it uses: where the speech is, how much margin each side
keeps, and the ramp that stops a trimmed edge from clicking.

Pure NumPy over mono float PCM, no audio device and no model — so it tests
in full on ubuntu CI (engine/README.md § "Test layout").
"""

import numpy as np

from readily_engine.audio import FloatPcm
from readily_engine.audio.artifacts import SILENCE_RMS, frame_rms
from readily_engine.catalog import PausePolicy
from readily_engine.chunking import Boundary

# Silence is measured in the same 10ms frames as the crackle scrubber, so
# every part of the Engine agrees about where a pause starts.
_FRAME_SECONDS = 0.01


def trim_range(
    pcm: FloatPcm, sample_rate: int, *, lead_margin_ms: int, tail_margin_ms: int
) -> tuple[int, int]:
    """Locate the model's own leading and trailing padding off one Segment.

    Frames are judged against `SILENCE_RMS`; everything from the first
    active frame to the last stays, with a margin on each side for quiet
    releases and breaths. The margins are the pause policy's: version 1
    Narrations use zero to keep their original timeline, and a side that
    opens or closes a mid-sentence split uses zero so the halves join
    speech to speech. All-silent input trims to nothing.
    """
    frame_width = max(1, round(sample_rate * _FRAME_SECONDS))
    _frames, rms = frame_rms(pcm, frame_width)
    active = np.flatnonzero(rms > SILENCE_RMS)
    if not len(active):
        return 0, 0
    start = int(active[0]) * frame_width
    end = int(active[-1] + 1) * frame_width
    if int(active[-1]) == len(rms) - 1:
        end = len(pcm)
    lead = round(sample_rate * lead_margin_ms / 1000)
    tail = round(sample_rate * tail_margin_ms / 1000)
    return max(0, start - lead), min(len(pcm), end + tail)


def trim_silence(
    pcm: FloatPcm, sample_rate: int, *, lead_margin_ms: int, tail_margin_ms: int
) -> FloatPcm:
    """Trim a Segment using the same range persisted by Storage."""
    start, end = trim_range(
        pcm, sample_rate, lead_margin_ms=lead_margin_ms, tail_margin_ms=tail_margin_ms
    )
    return pcm[start:end]


def trim_margins(
    policy: PausePolicy, previous: Boundary | None, boundary: Boundary
) -> tuple[int, int]:
    """The (lead, tail) margins a Block between these two seams keeps, in ms.

    A mid-sentence seam is butt-joined onto speech, so the side facing it
    keeps no margin.
    """
    margin = policy.trim_margin_ms
    lead = 0 if previous == Boundary.MID_SENTENCE else margin
    tail = 0 if boundary == Boundary.MID_SENTENCE else margin
    return lead, tail


# The ramp an exposed Segment edge gets. `trim_silence` cuts on frame
# boundaries, so a Segment can open or close part-way up a waveform, and the
# step between that sample and the silence either side of it is a hard edge
# — a click, at the top of every Narration and around every authored pause.
# Three milliseconds is shorter than the onset of any phoneme and long enough
# that nothing steps.
EDGE_FADE_SECONDS = 0.003


# A ramp needs two samples to have a slope at all.
_MIN_FADE_SAMPLES = 2


def fade_edge(pcm: FloatPcm, sample_rate: int, *, leading: bool) -> FloatPcm:
    """Ramp one end of a Segment up from, or down to, silence."""
    fade = min(round(sample_rate * EDGE_FADE_SECONDS), len(pcm))
    if fade < _MIN_FADE_SAMPLES:
        return pcm
    ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
    faded = pcm.copy()
    if leading:
        faded[:fade] *= ramp
    else:
        faded[-fade:] *= ramp[::-1]
    return faded
