"""Only declared controls can change a Narration's frozen inputs."""

from types import SimpleNamespace

import pytest
from conftest import AUTH, TOKEN, entry_of, idle_narrations, revision
from fastapi.testclient import TestClient

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.catalog.controls import NumberControl, Overrides, Refusal
from readily_engine.generation import controls_for
from readily_engine.loading import qwen3
from readily_engine.narration.settings import SettingsChange
from readily_engine.server.app import create_app

SETTINGS = "/settings"


def saved(entry: CatalogEntry, voice: str, overrides: Overrides) -> SettingsChange:
    """The body of a `PATCH /settings` that saves `overrides` for one Voice."""
    return {"overrides": {entry.id: {voice: overrides}}}


def supertonic() -> CatalogEntry:
    return entry_of(load_manifest(), "supertonic:66m")


def test_a_steps_override_changes_the_draw_and_its_seed():
    entry = supertonic()
    original = controls_for(entry, entry.default_voice, "Hello.")
    changed = controls_for(
        entry.compose({"steps": 12}).entry, entry.default_voice, "Hello."
    )
    assert changed.parameters["steps"] == 12
    assert original.parameters["steps"] == 8
    assert changed.seed != original.seed


@pytest.mark.parametrize(
    "overrides",
    [
        {"speed": 2},
        {"steps": 0},
        {"steps": 1.5},
        {"steps": None},
        {"steps": float("nan")},
        {"steps": float("inf")},
        {"seed": -1},
        {"seed": 2**32},
        {"seed": True},
        {"prepare_first": True},
        {"pause_sentence_ms": -1},
        {"first_block_chars": 400, "chunk_budget_chars": 200},
    ],
)
def test_undeclared_or_out_of_range_overrides_are_refused(overrides):
    with pytest.raises(Refusal):
        supertonic().compose(overrides)


def test_an_entry_default_outside_its_declared_range_is_refused():
    named = supertonic().model_dump(mode="json")
    named["parameters"]["steps"]["hard_range"]["min"] = 12
    with pytest.raises(ValueError):
        CatalogEntry.model_validate(named)


def test_declaring_a_parameter_the_entry_does_not_set_is_refused():
    named = supertonic().model_dump(mode="json")
    named["parameters"]["top_p"] = {
        "label": "Top P",
        "unit": "probability",
        "description": "Nucleus sampling this entry never passes.",
        "kind": "number",
        "hard_range": {"min": 0.0, "max": 1.0, "min_exclusive": True},
    }
    with pytest.raises(ValueError):
        CatalogEntry.model_validate(named)


def test_a_decode_mode_the_engine_cannot_run_is_refused():
    named = entry_of(load_manifest(), "qwen3-tts:0.6b").model_dump(mode="json")
    named["parameters"]["decode_mode"]["choices"].append("turbo")
    with pytest.raises(ValueError, match="decode_mode"):
        CatalogEntry.model_validate(named)


def test_overrides_persist_per_entry_and_voice_and_reset_to_defaults():
    entry = supertonic()
    kokoro = entry_of(load_manifest(), "kokoro:82m")
    storage = idle_narrations().settings
    storage.update(
        {"overrides": {entry.id: {entry.default_voice: {"steps": 12}}}},
        storage.stored().revision,
    )
    composed = storage.effective_controls(entry, entry.default_voice)
    assert composed.entry.generation_parameters["steps"] == 12
    other = storage.effective_controls(entry, entry.voices[1].id)
    assert other.entry.generation_parameters["steps"] == 8
    assert storage.effective_controls(kokoro, "af_heart").values == (
        kokoro.compose({}).values
    )
    storage.update(
        {"overrides": {entry.id: {entry.default_voice: {}}}},
        storage.stored().revision,
    )
    assert (
        storage.effective_controls(
            entry, entry.default_voice
        ).entry.generation_parameters["steps"]
        == 8
    )


def test_stale_overrides_are_dropped_on_read():
    entry = supertonic()
    narrations = idle_narrations()
    storage = narrations.settings
    storage.update(saved(entry, "M1", {"steps": 12}), storage.stored().revision)
    steps = entry.parameters["steps"]
    assert isinstance(steps, NumberControl)
    narrowed = entry.model_copy(
        update={
            "parameters": {
                "steps": steps.model_copy(
                    update={
                        "hard_range": steps.hard_range.model_copy(update={"max": 8})
                    }
                )
            }
        }
    )
    composed = storage.effective_controls(narrowed, "M1")
    assert composed.entry.generation_parameters["steps"] == 8


def test_a_stored_override_projects_into_the_picker():
    narrations = idle_narrations()
    client = TestClient(create_app(narrations=narrations, token=TOKEN))
    response = client.patch(
        SETTINGS,
        headers=AUTH,
        json={
            **saved(supertonic(), "M1", {"steps": 12}),
            "revision": revision(client, headers=AUTH),
        },
    )
    assert response.status_code == 200
    assert response.json()["overrides"] == {"supertonic:66m": {"M1": {"steps": 12}}}
    models = client.get("/models", headers=AUTH).json()["models"]
    model = next(item for item in models if item["id"] == "supertonic:66m")
    assert model["parameters"]["steps"]["hardRange"] == {
        "min": 1,
        "max": None,
        "minExclusive": False,
    }
    assert model["parameters"]["steps"]["recommendedRange"] == {
        "min": 5,
        "max": 12,
        "minExclusive": False,
    }
    # The listing carries the preset; what a Voice is saved at is `/settings`.
    assert model["presets"]["steps"] == 8
    assert "prepare_first" not in model["parameters"]
    assert "backend" not in model


def test_the_seed_dial_is_offered_only_where_the_seed_reaches_the_model():
    # Kokoro makes the same audio from any seed, and Kitten different audio
    # from the same one: a Seed dial on either would promise nothing.
    client = TestClient(create_app(narrations=idle_narrations(), token=TOKEN))
    models = client.get("/models", headers=AUTH).json()["models"]
    unseeded = {"kokoro:82m", "kitten-tts:15m"}
    for model in models:
        offered = model["id"] not in unseeded
        assert ("seed" in model["parameters"]) == offered, model["id"]
        assert ("seed" in model["presets"]) == offered, model["id"]


@pytest.mark.parametrize(
    "body",
    [
        {"overrides": {"supertonic:66m": {"nobody": {}}}},
        {"overrides": {"supertonic:66m": {"M1": {"total_steps": 12}}}},
        {"overrides": {"supertonic:66m": {"M1": {"prepare_first": True}}}},
        {"overrides": {"supertonic:66m": {"M1": {"steps": 0}}}},
        {"overrides": {"supertonic:66m": {"M1": {"steps": True}}}},
        {"overrides": {"supertonic:66m": {"M1": {"steps": "12"}}}},
        {"overrides": {"supertonic:66m": {"M1": {"seed": 10**400}}}},
    ],
)
def test_a_malformed_update_is_refused_and_keeps_the_stored_value(body):
    entry = supertonic()
    narrations = idle_narrations()
    storage = narrations.settings
    client = TestClient(create_app(narrations=narrations, token=TOKEN))
    storage.update(saved(entry, "M1", {"steps": 12}), storage.stored().revision)
    body = {**body, "revision": revision(client, headers=AUTH)}
    assert client.patch(SETTINGS, headers=AUTH, json=body).status_code == 422
    assert (
        storage.effective_controls(entry, "M1").entry.generation_parameters["steps"]
        == 12
    )


def test_an_unknown_model_is_refused():
    narrations = idle_narrations()
    client = TestClient(create_app(narrations=narrations, token=TOKEN))
    response = client.patch(
        SETTINGS,
        headers=AUTH,
        json={
            "overrides": {"nothing:here": {"M1": {}}},
            "revision": revision(client, headers=AUTH),
        },
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "model_id,generate,overrides,expected",
    [
        (
            "qwen3-tts:0.6b",
            qwen3.generate,
            {"temperature": 0.6, "top_k": 20, "top_p": 0.8, "decode_mode": "streaming"},
            {"temperature": 0.6, "top_k": 20, "top_p": 0.8, "stream": True},
        ),
    ],
)
def test_declared_overrides_reach_the_model_call(
    model_id, generate, overrides, expected
):
    entry = entry_of(load_manifest(), model_id)
    calls = []

    def capture(text, **options):
        calls.append(options)
        return iter(())

    controls = controls_for(
        entry.compose(overrides).entry, entry.default_voice, "Hello."
    )
    list(
        generate(
            SimpleNamespace(generate=capture),
            "Hello.",
            entry.default_voice,
            controls,
        )
    )
    assert {name: calls[0][name] for name in expected} == expected


def test_shared_assembly_controls_do_not_change_the_draw():
    entry = entry_of(load_manifest(), "kokoro:82m")
    default = controls_for(entry, entry.default_voice, "Hello.")
    composed = entry.compose(
        {
            "pause_sentence_ms": 1000,
            "chunk_budget_chars": 200,
            "first_block_chars": 100,
        }
    )
    changed = controls_for(
        composed.entry, entry.default_voice, "Hello.", seed=composed.seed
    )
    assert changed == default


def test_reading_settings_answers_what_writing_them_answered():
    """A write and a read describe the same overrides, so a client may use
    the answer to a write as what is now saved."""
    narrations = idle_narrations()
    client = TestClient(create_app(narrations=narrations, token=TOKEN))
    overrides: Overrides = {"steps": 12, "pause_sentence_ms": 120}
    written = client.patch(
        SETTINGS,
        headers=AUTH,
        json={
            **saved(supertonic(), "M1", overrides),
            "revision": revision(client, headers=AUTH),
        },
    )
    assert written.status_code == 200
    read = client.get(SETTINGS, headers=AUTH)
    assert read.status_code == 200
    assert read.json()["overrides"] == {"supertonic:66m": {"M1": overrides}}
    assert written.json() == {**read.json(), "evictedBytes": 0}
