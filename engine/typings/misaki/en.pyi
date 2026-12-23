# The part of Misaki's English front end the Engine calls.
from collections.abc import Callable, Sequence

STRESSES: str
US_VOCAB: frozenset[str]

class MToken:
    text: str
    whitespace: str
    phonemes: str | None

def apply_stress(ps: str, stress: float | None) -> str: ...

class G2P:
    def __init__(
        self,
        version: str | None = ...,
        trf: bool = ...,
        british: bool = ...,
        fallback: Callable[[MToken], tuple[str, int]] | None = ...,
        unk: str = ...,
    ) -> None: ...
    def __call__(
        self, text: str, preprocess: bool = ...
    ) -> tuple[str, Sequence[MToken]]: ...
