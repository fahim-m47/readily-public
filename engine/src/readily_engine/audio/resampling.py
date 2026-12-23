"""NumPy polyphase resampling to the rate a Voice Model needs."""

from math import gcd

import numpy as np

from readily_engine.audio import FloatPcm


def _lowpass(up: int, down: int) -> FloatPcm:
    """Match the well-known resample_poly default: 20 taps per max factor."""
    max_rate = max(up, down)
    half_length = 10 * max_rate
    positions = np.arange(2 * half_length + 1, dtype=np.float64) - half_length
    cutoff = 1 / max_rate
    taps = cutoff * np.sinc(cutoff * positions)
    taps *= np.kaiser(len(taps), 5.0)
    taps /= taps.sum()
    return np.asarray(taps * up, dtype=np.float32)


def _output_length(filter_length: int, input_length: int, up: int, down: int) -> int:
    if input_length == 0:
        return 0
    return ((input_length - 1) * up + filter_length - 1) // down + 1


def _upfirdn(taps: FloatPcm, pcm: FloatPcm, up: int, down: int) -> FloatPcm:
    """Apply an FIR to an upsampled signal without materializing inserted zeros."""
    output_length = _output_length(len(taps), len(pcm), up, down)
    output = np.zeros(output_length, dtype=np.float32)
    # For j = residue + k*up, (j*down) mod up is constant. Each residue
    # therefore uses one phase of the FIR and strided source windows.
    for residue in range(min(up, output_length)):
        output_indices = np.arange(residue, output_length, up)
        phase = (residue * down) % up
        phase_taps = taps[phase::up]
        source_end = (output_indices * down) // up
        source_indices = source_end[:, None] - np.arange(len(phase_taps))[None, :]
        valid = (source_indices >= 0) & (source_indices < len(pcm))
        samples = np.zeros(source_indices.shape, dtype=np.float32)
        samples[valid] = pcm[source_indices[valid]]
        output[output_indices] = samples @ phase_taps
    return output


def resample_poly(pcm: FloatPcm, source_rate: int, target_rate: int) -> FloatPcm:
    """Resample mono float PCM by a reduced rational polyphase FIR.

    This is the in-engine equivalent of ``scipy.signal.resample_poly``.
    SciPy itself is intentionally not shipped: ADR 0006 rejects the copyleft
    runtime libraries its macOS wheels may bundle.
    """
    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("sample rates must be positive")
    if pcm.ndim != 1:
        raise ValueError("playback PCM must be mono")
    if source_rate == target_rate or len(pcm) == 0:
        return pcm

    factor = gcd(source_rate, target_rate)
    up = target_rate // factor
    down = source_rate // factor
    taps = _lowpass(up, down)
    half_length = (len(taps) - 1) // 2
    pre_pad = down - half_length % down
    pre_remove = (half_length + pre_pad) // down
    output_length = (len(pcm) * up + down - 1) // down
    taps = np.pad(taps, (pre_pad, 0))
    while _output_length(len(taps), len(pcm), up, down) < pre_remove + output_length:
        taps = np.pad(taps, (0, 1))

    filtered = _upfirdn(taps, np.asarray(pcm, dtype=np.float32), up, down)
    return np.asarray(
        filtered[pre_remove : pre_remove + output_length], dtype=np.float32
    )
