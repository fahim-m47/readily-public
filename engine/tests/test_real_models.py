"""Each installed model, narrating the check text for real, end to end.

Opt-in: it runs real weights and a speech recogniser, which the Engine's unit
tests never do (engine/README.md), so `pytest` deselects it and
scripts/verify.sh never runs it. Run it with

    READILY_REAL_MODELS_DIR=DATA_DIR TMPDIR=SCRATCH \\
        uv run --project engine pytest engine -m real_models

DATA_DIR is a Readily data folder whose `models/` holds the installed models;
default is the machine's own, which is only read, as the models are copied into
a scratch folder first. A model that is not installed there is skipped, naming
the folder it was looked for in.

Every check reads the Narration through `narration_wav`, one file the whole
Narration, so the rewrite that plays Block files switches that one function.

The length and transcript thresholds are per model, from
`real_model_references.toml` beside this file: each is set from that model's
reference Export and the run-to-run spread, tight enough that one lost or
repeated Block of about ten seconds fails.
"""

import os
import tomllib
from pathlib import Path

import numpy as np
import pytest
from audio_checks import clipped_share, spoken_words, word_error_rate
from reference_exports import export_check_text
from transcribe import read_wav, transcribe

from readily_engine.catalog import load_manifest
from readily_engine.download.environment import default_data_dir

pytestmark = pytest.mark.real_models

FIXTURES = Path(__file__).parent / "fixtures" / "narration"
MODELS_FROM = Path(
    os.environ.get("READILY_REAL_MODELS_DIR") or default_data_dir()
).expanduser()
SPOKEN = spoken_words((FIXTURES / "check-text-spoken.txt").read_text(encoding="utf-8"))
THRESHOLDS = tomllib.loads(
    (Path(__file__).parent / "real_model_references.toml").read_text(encoding="utf-8")
)
# Above this share of samples at full scale, speech is audibly clipped.
MAX_CLIPPED_SHARE = 0.0001


@pytest.fixture(scope="module")
def narration_wav(tmp_path_factory: pytest.TempPathFactory):
    """The seam: `narration_wav(model_id)` is the whole check-text Narration of
    one model as a single WAV file, or skips the test if it is not installed.
    Cached, so a model narrates once for all the checks."""
    made: dict[str, Path] = {}

    def get(model_id: str) -> Path:
        if model_id not in made:
            target = tmp_path_factory.mktemp("narration") / "narration.wav"
            if not export_check_text(MODELS_FROM, model_id, target):
                pytest.skip(f"{model_id} is not installed in {MODELS_FROM}")
            made[model_id] = target
        return made[model_id]

    return get


MODEL_IDS = [entry.id for entry in load_manifest().models]


def limits_for(model_id: str) -> dict[str, float]:
    if model_id not in THRESHOLDS:
        pytest.fail(f"{model_id} has no entry in real_model_references.toml")
    return THRESHOLDS[model_id]


@pytest.mark.parametrize("model_id", MODEL_IDS)
def test_the_narration_is_as_long_as_it_was_when_the_references_were_made(
    model_id: str, narration_wav
) -> None:
    samples, rate = read_wav(narration_wav(model_id))
    seconds = len(samples) / rate
    limits = limits_for(model_id)
    expected, tolerance = limits["seconds"], limits["seconds_tolerance"]
    assert abs(seconds - expected) <= tolerance * expected, (
        f"{seconds:.1f} s, reference {expected} s"
    )


@pytest.mark.parametrize("model_id", MODEL_IDS)
def test_the_narration_is_audible_unclipped_and_has_no_silent_stretch(
    model_id: str, narration_wav
) -> None:
    samples, rate = read_wav(narration_wav(model_id))
    assert np.abs(samples).max() > 0.05
    assert clipped_share(samples) <= MAX_CLIPPED_SHARE
    window = 3 * rate
    for start in range(0, len(samples) - window, window):
        rms = float(np.sqrt(np.mean(samples[start : start + window] ** 2)))
        assert rms > 0.003, f"silence for 3 s from {start / rate:.0f} s"


@pytest.mark.parametrize("model_id", MODEL_IDS)
def test_a_listener_hears_the_text_that_was_given(model_id: str, narration_wav) -> None:
    heard = spoken_words(" ".join(w.word for w in transcribe(narration_wav(model_id))))
    limits = limits_for(model_id)
    error_rate = word_error_rate(SPOKEN, heard)
    assert error_rate <= limits["wer"] + limits["wer_margin"], (
        f"word error rate {error_rate:.3f}, reference {limits['wer']}"
    )
