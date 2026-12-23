"""The polyphase resampler keeps a tone's pitch and length."""

import numpy as np
import pytest

from readily_engine.audio.resampling import resample_poly


def tone(rate: int, hertz: float = 440.0, seconds: float = 0.5) -> np.ndarray:
    t = np.arange(round(rate * seconds)) / rate
    return np.sin(2 * np.pi * hertz * t).astype(np.float32)


@pytest.mark.parametrize(("source", "target"), [(24_000, 48_000), (44_100, 24_000)])
def test_a_tone_keeps_its_pitch_and_length(source: int, target: int) -> None:
    out = resample_poly(tone(source), source, target)

    assert len(out) == pytest.approx(0.5 * target, abs=2)
    spectrum = np.abs(np.fft.rfft(out))
    assert np.argmax(spectrum) * target / len(out) == pytest.approx(440, abs=3)


def test_the_same_rate_returns_the_audio_untouched() -> None:
    pcm = tone(24_000)

    assert resample_poly(pcm, 24_000, 24_000) is pcm
