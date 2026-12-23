"""Compares what the VM's sound output played with the audio Readily stored for the same Narration.

The detectors are the ones the owner's Mac check uses (handoff/mac/readily_mac_check.py, copied
unchanged apart from `at_rate`): `follow` places each second of the recording in the Export and reports
the lag (a constant offset is a lag that does not move), every stretch where the recording departs
from the Export once the lined-up Export is taken away (a gap cut into a waveform, a repeat, a tick),
and how well the two agree; `band_levels` gives the level per frequency band. Numpy only.

`compare(recording, rate, export, export_rate)` returns the figures the report prints. `selftest.py`
plants known faults and shows they are found.
"""
from pathlib import Path
import wave

import numpy as np

BANDS = ((80, 300), (300, 1000), (1000, 3000), (3000, 6000), (6000, 10000), (10000, 16000))


def at_rate(pcm: np.ndarray, rate: int, target: int) -> np.ndarray:
    """Resample `pcm` to `target` in the frequency domain, keeping its length in seconds."""
    if rate == target:
        return pcm
    size = round(len(pcm) * target / rate)
    spectrum = np.fft.rfft(pcm)
    wanted = size // 2 + 1
    spectrum = spectrum[:wanted] if wanted < len(spectrum) else np.pad(spectrum, (0, wanted - len(spectrum)))
    return (np.fft.irfft(spectrum, size) * size / len(pcm)).astype(np.float32)


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as source:
        rate, width, channels = source.getframerate(), source.getsampwidth(), source.getnchannels()
        raw = source.readframes(source.getnframes())
    if width == 3:
        parts = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        pcm = parts[:, 0] | (parts[:, 1] << 8) | (parts[:, 2] << 16)
        pcm = np.where(pcm >= 1 << 23, pcm - (1 << 24), pcm)
    else:
        pcm = np.frombuffer(raw, dtype={2: np.int16, 4: np.int32}[width])
    return (pcm.reshape(-1, channels).mean(axis=1) / 2 ** (8 * width - 1)).astype(np.float32), rate


def quiet_floor(pcm: np.ndarray, rate: int) -> float:
    """The level below which a 5 ms frame counts as quiet: 1 % of loud speech."""
    frame = rate // 200
    peaks = np.abs(pcm[: len(pcm) // frame * frame]).reshape(-1, frame).max(axis=1)
    return float(np.percentile(peaks[peaks > 0], 95) * 0.01) if peaks.any() else 0.0


def quiet_runs(pcm: np.ndarray, rate: int, floor: float | None = None) -> tuple[int, int, np.ndarray, np.ndarray]:
    """Where the sound starts and ends (samples), and every quiet run of 60 ms
    or more in between: start in seconds after the first sound, length in ms.
    Pass one `floor` to measure two recordings by the same yardstick.

    A frame at or under the floor is quiet and one over twice the floor is
    sound. A frame in between stays what the frame before it was, so noise
    that sits at the floor cannot split a pause in one recording and not in
    its copy."""
    frame = rate // 200
    peaks = np.abs(pcm[: len(pcm) // frame * frame]).reshape(-1, frame).max(axis=1)
    level = quiet_floor(pcm, rate) if floor is None else floor
    sure = (peaks <= level) | (peaks > 2 * level)
    last_sure = np.maximum.accumulate(np.where(sure, np.arange(len(peaks)), 0))
    loud = np.flatnonzero(peaks[last_sure] > 2 * level)
    if not len(loud):
        return 0, 0, np.array([]), np.array([])
    quiet = np.ones(loud[-1] - loud[0] + 1, dtype=np.int8)
    quiet[loud - loud[0]] = 0
    edges = np.flatnonzero(np.diff(np.concatenate(([0], quiet, [0]))))
    starts, lengths = edges[::2], edges[1::2] - edges[::2]
    keep = lengths >= 12
    return loud[0] * frame, (loud[-1] + 1) * frame, starts[keep] * frame / rate, lengths[keep] * 5.0


# The sample peak, as a share of loud speech, above which what is left of the
# tap counts as a tick. A lone spike is too short to lift a 2 ms average.
TICK = 0.05


def follow(tap: np.ndarray, export: np.ndarray, rate: int) -> tuple[np.ndarray, np.ndarray]:
    """The tap against the Export, a second at a time. Returns two tables.

    The last second ends at the end of the tap and overlaps the one before it
    unless the tap is a whole number of seconds long.

    Rows: seconds into the tap, how far the tap runs behind the Export in ms,
    and how well the two agree in dB between 100 Hz and 8 kHz (higher is
    closer; 30 dB is 0.1 % of the energy).

    Departures: every stretch where what is left of the tap, once the lined-up
    Export is taken away, is louder than 5 % of loud speech over 2 ms, or has
    one sample above TICK of it: seconds into the tap and length in ms. A
    dropout shows up here, and so do a tick in a pause and a cut or a repeat
    inside a second; a faithful copy leaves nothing. A whole second of digital
    silence is also a departure where the Export holds speech at that spot. A
    cut or a repeat that falls between two seconds only moves the lag, so the
    two tables are read together.

    A second is looked for within 250 ms of where the one before it sat. One
    that fits nowhere there is looked for up to 3 s away, so a clipped opening
    or a long gap moves the lag once and does not mark everything after it."""
    window, near, far, edge, step = rate, rate // 4, 3 * rate, 256, rate // 500
    padded = np.concatenate((np.zeros(far, np.float32), export, np.zeros(far + window, np.float32)))
    shape = np.hanning(window)
    freqs = np.fft.rfftfreq(window, 1 / rate)
    band = (freqs >= 100) & (freqs <= 8000)
    shifts = np.linspace(-1, 1, 41)
    turns = np.exp(-2j * np.pi * np.outer(shifts, freqs[band]) / rate)
    levels = np.sqrt((tap[: len(tap) // step * step].reshape(-1, step) ** 2).mean(axis=1))
    loud = np.percentile(levels[levels > 0], 95) if levels.any() else 1.0

    def place(piece: np.ndarray, at: int, reach: int) -> int | None:
        """Where in `padded`, within `reach` of `at`, the Export leaves the
        least behind once it is scaled to fit `piece`. The plain peak of the
        correlation would favour whichever spot puts the loudest Export under
        the piece, which misplaces a second that is mostly pause."""
        low = at - reach
        if low < 0 or low + window + 2 * reach > len(padded):
            return None
        span = padded[low : low + window + 2 * reach]
        match = np.fft.irfft(np.fft.rfft(span) * np.conj(np.fft.rfft(piece, len(span))), len(span))[: 2 * reach + 1]
        energy = np.cumsum(np.concatenate(([0.0], span.astype(np.float64) ** 2)))
        under = energy[window : window + 2 * reach + 1] - energy[: 2 * reach + 1]
        return low + int(np.argmax(np.maximum(match, 0) ** 2 / np.maximum(under, 1e-9)))

    def fit(piece: np.ndarray, spot: int) -> tuple[float, int, float] | None:
        """The gain and the shift of under a sample that fit the Export at
        `spot` to `piece`, and how well they agree then, in dB."""
        ours = np.fft.rfft(piece * shape)[band]
        theirs = np.fft.rfft(padded[spot : spot + window] * shape)[band] * turns
        power = (np.abs(theirs[0]) ** 2).sum()
        if power == 0:
            return None
        gains = (theirs.conj() * ours).sum(axis=1).real / power
        misses = (np.abs(ours - gains[:, None] * theirs) ** 2).sum(axis=1)
        turn = int(np.argmin(misses))
        return gains[turn], turn, 10 * np.log10((np.abs(ours) ** 2).sum() / max(misses[turn], 1e-20))

    rows, placed, lag, marks, silent = [], [], 0, [], []
    # One second at a time, then a last second that ends where the tap ends, so a fault in the
    # remainder (or in the last whole second) is judged too. It overlaps the one before it.
    for start in [*range(0, len(tap) - window, window), len(tap) - window]:
        piece = tap[start : start + window]
        if np.sqrt(np.mean(piece**2)) < 1e-3:
            silent.append((start, start - lag + far))
            continue
        spot = place(piece, start - lag + far, near)
        if spot is None:
            break
        fitted = fit(piece, spot)
        if fitted is None or fitted[2] < 10:
            wider = place(piece, start - lag + far, far)
            refit = None if wider is None else fit(piece, wider)
            if refit is not None and (fitted is None or refit[2] > fitted[2] + 10):
                spot, fitted = wider, refit
        if fitted is None:
            continue
        gain, turn, agreement = fitted
        lag = start + far - spot
        rows.append((start / rate, lag / rate * 1000, agreement))
        placed.append((start, spot, gain, turn))
    # What is left of each second once the Export is taken away, with one gain
    # for the whole run. A second's own gain is pulled down by a dropout
    # inside it, which would spread the dropout over the rest of that second.
    gain = float(np.median([gain for _, _, gain, _ in placed])) if placed else 1.0
    for start, spot, _, turn in placed:
        # Over a slightly wider piece, so the shift's wrap-around lands
        # outside the second being judged.
        before = min(edge, start, spot)
        size = before + window + min(edge, len(tap) - start - window, len(padded) - spot - window)
        wide = np.fft.rfftfreq(size, 1 / rate)
        rest = np.fft.rfft(tap[start - before : start - before + size]) - gain * np.fft.rfft(
            padded[spot - before : spot - before + size]
        ) * np.exp(-2j * np.pi * shifts[turn] * wide / rate)
        rest[(wide < 100) | (wide > 8000)] = 0
        left = np.fft.irfft(rest, size)[before : before + window]
        frames = left[: window // step * step].reshape(-1, step)
        heard = np.sqrt((frames**2).mean(axis=1))
        marks.extend(start + step * np.flatnonzero((heard > 0.05 * loud) | (np.abs(frames).max(axis=1) > TICK * loud)))
    # A second of the tap with nothing in it cannot be placed, so it is in neither table. Where the lined-up
    # Export holds speech at that spot, the whole second is one departure: without this a stretch of silence
    # planted in a recording is invisible wherever the speech around it is quiet (Supertonic 99M's thesis).
    for start, spot in silent:
        if 0 <= spot <= len(padded) - window and np.sqrt(np.mean(padded[spot : spot + window] ** 2)) > 0.05 * loud:
            marks.extend(start + step * np.arange(window // step))
    found = np.sort(np.array(marks, dtype=np.int64))
    if not len(found):
        return np.array(rows).reshape(-1, 3), np.empty((0, 2))
    breaks = np.flatnonzero(np.diff(found) > 5 * step)
    firsts, lasts = found[np.concatenate(([0], breaks + 1))], found[np.concatenate((breaks, [len(found) - 1]))]
    return np.array(rows).reshape(-1, 3), np.column_stack((firsts / rate, (lasts - firsts + step) / rate * 1000))



def lag_summary(track: np.ndarray) -> str:
    """The range of the lag in follow's first table, and each jump in it. A
    lag that falls means the tap skipped audio. One that rises means it played
    something extra: a repeat or a silence.

    A second that agrees with the Export by under 10 dB was not really placed,
    so its lag is left out. A jump is named by the span of the two seconds it
    lies between, from the start of the first to the end of the second. When
    hardly any second was placed, only the rough range is given: a lag that
    grows through the run is playback at the wrong rate."""
    placed = track[track[:, 2] >= 10]
    if len(placed) < 2:
        return f"roughly {track[:, 1].min():.1f} to {track[:, 1].max():.1f} ms; the tap is too unlike the Export to count jumps"
    skipped = f", {len(track) - len(placed)} s left out as too unlike the Export to place" if len(placed) < len(track) else ""
    lags = placed[:, 1]
    steps = np.diff(lags)
    jumps = np.flatnonzero(np.abs(steps) > 5)
    where = "; ".join(
        f"between {placed[i, 0]:.0f} and {placed[i + 1, 0] + 1:.0f} s, {abs(steps[i]):.0f} ms {'missing' if steps[i] < 0 else 'added (a repeat or a silence)'}"
        for i in jumps[:8]
    )
    return f"{lags.min():.1f} to {lags.max():.1f} ms, jumps over 5 ms: {len(jumps)}" + (f" ({where})" if len(jumps) else "") + skipped


def departures(stretches: np.ndarray) -> str:
    if not len(stretches):
        return "none"
    listed = " ".join(f"{at:.2f}:{ms:.0f}" for at, ms in stretches[:8])
    return f"{len(stretches)}, {stretches[:, 1].sum():.0f} ms in all; first (s:ms) {listed}"


def spectrum(pcm: np.ndarray, rate: int) -> tuple[np.ndarray, np.ndarray]:
    size = 4096
    starts = np.arange(0, len(pcm) - size, size // 2)
    frames = pcm[starts[:, None] + np.arange(size)] * np.hanning(size)
    return np.fft.rfftfreq(size, 1 / rate), (np.abs(np.fft.rfft(frames, axis=1)) ** 2).mean(axis=0)


def band_levels(freqs: np.ndarray, power: np.ndarray) -> np.ndarray:
    total = power[(freqs >= 80) & (freqs < 16000)].sum()
    return np.array([10 * np.log10(power[(freqs >= low) & (freqs < high)].sum() / total + 1e-12) for low, high in BANDS])


def ripple(freqs: np.ndarray, tap: np.ndarray, export: np.ndarray) -> tuple[float, float]:
    """How unevenly the tap's spectrum differs from the Export's between 200 Hz
    and 8 kHz, in dB, and the echo delay in ms the unevenness would fit. A
    faithful copy is flat; a copy mixed with a delayed copy of itself sounds
    hollow and ripples."""
    band = (freqs >= 200) & (freqs <= 8000)
    ratio = 10 * np.log10((tap[band] + 1e-20) / (export[band] + 1e-20))
    ratio -= ratio.mean()
    periods = np.abs(np.fft.rfft(ratio * np.hanning(len(ratio))))
    return float(ratio.std()), 1000 * (2 + int(np.argmax(periods[2:]))) / 7800


def pause_summary(lengths: np.ndarray) -> str:
    if not len(lengths):
        return "none"
    return f"{len(lengths)}, median {np.median(lengths):.0f} ms, longest {lengths.max():.0f} ms, total {lengths.sum() / 1000:.1f} s"



def sound_span(pcm: np.ndarray, rate: int, floor: float) -> tuple[int, int]:
    """First and last sample of sound, by the same yardstick as `quiet_runs`. The end is pulled back from
    the end of the last loud 5 ms frame to the last sample over `floor` inside it, so a recording that
    stops dead mid-frame does not end in a sliver of silence that the Export is still speaking over."""
    first, last, _, _ = quiet_runs(pcm, rate, floor)
    if last > first:
        inside = np.flatnonzero(np.abs(pcm[max(last - rate // 200, first) : last]) > floor)
        last = max(last - rate // 200, first) + int(inside[-1]) + 1 if len(inside) else last
    return first, last


def compare(recording: np.ndarray, rate: int, export: np.ndarray, export_rate: int) -> dict:
    """One Narration's recording against its Export, both mono. Returns plain numbers:
    offset_ms (where the recording starts inside the Export's sound, negative when it
    is late), lag_range_ms, jumps (lag steps over 5 ms), departures (list of [second, ms]),
    unplayed_tail_ms (the Export's sound after the lag-corrected end of the recording's sound; about
    0 when the whole ending played, the length of the stop when the recording stops early; None when the
    recording's last second could not be placed in the Export, so its end is not known),
    agreement_db (median and worst 5 %), band_db (recording minus Export, per band), level_db
    (the whole recording's level against the Export's, in dB), max_lag_jump_ms."""
    reference = at_rate(export, export_rate, rate)
    floor = quiet_floor(recording, rate)
    first, last = sound_span(recording, rate, floor)
    ref_first, ref_last = sound_span(reference, rate, floor)
    heard = recording[first:last]
    out = {"recording_sound_s": len(heard) / rate, "export_sound_s": (ref_last - ref_first) / rate}
    if len(heard) <= 2 * rate:
        out["error"] = "less than 2 s of sound in the recording"
        return out
    track, apart = follow(heard, reference[ref_first:ref_last], rate)
    placed = track[track[:, 2] >= 10]
    out["windows"] = len(track)
    out["windows_placed"] = len(placed)
    if len(placed) >= 2:
        lags = placed[:, 1]
        steps = np.diff(lags)
        out["offset_ms"] = float(-lags[0])
        out["lag_range_ms"] = [float(lags.min()), float(lags.max())]
        out["jumps"] = [[float(placed[i, 0]), float(steps[i])] for i in np.flatnonzero(np.abs(steps) > 5)]
        out["max_lag_jump_ms"] = float(np.abs(steps).max())
        # The last window ends where the tap ends, so its lag places the tap's end in the Export. When that
        # window could not be placed (a lost Block leaves the rest of the tap unplaced), the end is not known:
        # the earlier lag would count the lost audio as an unplayed ending.
        if track[-1, 2] >= 10:
            played_to = len(heard) - lags[-1] / 1000 * rate
            out["unplayed_tail_ms"] = float((ref_last - ref_first - played_to) / rate * 1000)
        else:
            out["unplayed_tail_ms"] = None
    out["departures"] = [[float(at), float(ms)] for at, ms in apart]
    fit = track[:, 2]
    out["agreement_db"] = [float(np.median(fit)), float(np.percentile(fit, 5))]
    same = reference[ref_first : ref_first + len(heard)]
    if len(same) > 8192:
        freqs, tap_power = spectrum(heard, rate)
        _, ref_power = spectrum(same, rate)
        out["band_db"] = [float(x) for x in band_levels(freqs, tap_power) - band_levels(freqs, ref_power)]
        out["unevenness_db"] = ripple(freqs, tap_power, ref_power)[0]
        out["level_db"] = float(20 * np.log10(np.sqrt(np.mean(heard**2)) / max(np.sqrt(np.mean(same**2)), 1e-12)))
    return out


def first_sound(recording: np.ndarray, rate: int, after: int = 0, level: float = 0.002) -> int | None:
    """Index of the first sample at or after `after` whose magnitude passes `level`. The sink is digital silence
    when nothing plays, so any sample over a couple of thousandths is the app's sound."""
    loud = np.flatnonzero(np.abs(recording[after:]) > level)
    return int(loud[0]) + after if len(loud) else None
