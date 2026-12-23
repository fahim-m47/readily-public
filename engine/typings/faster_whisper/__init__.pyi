# The part of faster-whisper the speech-recognition tools call.
from collections.abc import Iterable

import numpy as np
import numpy.typing as npt

class Word:
    word: str
    start: float
    end: float

class Segment:
    words: list[Word] | None

class TranscriptionInfo: ...

class WhisperModel:
    def __init__(
        self,
        model_size_or_path: str,
        device: str = ...,
        compute_type: str = ...,
        download_root: str | None = ...,
    ) -> None: ...
    def transcribe(
        self,
        audio: npt.NDArray[np.float32],
        language: str | None = ...,
        word_timestamps: bool = ...,
    ) -> tuple[Iterable[Segment], TranscriptionInfo]: ...
