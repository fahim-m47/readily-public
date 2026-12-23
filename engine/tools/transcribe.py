"""Turn any WAV into the words it says, each with the time it starts and ends.

From another script, with any WAV:

    uv run --project engine python engine/tools/transcribe.py recording.wav

prints one JSON object per line, `{"word": "tide", "start": 3.12, "end": 3.4}`,
with times in seconds from the start of the file. From Python, `transcribe(path)`
returns the same as a list of `Word`.

The recognizer is faster-whisper's small English model, a dev-only dependency
that never ships in the app and is not in the Catalog. The model is fetched
once into `READILY_RECOGNIZER_DIR` (default `~/.cache/readily-recognizer`).
Chosen over a wav2vec2 model by word error rate on the reference Exports; see
the PR description.
"""

import json
import os
import sys
import wave
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

MODEL = "small.en"


@dataclass(frozen=True)
class Word:
    word: str
    start: float
    end: float


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Mono samples in -1..1 and the sample rate, of a 16 or 24-bit WAV."""
    with wave.open(str(path)) as wav:
        width, rate, channels = (
            wav.getsampwidth(),
            wav.getframerate(),
            wav.getnchannels(),
        )
        raw = wav.readframes(wav.getnframes())
    if width == 3:
        triples = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        ints = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
        samples = np.where(ints >= 1 << 23, ints - (1 << 24), ints) / float(1 << 23)
    elif width == 2:
        samples = np.frombuffer(raw, dtype=np.int16) / float(1 << 15)
    else:
        raise ValueError(f"unsupported sample width {width}")
    return samples.reshape(-1, channels).mean(axis=1), rate


def _recognizer() -> WhisperModel:
    folder = Path(
        os.environ.get("READILY_RECOGNIZER_DIR", "~/.cache/readily-recognizer")
    ).expanduser()
    return WhisperModel(
        MODEL, device="cpu", compute_type="int8", download_root=str(folder)
    )


def transcribe(wav: Path) -> list[Word]:
    """The words spoken in `wav` with their start and end seconds."""
    samples, rate = read_wav(wav)
    at_16k = np.interp(
        np.linspace(0, len(samples) - 1, int(len(samples) * 16000 / rate)),
        np.arange(len(samples)),
        samples,
    ).astype(np.float32)
    segments, _ = _recognizer().transcribe(at_16k, language="en", word_timestamps=True)
    return [
        Word(word.word.strip(), word.start, word.end)
        for segment in segments
        for word in segment.words or []
    ]


def main() -> None:
    for word in transcribe(Path(sys.argv[1])):
        print(json.dumps(asdict(word)))


if __name__ == "__main__":
    main()
