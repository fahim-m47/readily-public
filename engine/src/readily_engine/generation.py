"""What one synthesis draw is made from and what it gives back."""

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple, Protocol

import numpy as np
from pydantic import AllowInfNan, Strict, StrictInt

from readily_engine.audio import FloatPcm
from readily_engine.timings import Timing

if TYPE_CHECKING:
    from readily_engine.catalog import CatalogEntry


# The knobs an Architecture reads, by name. Which names and values are valid
# is the Architecture's schema to say (ADR 0014): Engine boot checks an entry
# against it, and `synthesize` parses it again. Only the
# knobs an entry pins are present, so an entry pinning none has `{}`.
type Parameters = dict[str, StrictInt | Annotated[float, Strict(), AllowInfNan(False)]]


@dataclass(frozen=True)
class Controls:
    """The settings of one draw, apart from its text and Voice: the
    Architecture's own knobs, the decode mode, and the seed every random draw
    starts from. Built by `controls_for`."""

    parameters: Parameters
    decode_mode: Literal["streaming", "non-streaming"]
    seed: int


class Draw(NamedTuple):
    """One `synthesize` call's three arguments, kept to be made later, as the
    warm-up draw is."""

    text: str
    voice: str
    controls: Controls


def controls_for(
    entry: "CatalogEntry", voice_id: str, text: str, *, seed: int | None = None
) -> Controls:
    """The Controls `entry` draws `text` in `voice_id` with, for a Block or a
    warm-up. `seed` is the reader's own seed, if they set one; otherwise the
    seed is derived from the draw's inputs, so the same Block makes the same
    audio again."""
    return Controls(
        # A copy, so no change to the Controls can reach the Catalog entry.
        dict(entry.generation_parameters),
        entry.decode_mode,
        _derived_seed(entry, voice_id, text) if seed is None else seed,
    )


def _derived_seed(entry: "CatalogEntry", voice_id: str, text: str) -> int:
    # Every input that can change the audio, hashed in the shape earlier
    # releases stored them in. Its names, `format` and the null `seed` stay so
    # that every unseeded draw keeps the seed, and so the audio, it had.
    voice = entry.voice(voice_id)
    inputs = {
        "catalog_version": entry.version,
        "decode_mode": entry.decode_mode,
        "format": 2,
        "model_id": entry.id,
        "parameters": entry.generation_parameters,
        "reference_digest": voice.reference.sha256 if voice.reference else None,
        "seed": None,
        "text": text.strip(),
        "voice_id": voice_id,
    }
    canonical = json.dumps(
        inputs,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    )
    return int(hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8], 16)


@dataclass(frozen=True)
class GeneratedAudio:
    """One Block's finished audio, refused at construction if it cannot be
    played, so no consumer has to check again."""

    pcm: FloatPcm
    sample_rate: int
    timings: tuple[Timing, ...] = ()
    cutoffs: int = 0

    def __post_init__(self) -> None:
        if self.sample_rate <= 0:
            raise ValueError("audio with a non-positive sample rate")
        if not len(self.pcm):
            raise ValueError("empty audio")
        if not np.isfinite(self.pcm).all():
            raise ValueError("audio with non-finite samples")


class DegenerateDraw(RuntimeError):
    """Every draw for one Block was rejected by the Synthesizer's own gate."""


class Synthesizer(Protocol):
    """Synthesize a complete Block: audio, and the word times when the model
    reports them. Every Architecture implements this one call."""

    def synthesize(
        self, text: str, voice: str, controls: Controls
    ) -> GeneratedAudio: ...
