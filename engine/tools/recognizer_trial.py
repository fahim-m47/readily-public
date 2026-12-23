"""The trial that chose the speech recognizer: faster-whisper small.en against
wav2vec2-base-960h (quantized ONNX), by word error rate on the reference Exports.

    uv run --project engine python engine/tools/recognizer_trial.py \\
        W2V_DIR FILE.wav ...

W2V_DIR holds `onnx/model_quantized.onnx` and `vocab.json` from the Hugging Face
repository Xenova/wav2vec2-base-960h. Prints one line per WAV with each
recognizer's error rate and seconds. Only word error rate was compared. Whether
either recognizer's word times are accurate was not: the highlight checks that
use `transcribe.py`'s times have not been validated against known times.
Whisper won every file, so wav2vec2 is not a dependency of the repository.
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime
from audio_checks import spoken_words, word_error_rate
from reference_stats import SPOKEN
from transcribe import read_wav, transcribe

CHUNK_SECONDS = 20
SAMPLE_RATE = 16_000


def wav2vec2_words(
    session: onnxruntime.InferenceSession,
    vocabulary: dict[int, str],
    samples: np.ndarray,
) -> list[str]:
    """Greedy CTC decode of 16 kHz audio, in chunks the model takes."""
    samples = (samples - samples.mean()) / (samples.std() + 1e-7)
    step = CHUNK_SECONDS * SAMPLE_RATE
    ids: list[np.ndarray] = []
    for start in range(0, len(samples), step):
        chunk = samples[start : start + step].astype(np.float32)[None]
        logits = session.run(None, {session.get_inputs()[0].name: chunk})[0][0]
        ids.append(logits.argmax(-1))
    text, previous = "", -1
    for index in np.concatenate(ids):
        if index not in (previous, 0):
            text += vocabulary[int(index)]
        previous = index
    return spoken_words(text.replace("|", " "))


def main() -> None:
    folder = Path(sys.argv[1])
    session = onnxruntime.InferenceSession(folder / "onnx" / "model_quantized.onnx")
    vocabulary = {
        index: token
        for token, index in json.loads((folder / "vocab.json").read_text()).items()
    }
    for name in sys.argv[2:]:
        path = Path(name)
        started = time.monotonic()
        whisper = spoken_words(" ".join(word.word for word in transcribe(path)))
        whisper_seconds = time.monotonic() - started
        samples, rate = read_wav(path)
        at_16k = np.interp(
            np.linspace(0, len(samples) - 1, int(len(samples) * SAMPLE_RATE / rate)),
            np.arange(len(samples)),
            samples,
        )
        started = time.monotonic()
        wav2vec2 = wav2vec2_words(session, vocabulary, at_16k)
        print(
            f"{path.name} whisper {word_error_rate(SPOKEN, whisper):.3f}"
            f" ({whisper_seconds:.0f} s)"
            f" wav2vec2 {word_error_rate(SPOKEN, wav2vec2):.3f}"
            f" ({time.monotonic() - started:.0f} s)",
            flush=True,
        )


if __name__ == "__main__":
    main()
