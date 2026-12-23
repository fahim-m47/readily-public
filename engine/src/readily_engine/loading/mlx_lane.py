"""The expressive Tier's MLX lane: load once, generate gated audio (threat model B2).

Loads only from the path it is handed — production wiring takes it from the
store's promoted directory (ADR 0003 §3). The MLX import stays lazy inside
this module so every other test runs on ubuntu; real MLX code paths belong
to the macOS smoke lane.

One lane serves every mlx-audio model. What differs per model is only how
its `generate` consumes the text, Voice and Controls — a Voice name, a
reference clip, or the Voice baked into the promoted directory — so the call is
a small function each Architecture owns and hands to `MlxSynthesizer` with its
runaway budget. Everything downstream of the call is shared.

A Voice the Catalog gives a reference clip is conditioned on that clip at
every Block instead of on a speaker name: the Base checkpoint's
speaker table is empty, so a name draws a new speaker per generation and
pitch, register and pace reset at every paragraph. The clip is decoded by
`loading.references` with the standard library and handed to the model as an
in-memory array.
Never a path: `ref_audio` as a path takes mlx-audio's own decoder, which is
the SciPy import ADR 0006 keeps out of the shipped Engine.

The lane returns a whole Block before the producer writes its Block file. Decoder
streaming therefore buys no earlier playback. The Manifest selects the
mode; Qwen uses non-streaming while its streaming decoder starts each Block
without the reference's codec context.

The Architecture's runaway budget bounds every Block, including warm-up and
retries; the audio cutoff stops streamed runaways and removes long trailing
near-silence. The accept gate scores the first two
seconds of the finished PCM and rejects hf-heavy, voiceless draws. The
producer does not redraw a rejected Block; it fails.
The in-pause crackle scrubber sees the whole Block, including chunk seams.
No fixed onset trim is applied.
"""

import logging
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import numpy as np

from readily_engine.audio import FloatPcm
from readily_engine.audio.artifacts import (
    HF8K_THRESHOLD,
    SILENCE_RMS,
    frame_rms,
    hf8k_ratio,
    scrub_noise_bursts,
    voiced_fraction,
)
from readily_engine.download.environment import hugging_face_offline
from readily_engine.generation import Controls, DegenerateDraw, GeneratedAudio
from readily_engine.loading.references import (
    NO_REFERENCES,
    VoiceReferenceAudio,
    VoiceReferences,
)

if TYPE_CHECKING:
    from mlx_audio.utils import ModelModule

logger = logging.getLogger(__name__)

# Seconds of audio per streamed chunk (mlx-audio's streaming_interval): the
# ~2s cadence keeps chunks big enough to score and small enough that
# the first one lands at load + ~1s.
STREAMING_INTERVAL_SECONDS = 2.0

# HF8K_THRESHOLD is calibrated on whole generations; a 2s first chunk of
# clean speech tops it on sibilance alone (measured: up to 0.41 hf8k on an
# s-heavy opening, with a voiced fraction never under 0.30 across 36 clean
# draws). Broadband static carries no voiced body at all, so a draw is
# degenerate only when it is hf-heavy AND voiceless.
VOICED_SPEECH_FLOOR = 0.2

# The runaway cutoff's two triggers. Legit in-speech pauses top out at the
# entry's 400ms paragraph break, so seconds of unbroken near-silence can only
# be a missed end of speech; and 4 chars/s is ~3x slower than slow English
# reading, so a real generation never reaches the text-length budget.
RUNAWAY_SILENCE_SECONDS = 3.0
RUNAWAY_FLOOR_SECONDS = 5.0
RUNAWAY_MIN_CHARS_PER_SECOND = 4.0


def _trailing_silence(pcm: FloatPcm, sample_rate: int, carried: float) -> float:
    """Seconds of unbroken near-silence ending at this chunk's last sample,
    where `carried` is the run already trailing the previous chunk."""
    frame_width = sample_rate // 100
    _frames, rms = frame_rms(pcm, frame_width)
    if not len(rms):
        return carried + len(pcm) / sample_rate
    quiet = rms <= SILENCE_RMS
    if quiet.all():
        return carried + len(pcm) / sample_rate
    last_active = int(np.flatnonzero(~quiet)[-1])
    return (len(pcm) - (last_active + 1) * frame_width) / sample_rate


class GenerationResult(Protocol):
    audio: object
    sample_rate: int


type Generate[Model] = Callable[
    [Model, str, str, Controls, VoiceReferenceAudio | None],
    Iterator[GenerationResult],
]


def runaway_budget_seconds(text: str) -> float:
    """How long a Block for `text` may run before it is a runaway: the point
    at which the lane cuts any PCM, and the ceiling an Architecture that decodes in
    tokens may derive its token budget from."""
    return RUNAWAY_FLOOR_SECONDS + len(text) / RUNAWAY_MIN_CHARS_PER_SECOND


def release_mlx_cache() -> None:
    """Return the buffers MLX keeps cached for reuse to the system, once a
    model has been dropped and collected: MLX holds freed memory otherwise."""
    import mlx.core as mx  # noqa: PLC0415 -- Apple silicon only

    mx.clear_cache()


def _seed_rng(seed: int) -> None:
    import mlx.core as mx  # noqa: PLC0415 -- Apple silicon only

    mx.random.seed(seed)


# Which model a checkpoint loads is set by its config.json, so only the
# Architecture that picked the checkpoint can name `Model`: a TypeVar that
# appears only in the return is the honest signature.
def _load[Model](model_dir: Path) -> Model:  # pyright: ignore[reportInvalidTypeVarUse] -- see above
    from mlx_audio.tts.utils import load  # noqa: PLC0415 -- Apple silicon only

    # lazy=True defers weight materialization to first use: eager loading
    # peaks near 2.7GB RSS before settling, and the load peak is what
    # squeezes an 8GB machine.
    return load(model_dir, lazy=True)


class LoadableModel(Protocol):
    """What `load_without_hook` asks of the model it builds."""

    def sanitize(self, weights: Mapping[str, object]) -> dict[str, object]: ...

    def load_weights(
        self, weights: list[tuple[str, object]], *, strict: bool
    ) -> object: ...

    def eval(self) -> object: ...


def load_without_hook[Model: LoadableModel](model_dir: Path) -> Model:  # pyright: ignore[reportInvalidTypeVarUse] -- named by the Architecture, as for `_load`
    """`_load` for a model whose mlx-audio `post_load_hook` fetches a sidecar
    from the Hub (a tokenizer, a speaker's conditionals): every step of
    mlx-audio's `load` but the hook, so the Architecture attaches the copy it
    bundles to the model this returns."""
    from mlx_audio.tts.utils import (  # noqa: PLC0415 -- Apple silicon only
        MODEL_REMAPPING,
    )
    from mlx_audio.utils import (  # noqa: PLC0415 -- Apple silicon only
        apply_quantization,
        get_model_class,
        load_config,
        load_weights,
    )

    config = load_config(model_dir) | {"model_path": str(model_dir)}
    model_type = config["model_type"]
    if not isinstance(model_type, str):
        raise TypeError(f"config.json model_type is not a string: {model_type!r}")
    found: tuple[ModelModule[Model], str] = get_model_class(
        model_type, None, "tts", MODEL_REMAPPING
    )
    module = found[0]
    model = module.Model(module.ModelConfig.from_dict(config))
    weights = model.sanitize(load_weights(model_dir))
    apply_quantization(
        model, config, weights, getattr(model, "model_quant_predicate", None)
    )
    model.load_weights(list(weights.items()), strict=True)
    model.eval()
    return model


class MlxSynthesizer[Model]:
    """Load a promoted mlx-audio model once and emit gated, scrubbed Blocks."""

    def __init__(  # noqa: PLR0913 -- each argument is a distinct input, named at every call site
        self,
        model_dir: Path,
        *,
        generate: Generate[Model],
        runaway_seconds: Callable[[str], float],
        references: VoiceReferences = NO_REFERENCES,
        seed_rng: Callable[[int], None] = _seed_rng,
        model_factory: Callable[[Path], Model] | None = None,
        sample_rate: int | None = None,
    ) -> None:
        if not (model_dir / "config.json").is_file():
            raise FileNotFoundError(f"no promoted MLX model at {model_dir}")
        # Loading must never be egress (threat model B2). mlx-audio 0.5.0's
        # Chatterbox Turbo `post_load_hook` tries `hf_hub_download` of an
        # unpinned `mlx-community/S3TokenizerV2`; offline, that fails locally,
        # is logged as a warning by mlx-audio, and leaves the speech tokenizer
        # randomly initialised. Narration never runs it: it conditions on
        # `ref_audio`, which the lane never passes to Chatterbox Turbo (ADR
        # 0009 amendment) — Qwen3-TTS gets one only as an in-memory array.
        with hugging_face_offline():
            self._model: Model = (
                _load(model_dir) if model_factory is None else model_factory(model_dir)
            )
        self._references = references
        self._seed_rng = seed_rng
        self._generate_from = generate
        self._runaway_seconds = runaway_seconds
        self._declared_rate = sample_rate

    def synthesize(self, text: str, voice: str, controls: Controls) -> GeneratedAudio:
        """Gate the finished Block's head before releasing any audio.

        Each call draws from the saved seed.
        """
        with closing(self._generate(text, voice, controls)) as chunks:
            cutoffs: list[str] = []
            pieces = list(self._bounded(chunks, text, cutoffs))
        if not pieces:
            # A draw trimmed away as all silence is silent, not broken, so it
            # is the same refusal as any other silent draw.
            raise DegenerateDraw("the model produced no audio")
        sample_rate = pieces[0][1]
        pcm = np.concatenate([piece for piece, _rate in pieces])
        head = pcm[: int(STREAMING_INTERVAL_SECONDS * sample_rate)]
        score = hf8k_ratio(head, sample_rate)
        if (
            score > HF8K_THRESHOLD
            and voiced_fraction(head, sample_rate) < VOICED_SPEECH_FLOOR
        ):
            raise DegenerateDraw(f"synthesis draw was degenerate (hf8k {score:.3f})")
        cleaned, _bursts = scrub_noise_bursts(pcm, sample_rate)
        return GeneratedAudio(cleaned, sample_rate, cutoffs=len(cutoffs))

    def _generate(
        self, text: str, voice: str, controls: Controls
    ) -> Generator[tuple[FloatPcm, int]]:
        self._seed_rng(controls.seed)
        results = self._generate_from(
            self._model, text, voice, controls, self._references.get(voice)
        )
        try:
            sample_rate = None
            for result in results:
                if result.sample_rate <= 0 or (
                    sample_rate is not None and sample_rate != result.sample_rate
                ):
                    raise ValueError("The synthesizer changed sample rate")
                if self._declared_rate not in (None, result.sample_rate):
                    raise ValueError(
                        f"the model made audio at {result.sample_rate} Hz, "
                        f"not the {self._declared_rate} Hz its Architecture declares"
                    )
                sample_rate = result.sample_rate
                pcm = np.asarray(result.audio, dtype=np.float32).ravel()
                yield pcm, int(result.sample_rate)
        finally:
            close = getattr(results, "close", None)
            if close is not None:
                close()

    def _bounded(
        self, chunks: Iterator[tuple[FloatPcm, int]], text: str, cutoffs: list[str]
    ) -> Iterator[tuple[FloatPcm, int]]:
        """End a runaway generation instead of streaming it out: a missed
        end of speech pads toward the model's maximum length with
        near-silence and stray quiet junk that the hf8k gate cannot see."""
        budget = self._runaway_seconds(text)
        total = 0.0
        silence = 0.0
        for pcm, sample_rate in chunks:
            silence = _trailing_silence(pcm, sample_rate, silence)
            if silence >= RUNAWAY_SILENCE_SECONDS:
                cutoffs.append("silence")
                keep = len(pcm) - int(
                    min(silence, len(pcm) / sample_rate) * sample_rate
                )
                if keep > 0:
                    yield pcm[:keep], sample_rate
                logger.warning(
                    "runaway generation: %.1fs of unbroken near-silence — "
                    "ending the utterance",
                    silence,
                )
                return
            total += len(pcm) / sample_rate
            yield pcm, sample_rate
            if total >= budget:
                cutoffs.append("duration")
                logger.warning(
                    "runaway generation: %.1fs of audio from %d characters — "
                    "ending the utterance",
                    total,
                    len(text),
                )
                return
