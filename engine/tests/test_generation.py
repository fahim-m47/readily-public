"""An unseeded draw's seed follows every input that can change its audio."""

import numpy as np
import pytest
from conftest import entry_of, make_entry

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.generation import GeneratedAudio, controls_for

QWEN = entry_of(load_manifest(), "qwen3-tts:0.6b")


def seed_of(entry: CatalogEntry = QWEN, voice: str = "Chelsie", text="Hello."):
    return controls_for(entry, voice, text).seed


def with_reference_digest(entry: CatalogEntry, digest: str) -> CatalogEntry:
    voices = [
        voice.model_copy(
            update={"reference": voice.reference.model_copy(update={"sha256": digest})}
        )
        if voice.reference
        else voice
        for voice in entry.voices
    ]
    return entry.model_copy(update={"voices": voices})


@pytest.mark.parametrize(
    "changed",
    [
        lambda: seed_of(text="Goodbye."),
        lambda: seed_of(voice="Avery"),
        lambda: seed_of(QWEN.compose({"temperature": 0.8}).entry),
        lambda: seed_of(QWEN.model_copy(update={"version": QWEN.version + 1})),
        lambda: seed_of(QWEN.model_copy(update={"decode_mode": "streaming"})),
        lambda: seed_of(with_reference_digest(QWEN, "b" * 64)),
    ],
)
def test_every_input_of_an_unseeded_draw_changes_its_seed(changed):
    assert changed() != seed_of()


def test_a_readers_seed_is_the_seed_drawn_with():
    assert controls_for(QWEN, "Chelsie", "Hello.", seed=42).seed == 42


def test_the_controls_carry_the_entrys_knobs_and_decode_mode():
    controls = controls_for(QWEN, "Chelsie", "Hello.")
    assert controls.parameters == QWEN.generation_parameters
    assert controls.decode_mode == QWEN.decode_mode


def test_the_controls_parameters_are_their_own_not_their_entrys():
    entry = make_entry(generation_parameters={"temperature": 0.9})
    controls = controls_for(entry, entry.default_voice, "Hello.")
    controls.parameters["temperature"] = 0.1
    assert entry.generation_parameters == {"temperature": 0.9}


def test_a_voice_the_entry_does_not_offer_is_named():
    with pytest.raises(ValueError, match="af_ghost"):
        controls_for(make_entry(), "af_ghost", "Hello.")


def test_surrounding_whitespace_does_not_change_the_seed():
    assert seed_of(text="  Hello.\n") == seed_of()


def test_audio_at_an_impossible_sample_rate_is_refused():
    with pytest.raises(ValueError, match="sample rate"):
        GeneratedAudio(np.zeros(4, dtype=np.float32), 0)


def test_audio_with_no_samples_is_refused():
    with pytest.raises(ValueError, match="empty"):
        GeneratedAudio(np.zeros(0, dtype=np.float32), 24000)


def test_audio_carrying_a_non_finite_sample_is_refused():
    pcm = np.zeros(4, dtype=np.float32)
    pcm[2] = np.nan
    with pytest.raises(ValueError, match="non-finite"):
        GeneratedAudio(pcm, 24000)
