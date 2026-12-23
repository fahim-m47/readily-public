"""A Block file's speech is trimmed and faded, and the pause after it is the
author's dial for that boundary."""

import wave
from pathlib import Path

import numpy as np
import pytest

from readily_engine.catalog import PausePolicy
from readily_engine.chunking import Boundary
from readily_engine.narration.blockfile import (
    BlockPlace,
    block_path,
    prepare_block,
    write_block_file,
)

RATE = 24_000
POLICY = PausePolicy(pause_sentence_ms=300, pause_paragraph_break_ms=700)


def padded_tone() -> np.ndarray:
    silence = np.zeros(RATE // 2, dtype=np.float32)
    tone = np.full(RATE, 0.5, dtype=np.float32)
    return np.concatenate([silence, tone, silence])


def read_24_bit(path: Path) -> tuple[int, np.ndarray]:
    with wave.open(str(path)) as wav:
        assert wav.getsampwidth() == 3
        raw = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.uint8)
        rate = wav.getframerate()
    triples = raw.reshape(-1, 3).astype(np.int32)
    value = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
    value = np.where(value >= 1 << 23, value - (1 << 24), value)
    return rate, value.astype(np.float64) / 8_388_607


def place(boundary: Boundary, *, last: bool = False) -> BlockPlace:
    return BlockPlace(POLICY, previous=None, boundary=boundary, last=last)


@pytest.mark.parametrize(
    ("boundary", "last", "pause_ms"),
    [
        (Boundary.SENTENCE, False, 300),
        (Boundary.PARAGRAPH, False, 700),
        (Boundary.MID_SENTENCE, False, 0),
        (Boundary.PARAGRAPH, True, 0),
    ],
)
def test_the_pause_is_the_dial_for_the_boundary(
    boundary: Boundary, last: bool, pause_ms: int
) -> None:
    audio = prepare_block(padded_tone(), RATE, place(boundary, last=last))

    assert audio.pause_frames == RATE * pause_ms // 1000


def test_the_file_holds_trimmed_faded_speech_then_the_pause(tmp_path: Path) -> None:
    audio = prepare_block(padded_tone(), RATE, place(Boundary.SENTENCE))
    written = write_block_file(block_path(tmp_path, "n", 0), audio)
    rate, pcm = read_24_bit(written)

    speech = len(pcm) - audio.pause_frames
    margin = RATE * 40 // 1000
    assert rate == RATE
    assert RATE <= speech <= RATE + 2 * margin
    assert pcm[0] == 0.0
    assert abs(pcm[speech // 2] - 0.5) < 1e-3
    assert not pcm[speech:].any()


def test_a_mid_sentence_seam_keeps_no_trim_margin_on_either_side() -> None:
    # The margin protects a release before an authored pause. Kept at a
    # seam that is butt-joined onto speech, it would put silence in the word.
    margin = RATE * 40 // 1000
    kept = prepare_block(padded_tone(), RATE, place(Boundary.SENTENCE))
    joined = prepare_block(
        padded_tone(),
        RATE,
        BlockPlace(
            POLICY,
            previous=Boundary.MID_SENTENCE,
            boundary=Boundary.MID_SENTENCE,
            last=False,
        ),
    )

    assert len(kept.speech) - len(joined.speech) >= 2 * margin - 1
    assert abs(len(joined.speech) - RATE) < margin // 4


def test_a_block_of_only_silence_is_refused() -> None:
    with pytest.raises(ValueError, match="silence"):
        prepare_block(np.zeros(RATE, dtype=np.float32), RATE, place(Boundary.SENTENCE))
