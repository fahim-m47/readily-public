"""The measures the real-model test applies to a Narration's audio, and
`reference_stats.py` prints for the same files so the thresholds come from data.
"""

import re

import numpy as np

from num2words import num2words

# A 24-bit WAV holds at most 1 - 2**-23, so a clipped sample sits there, not
# at 1.0. A peak below 1.0 therefore says nothing; the share of samples this
# close to full scale does.
FULL_SCALE = 0.9999

# Whisper writes American spelling; the check text is British.
SPELLING = {"colour": "color", "metres": "meters"}


def clipped_share(samples: np.ndarray) -> float:
    """The share of samples at full scale: 0 for unclipped speech, large for
    audio that was driven past the limit and cut off."""
    return float(np.mean(np.abs(samples) >= FULL_SCALE))


def spoken_words(text: str) -> list[str]:
    """Lower-case words with numbers spelled out, so the check text's spoken
    form and a recogniser's "14" or "1.5" normalise the same way."""
    spelled = re.sub(
        r"\d+", lambda number: f" {num2words(int(number.group()))} ", text.lower()
    )
    words = re.sub(r"[^a-z ]", " ", spelled.replace("-", " ")).split()
    return [SPELLING.get(word, word) for word in words]


def word_error_rate(reference: list[str], heard: list[str]) -> float:
    """Word-level edit distance over the reference length."""
    previous = list(range(len(heard) + 1))
    for i, expected in enumerate(reference, start=1):
        current = [i]
        for j, got in enumerate(heard, start=1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (expected != got),
                )
            )
        previous = current
    return previous[-1] / len(reference)
