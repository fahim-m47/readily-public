"""One Block's audio file: the speech the model made, trimmed and faded, then
the pause the author's dials ask for after it.

The Engine writes a file per Block and the player plays the files, so every
decision about where speech starts, where it ends and how long the silence
after it is made here, once, and the player only schedules the files.
"""

import os
import wave
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import numpy as np

from readily_engine.audio import FloatPcm
from readily_engine.audio.encoding import wav_bytes, write_wav
from readily_engine.audio.stretch import TimeStretch
from readily_engine.catalog import PausePolicy
from readily_engine.chunking import Boundary
from readily_engine.narration.assembly import (
    fade_edge,
    trim_margins,
    trim_range,
)

BLOCK_FILE_SUFFIX = ".wav"
_PCM24_PEAK = 8_388_607


@dataclass(frozen=True)
class BlockAudio:
    """A Block's speech ready to write: the samples, where the model's own
    padding ended (its words are timed from there), and the pause after."""

    speech: FloatPcm
    sample_rate: int
    trim_start_frames: int
    pause_frames: int


@dataclass(frozen=True)
class BlockPlace:
    """Where a Block sits in its Narration: the boundary before it and after
    it, whether it is the last, and the pause dials stored with the Narration."""

    policy: PausePolicy
    previous: Boundary | None
    boundary: Boundary
    last: bool


def block_path(home: Path, narration_id: str, n: int) -> Path:
    return home / narration_id / f"{n}{BLOCK_FILE_SUFFIX}"


# The silence after a Block: the paragraph or sentence pause its boundary
# names, none mid-sentence, and none after the last Block.
def pause_ms(policy: PausePolicy, boundary: Boundary, *, last: bool) -> int:
    if last:
        return 0
    match boundary:
        case Boundary.PARAGRAPH:
            return policy.pause_paragraph_break_ms
        case Boundary.SENTENCE:
            return policy.pause_sentence_ms
        case Boundary.MID_SENTENCE:
            return 0


# Trim what the model synthesized to its speech, fade both edges, and work out
# the pause. `place.previous` decides whether the leading edge faces a
# mid-sentence seam. Raises when the
# model made only silence, so that Block fails rather than playing nothing.
def prepare_block(
    pcm: FloatPcm,
    sample_rate: int,
    place: BlockPlace,
) -> BlockAudio:
    lead, tail = trim_margins(place.policy, place.previous, place.boundary)
    start, end = trim_range(pcm, sample_rate, lead_margin_ms=lead, tail_margin_ms=tail)
    if end <= start:
        raise ValueError("the model made only silence")
    speech = fade_edge(pcm[start:end], sample_rate, leading=True)
    speech = fade_edge(speech, sample_rate, leading=False)
    pause = round(
        sample_rate * pause_ms(place.policy, place.boundary, last=place.last) / 1000
    )
    return BlockAudio(speech.astype(np.float32), sample_rate, start, pause)


# Write the Block file under a temporary name beside its final one. The caller
# renames it into place once the store agrees the Block is wanted, so a
# half-written file is never served.
def write_block_file(path: Path, audio: BlockAudio) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    pcm = np.concatenate([audio.speech, np.zeros(audio.pause_frames, dtype=np.float32)])
    write_wav(temporary, pcm, audio.sample_rate)
    return temporary


# Decode a Block file's 24-bit mono WAV back to float PCM and its rate.
_SAMPLE_BYTES = 3


def read_block_pcm(contents: bytes) -> tuple[FloatPcm, int]:
    with wave.open(BytesIO(contents)) as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != _SAMPLE_BYTES:
            raise ValueError("a Block file is mono 24-bit")
        rate = wav.getframerate()
        raw = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.uint8)
    triples = raw.reshape(-1, 3).astype(np.int32)
    value = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
    value = np.where(value >= 1 << 23, value - (1 << 24), value)
    return (value.astype(np.float64) / _PCM24_PEAK).astype(np.float32), rate


@dataclass(frozen=True)
class StretchedBlock:
    """A Block file at a speed: its WAV bytes, and the seconds of speech in
    them before the pause."""

    wav: bytes
    speech_sec: float


# Play a Block's file at `speed`. Speech is time-stretched; the pause is
# silence cut to length, never stretched. Nothing stretched is stored.
def stretch_block(
    contents: bytes, *, speech_frames: int, speed: float
) -> StretchedBlock:
    pcm, rate = read_block_pcm(contents)
    stretcher = TimeStretch(rate)
    try:
        body = stretcher.feed(pcm[:speech_frames], speed).pcm
        tail = stretcher.flush().pcm
    finally:
        stretcher.close()
    speech = np.concatenate([body, tail])
    pause = round((len(pcm) - speech_frames) / speed)
    out = np.concatenate([speech, np.zeros(pause, dtype=np.float32)])
    return StretchedBlock(wav_bytes(out, rate), len(speech) / rate)
