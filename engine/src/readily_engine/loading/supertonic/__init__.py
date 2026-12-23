"""The fixed Supertonic 2 and 3 ONNX loader (threat model B2).

Production hands this loader only a store-promoted directory. It has no
download path and loads the four graphs and their JSON sidecars from there.

The inference and normalization flow is derived from ``py/helper.py`` in
Supertone Inc.'s https://github.com/supertone-inc/supertonic repository at
commit 7e2804f96016a7028cb1ed627353c61c1e9dd281, unchanged through the v3
release at 1e9799e964ea (now archived under supertone-oss-archive).

MIT License

Copyright (c) 2025 Supertone Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

# ruff: noqa: RUF001 -- the normalization table's Unicode punctuation mirrors the pinned export's tokenizer

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict, Field

from readily_engine.audio.artifacts import scrub_noise_bursts
from readily_engine.catalog import CatalogEntry
from readily_engine.generation import (
    Controls,
    GeneratedAudio,
    Synthesizer,
)
from readily_engine.loading.architecture import Backend, Conditioning
from readily_engine.loading.onnx import Session, onnx_session
from readily_engine.loading.references import VoiceReferences

SUPERTONIC_SAMPLE_RATE = 44_100

_GRAPH_NAMES = (
    "duration_predictor",
    "text_encoder",
    "vector_estimator",
    "vocoder",
)
_EMOJI = re.compile(
    "[\U0001f600-\U0001f64f"
    "\U0001f300-\U0001f5ff"
    "\U0001f680-\U0001f6ff"
    "\U0001f700-\U0001f77f"
    "\U0001f780-\U0001f7ff"
    "\U0001f800-\U0001f8ff"
    "\U0001f900-\U0001f9ff"
    "\U0001fa00-\U0001fa6f"
    "\U0001fa70-\U0001faff"
    "\u2600-\u26ff"
    "\u2700-\u27bf"
    "\U0001f1e6-\U0001f1ff]+"
)
_ENDING_PUNCTUATION = re.compile(r"[.!?;:,'\"')\]}…。」』】〉》›»]$")
_REPLACEMENTS = {
    "–": "-",
    "‑": "-",
    "—": "-",
    "_": " ",
    "“": '"',
    "”": '"',
    "„": '"',
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "‹": "'",
    "›": "'",
    "′": "'",
    "´": "'",
    "`": "'",
    "[": " ",
    "]": " ",
    "|": " ",
    "/": " ",
    "#": " ",
    "→": " ",
    "←": " ",
    "@": " at ",
    "e.g.,": "for example, ",
    "i.e.,": "that is, ",
}


@dataclass(frozen=True, slots=True)
class _Style:
    ttl: npt.NDArray[np.float32]
    dp: npt.NDArray[np.float32]


type _Numbers = list[_Numbers] | float


class _Ae(BaseModel):
    """The slice of `tts.json`'s `ae` section this lane reads."""

    sample_rate: int
    base_chunk_size: int


class _Ttl(BaseModel):
    """The slice of `tts.json`'s `ttl` section this lane reads."""

    chunk_compress_factor: int
    latent_dim: int


class _Config(BaseModel):
    """The slice of the pinned export's `tts.json` this lane reads."""

    ae: _Ae
    ttl: _Ttl


class _StyleTensor(BaseModel):
    data: _Numbers
    dims: list[int]


class _StyleFile(BaseModel):
    style_ttl: _StyleTensor
    style_dp: _StyleTensor


def _normalize_english(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    normalized = _EMOJI.sub("", normalized)
    for old, new in _REPLACEMENTS.items():
        normalized = normalized.replace(old, new)
    normalized = re.sub(r"[♥☆♡©\\]", "", normalized)
    normalized = re.sub(r" ([,.!?;:])", r"\1", normalized)
    normalized = re.sub(r" '\b", "'", normalized)
    for duplicate in ('""', "''", "``"):
        while duplicate in normalized:
            normalized = normalized.replace(duplicate, duplicate[0])
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not _ENDING_PUNCTUATION.search(normalized):
        normalized += "."
    return f"<en>{normalized}</en>"


def _length_mask(lengths: npt.NDArray[np.int64]) -> npt.NDArray[np.float32]:
    positions = np.arange(int(lengths.max()))
    mask = positions < np.expand_dims(lengths, axis=1)
    return mask.astype(np.float32).reshape(-1, 1, positions.size)


def _load_style(path: Path) -> _Style:
    raw = _StyleFile.model_validate_json(path.read_text(encoding="utf-8"))

    def tensor(value: _StyleTensor) -> npt.NDArray[np.float32]:
        return np.asarray(value.data, dtype=np.float32).reshape(value.dims)

    return _Style(ttl=tensor(raw.style_ttl), dp=tensor(raw.style_dp))


class SupertonicSynthesizer:
    """Load a pinned Supertonic four-graph export and narrate English."""

    def __init__(
        self,
        model_dir: Path,
        *,
        session_factory: Callable[[Path], Session] = onnx_session,
    ) -> None:
        onnx_dir = model_dir / "onnx"
        config_path = onnx_dir / "tts.json"
        indexer_path = onnx_dir / "unicode_indexer.json"
        graph_paths = [onnx_dir / f"{name}.onnx" for name in _GRAPH_NAMES]
        style_paths = sorted((model_dir / "voice_styles").glob("*.json"))
        required = [config_path, indexer_path, *graph_paths]
        if not all(path.is_file() for path in required) or not style_paths:
            raise FileNotFoundError(f"no promoted Supertonic model at {model_dir}")

        config = _Config.model_validate_json(config_path.read_text(encoding="utf-8"))
        self._sample_rate = config.ae.sample_rate
        if self._sample_rate != SUPERTONIC_SAMPLE_RATE:
            raise ValueError(f"unsupported Supertonic sample rate: {self._sample_rate}")
        self._base_chunk_size = config.ae.base_chunk_size
        self._compress = config.ttl.chunk_compress_factor
        self._latent_dim = config.ttl.latent_dim
        self._unicode_indexer = np.asarray(
            json.loads(indexer_path.read_text(encoding="utf-8")), dtype=np.int64
        )
        self._styles = {path.stem: _load_style(path) for path in style_paths}
        (
            self._duration_predictor,
            self._text_encoder,
            self._vector_estimator,
            self._vocoder,
        ) = (session_factory(path) for path in graph_paths)

    def _text_inputs(
        self, text: str
    ) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.float32]]:
        # The graphs have no unknown token: the indexer marks a character the
        # model never saw with -1, so it is dropped rather than fed.
        normalized = _normalize_english(text)
        unicode_values = np.fromiter(map(ord, normalized), dtype=np.uint32)
        in_range = unicode_values < len(self._unicode_indexer)
        text_ids = self._unicode_indexer[unicode_values[in_range]]
        text_ids = text_ids[text_ids >= 0].reshape(1, -1)
        lengths = np.asarray([text_ids.shape[1]], dtype=np.int64)
        return text_ids, _length_mask(lengths)

    def _noisy_latent(
        self, duration: npt.NDArray[np.float32], rng: np.random.Generator
    ) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.float32]]:
        wav_lengths = (duration * self._sample_rate).astype(np.int64)
        chunk_size = self._base_chunk_size * self._compress
        latent_lengths = (wav_lengths + chunk_size - 1) // chunk_size
        latent_frames = int(latent_lengths.max())
        noise = rng.standard_normal(
            (len(duration), self._latent_dim * self._compress, latent_frames)
        ).astype(np.float32)
        mask = _length_mask(latent_lengths)
        return noise * mask, mask

    def synthesize(self, text: str, voice: str, controls: Controls) -> GeneratedAudio:
        style = self._styles.get(voice)
        if style is None:
            raise ValueError(f"unknown Supertonic voice: {voice}")
        text_ids, text_mask = self._text_inputs(text)
        duration = np.asarray(
            self._duration_predictor.run(
                None,
                {
                    "text_ids": text_ids,
                    "style_dp": style.dp,
                    "text_mask": text_mask,
                },
            )[0],
            dtype=np.float32,
        )
        text_embedding = self._text_encoder.run(
            None,
            {
                "text_ids": text_ids,
                "style_ttl": style.ttl,
                "text_mask": text_mask,
            },
        )[0]
        latent, latent_mask = self._noisy_latent(
            duration, np.random.default_rng(controls.seed)
        )
        steps = Parameters.model_validate(controls.parameters).steps
        total_step = np.asarray([steps], dtype=np.float32)
        for step in range(steps):
            latent = self._vector_estimator.run(
                None,
                {
                    "noisy_latent": latent,
                    "text_emb": text_embedding,
                    "style_ttl": style.ttl,
                    "text_mask": text_mask,
                    "latent_mask": latent_mask,
                    "current_step": np.asarray([step], dtype=np.float32),
                    "total_step": total_step,
                },
            )[0]
        # The vocoder speaks whole latent chunks; upstream keeps only the
        # predicted duration, so the padded tail past it is dropped.
        pcm = np.asarray(
            self._vocoder.run(None, {"latent": latent})[0], dtype=np.float32
        ).ravel()[: int(self._sample_rate * duration[0])]
        cleaned, _bursts = scrub_noise_bursts(pcm, self._sample_rate)
        return GeneratedAudio(cleaned, self._sample_rate)


# The graphs and sidecars common to every Supertonic entry;
# `expected_files` adds each Voice's style file.
EXPECTED_FILES = frozenset(
    {"onnx/tts.json", "onnx/unicode_indexer.json"}
    | {f"onnx/{name}.onnx" for name in _GRAPH_NAMES}
)


# The denoiser has no step count of its own to fall back on, so every
# entry must say how many steps it takes.
class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    steps: int = Field(gt=0, strict=True)


class SupertonicArchitecture:
    """Supertonic's Architecture as the registry names it (ADR 0014)."""

    backend: Backend = "onnxruntime"
    conditioning: Conditioning = "preset"
    warmup_text = "Ready, Zyntrix."
    sample_rate: int = SUPERTONIC_SAMPLE_RATE
    parameters = Parameters

    def expected_files(self, entry: CatalogEntry) -> frozenset[str]:
        # `load` globs `voice_styles/`, so only the entry knows which it reads.
        return EXPECTED_FILES | {
            f"voice_styles/{voice.id}.json" for voice in entry.voices
        }

    def load(
        self, model_dir: Path, entry: CatalogEntry, *, references: VoiceReferences
    ) -> Synthesizer:
        return SupertonicSynthesizer(model_dir)


ARCHITECTURE = SupertonicArchitecture()
