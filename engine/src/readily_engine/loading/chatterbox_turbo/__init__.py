"""Chatterbox Turbo on the MLX lane (threat model B2).

The Architecture owns how the call reaches mlx-audio's Chatterbox Turbo class:
its `generate` takes text and the decoder options only — the Voice is the
one baked into the promoted directory, never a name or a reference clip (ADR
0009 amendment). `MlxSynthesizer` owns everything downstream of the call.
Upstream ships Chatterbox and Chatterbox Turbo as different classes under
one family name, so this Architecture answers only to the `chatterbox_turbo` id.

ADR 0009's holder-line amendment says why the Catalog entry's licence is MIT.
The 8-bit conversion was chosen over 4-bit because a 350M model loses more to
4-bit than the 0.6B Qwen3 does.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from readily_engine.catalog import CatalogEntry
from readily_engine.generation import (
    Controls,
    Synthesizer,
)
from readily_engine.loading.architecture import Backend, Conditioning
from readily_engine.loading.mlx_lane import (
    STREAMING_INTERVAL_SECONDS,
    GenerationResult,
    MlxSynthesizer,
    runaway_budget_seconds,
)
from readily_engine.loading.references import VoiceReferenceAudio, VoiceReferences

# What mlx-audio's loader reads, the text tokenizer and the baked-in Voice's
# conditionals included: it warns and carries on without the tokenizer.
EXPECTED_FILES = frozenset(
    {
        "conds.safetensors",
        "config.json",
        "merges.txt",
        "model.safetensors",
        "tokenizer_config.json",
        "vocab.json",
    }
)


# The sampling knobs mlx-audio's Chatterbox Turbo `generate` takes; one
# left unset keeps upstream's default.
class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    repetition_penalty: float | None = Field(default=None, ge=1)
    temperature: float | None = Field(default=None, ge=0)
    top_k: int | None = Field(default=None, ge=0, strict=True)
    top_p: float | None = Field(default=None, gt=0, le=1)


class ChatterboxTurboModel(Protocol):
    def generate(
        self,
        text: str,
        *,
        stream: bool,
        streaming_interval: float,
        **parameters: float | int,
    ) -> Iterator[GenerationResult]: ...


def generate(
    model: ChatterboxTurboModel,
    text: str,
    voice: str,
    controls: Controls,
    reference: VoiceReferenceAudio | None = None,
) -> Iterator[GenerationResult]:
    return model.generate(
        text,
        **Parameters.model_validate(controls.parameters).model_dump(exclude_none=True),
        stream=controls.decode_mode == "streaming",
        streaming_interval=STREAMING_INTERVAL_SECONDS,
    )


class ChatterboxTurboArchitecture:
    """Chatterbox Turbo's Architecture as the registry names it (ADR 0014)."""

    backend: Backend = "mlx-audio"
    conditioning: Conditioning = "preset"
    warmup_text = "Ready, Zyntrix."
    sample_rate: int = 24_000
    parameters = Parameters

    def expected_files(self, entry: CatalogEntry) -> frozenset[str]:
        return EXPECTED_FILES

    def load(
        self, model_dir: Path, entry: CatalogEntry, *, references: VoiceReferences
    ) -> Synthesizer:
        return MlxSynthesizer(
            model_dir,
            generate=generate,
            runaway_seconds=runaway_budget_seconds,
            sample_rate=self.sample_rate,
        )


ARCHITECTURE = ChatterboxTurboArchitecture()
