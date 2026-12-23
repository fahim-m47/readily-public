"""Trimming a Block to its speech, and ramping the edges it exposes."""

import numpy as np
import pytest

from readily_engine.narration.assembly import (
    EDGE_FADE_SECONDS,
    fade_edge,
    trim_silence,
)

RATE = 24_000
FADE = round(EDGE_FADE_SECONDS * RATE)


def speech(seconds: float, value: float = 0.5) -> np.ndarray:
    return np.full(round(seconds * RATE), value, dtype=np.float32)


def silence(seconds: float) -> np.ndarray:
    return np.zeros(round(seconds * RATE), dtype=np.float32)


def trim(pcm: np.ndarray, margin_ms: int = 40) -> np.ndarray:
    return trim_silence(pcm, RATE, lead_margin_ms=margin_ms, tail_margin_ms=margin_ms)


def test_trim_keeps_forty_ms_of_quiet_release_and_onset_on_both_sides():
    padded = np.concatenate([silence(0.1), speech(0.2), silence(0.3)])

    trimmed = trim(padded)

    np.testing.assert_array_equal(
        trimmed, np.concatenate([silence(0.04), speech(0.2), silence(0.04)])
    )


def test_trim_margin_stops_at_the_segment_edges():
    pcm = np.concatenate([silence(0.02), speech(0.2), silence(0.01)])
    np.testing.assert_array_equal(trim(pcm), pcm)


def test_trim_keeps_the_subframe_tail_when_speech_runs_to_the_end():
    pcm = np.concatenate([speech(0.2), speech(0.003)])

    assert len(trim(pcm)) == len(pcm)


def test_trim_of_pure_silence_is_empty():
    assert len(trim(silence(0.5))) == 0


def test_an_exposed_block_edge_ramps_instead_of_stepping():
    out = fade_edge(fade_edge(speech(0.2), RATE, leading=True), RATE, leading=False)

    assert out[0] == 0
    assert out[-1] == 0
    assert np.max(np.abs(np.diff(out))) == pytest.approx(0.5 / (FADE - 1))
    assert np.all(out[FADE:-FADE] == 0.5)
