"""Print what the real-model checks measure for each WAV: length, peak, share
of clipped samples and word error rate against the check text.

    uv run --project engine python engine/tools/reference_stats.py FILE.wav ...

One line per file, `seconds peak clipped wer words`. Run it over the reference
Exports and over repeat Exports of the same model to see the run-to-run spread
that the thresholds in `tests/real_model_references.toml` must sit outside of.
"""

import sys
from pathlib import Path

import numpy as np
from audio_checks import clipped_share, spoken_words, word_error_rate
from transcribe import read_wav, transcribe

FIXTURES = Path(__file__).parents[1] / "tests" / "fixtures" / "narration"
SPOKEN = spoken_words((FIXTURES / "check-text-spoken.txt").read_text(encoding="utf-8"))


def main() -> None:
    for name in sys.argv[1:]:
        path = Path(name)
        samples, rate = read_wav(path)
        heard = spoken_words(" ".join(word.word for word in transcribe(path)))
        print(
            f"{path.parent.name}/{path.name} seconds={len(samples) / rate:.2f}"
            f" peak={np.abs(samples).max():.4f} clipped={clipped_share(samples):.6f}"
            f" wer={word_error_rate(SPOKEN, heard):.4f} words={len(heard)}",
            flush=True,
        )


if __name__ == "__main__":
    main()
