"""The /settings pair: what a reader's saved dials do to the next Narration and
never to a stored one, read through the routes and the narrate request alone."""

import logging
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from asgi_client import AsgiClient
from conftest import entry_of
from narration_harness import (
    KOKORO,
    MANIFEST,
    SOURCE,
    VOICE,
    Engine,
    block_bytes,
    change_settings,
    engine,
    run_to_done,
    snapshot,
)

from readily_engine.server.narration_wire import NarrationCreated

DB = "narrations.db"


def narrate_with_saved_dials(eng: Engine) -> str:
    """A narrate request as the shell now sends it: no mode, no dials."""
    response = eng.http.post(
        "/narrations", json={"source": SOURCE, "model": KOKORO.id, "voice": VOICE}
    )
    assert response.status_code == 201
    return NarrationCreated.model_validate(response.json()).id


def settings_of(eng: Engine) -> Any:
    response = eng.http.get("/settings")
    assert response.status_code == 200
    return response.json()


def saved_dials(settings: Any) -> dict[str, object]:
    return settings["overrides"].get(KOKORO.id, {}).get(VOICE, {})


def write_settings_row(tmp_path: Path, overrides: str, **columns: object) -> None:
    """Edit the one settings row the way the last Engine left it."""
    with closing(sqlite3.connect(tmp_path / "home" / DB)) as db:
        db.execute("UPDATE settings SET overrides = ?", (overrides,))
        for name, value in columns.items():
            db.execute(f"UPDATE settings SET {name} = ?", (value,))
        db.commit()


def test_overrides_saved_by_the_last_release_still_apply_but_prepare_first_is_gone(
    tmp_path: Path,
) -> None:
    with engine(tmp_path):
        pass
    write_settings_row(
        tmp_path,
        '{"kokoro:82m": {"af_heart": {"pause_sentence_ms": 900,'
        ' "pause_paragraph_break_ms": 700, "prepare_first": true}}}',
        speed=1.5,
        audio_budget_bytes=1234,
        keep_audio_days=9,
    )

    with engine(tmp_path) as eng:
        settings = settings_of(eng)
        narration_id = narrate_with_saved_dials(eng)
        run_to_done(eng, narration_id)
        info = snapshot(eng, narration_id)

    assert settings["speed"] == 1.5
    assert settings["audioBudgetBytes"] == 1234
    assert settings["keepAudioDays"] == 9
    assert settings["overrides"] == {
        KOKORO.id: {VOICE: {"pause_sentence_ms": 900, "pause_paragraph_break_ms": 700}}
    }
    assert info.narration.controls["pause_sentence_ms"] == 900
    assert info.narration.controls["pause_paragraph_break_ms"] == 700
    assert "prepare_first" not in info.narration.controls


def test_a_saved_seed_decides_the_draws_of_a_model_that_takes_one(
    tmp_path: Path,
) -> None:
    supertonic = entry_of(MANIFEST, "supertonic:66m")
    voice = supertonic.voices[0].id
    with engine(tmp_path) as eng:
        saved = change_settings(
            eng, {"overrides": {supertonic.id: {voice: {"seed": 7}}}}
        )
        assert saved.status_code == 200
        response = eng.http.post(
            "/narrations",
            json={"source": SOURCE, "model": supertonic.id, "voice": voice},
        )
        assert response.status_code == 201
        narration_id = NarrationCreated.model_validate(response.json()).id
        run_to_done(eng, narration_id)
        info = snapshot(eng, narration_id)

    assert info.narration.controls["seed"] == 7
    assert {controls.seed for controls in eng.synthesizer.controls} == {7}


def test_a_seed_saved_where_the_dial_is_no_longer_offered_is_dropped(
    tmp_path: Path,
) -> None:
    with engine(tmp_path):
        pass
    write_settings_row(
        tmp_path,
        '{"kokoro:82m": {"af_heart": {"pause_sentence_ms": 900, "seed": 7}}}',
    )

    with engine(tmp_path) as eng:
        settings = settings_of(eng)
        narration_id = narrate_with_saved_dials(eng)
        run_to_done(eng, narration_id)
        info = snapshot(eng, narration_id)

    assert saved_dials(settings) == {"pause_sentence_ms": 900}
    assert info.narration.controls["pause_sentence_ms"] == 900
    assert "seed" not in info.narration.controls
    assert 7 not in {controls.seed for controls in eng.synthesizer.controls}


def test_a_control_this_build_removed_on_purpose_is_dropped_without_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with engine(tmp_path):
        pass
    write_settings_row(
        tmp_path,
        '{"kokoro:82m": {"af_heart": {"pause_sentence_ms": 900,'
        ' "prepare_first": true, "colour": "red"}}}',
    )

    for _start in range(2):
        caplog.clear()
        with caplog.at_level(logging.WARNING), engine(tmp_path) as eng:
            settings_of(eng)
        warned = [record.getMessage() for record in caplog.records]
        assert not any("prepare_first" in line for line in warned), warned
        assert any("colour" in line for line in warned), warned


def test_a_stale_override_is_reported_once_however_often_settings_are_read(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with engine(tmp_path):
        pass
    write_settings_row(
        tmp_path,
        '{"kokoro:82m": {"af_heart": {"colour": "red", "pause_sentence_ms": 900}}}',
    )

    with caplog.at_level(logging.WARNING), engine(tmp_path) as eng:
        for _read in range(3):
            settings_of(eng)
        assert change_settings(eng, {"speed": 1.25}).status_code == 200
        run_to_done(eng, narrate_with_saved_dials(eng))

    warned = [r.getMessage() for r in caplog.records if "colour" in r.getMessage()]
    assert len(warned) == 1, warned


def test_a_changed_dial_changes_the_next_narration_and_never_a_stored_one(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        before = narrate_with_saved_dials(eng)
        run_to_done(eng, before)
        stored = snapshot(eng, before).narration.controls
        audio = [block_bytes(eng, before, n) for n in range(3)]

        changed = change_settings(
            eng,
            {"overrides": {KOKORO.id: {VOICE: {"pause_sentence_ms": 1100}}}},
        )
        assert changed.status_code == 200
        after = narrate_with_saved_dials(eng)
        run_to_done(eng, after)

        assert snapshot(eng, after).narration.controls["pause_sentence_ms"] == 1100
        assert snapshot(eng, before).narration.controls == stored
        assert stored["pause_sentence_ms"] == KOKORO.tunables.pause_sentence_ms
        assert [block_bytes(eng, before, n) for n in range(3)] == audio


def test_a_stored_value_the_catalog_no_longer_admits_falls_back_to_the_preset(
    tmp_path: Path,
) -> None:
    with engine(tmp_path):
        pass
    write_settings_row(
        tmp_path,
        '{"kokoro:82m": {"af_heart": {"pause_sentence_ms": 999999999,'
        ' "retired_control": 3, "pause_paragraph_break_ms": 650}},'
        ' "retired-model:1b": {"x": {"seed": 1}}}',
    )

    with engine(tmp_path) as eng:
        settings = settings_of(eng)
        narration_id = narrate_with_saved_dials(eng)
        info = snapshot(eng, narration_id)

    assert settings["overrides"] == {
        KOKORO.id: {VOICE: {"pause_paragraph_break_ms": 650}}
    }
    assert (
        info.narration.controls["pause_sentence_ms"]
        == KOKORO.tunables.pause_sentence_ms
    )
    assert info.narration.controls["pause_paragraph_break_ms"] == 650


def test_a_value_outside_what_the_catalog_admits_is_refused_and_saves_nothing(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        refused = change_settings(
            eng,
            {
                "speed": 2.0,
                "overrides": {KOKORO.id: {VOICE: {"pause_sentence_ms": 999999999}}},
            },
        )
        settings = settings_of(eng)

    assert refused.status_code == 422
    assert settings["speed"] == 1.0
    assert saved_dials(settings) == {}


def test_a_refused_dial_says_why_in_the_dial_s_own_words(tmp_path: Path) -> None:
    first = KOKORO.tunables.first_block_chars
    with engine(tmp_path) as eng:
        too_far = change_settings(
            eng,
            {"overrides": {KOKORO.id: {VOICE: {"pause_sentence_ms": -1}}}},
        )
        out_of_order = change_settings(
            eng,
            {"overrides": {KOKORO.id: {VOICE: {"chunk_budget_chars": first - 1}}}},
        )
        # In the other order, each step is a pair the Engine takes.
        steps = [
            change_settings(eng, {"overrides": {KOKORO.id: {VOICE: dials}}})
            for dials in (
                {"first_block_chars": first - 2},
                {"first_block_chars": first - 2, "chunk_budget_chars": first - 1},
            )
        ]

    assert too_far.status_code == out_of_order.status_code == 422
    assert too_far.json()["error"] == {
        "version": 1,
        "code": "invalid_control",
        "message": "Sentence pause must be between 0 and 60000.",
    }
    assert out_of_order.json()["error"]["message"] == (
        f"First Block characters ({first}) cannot be more than "
        f"Characters per Block ({first - 1})."
    )
    assert [step.status_code for step in steps] == [200, 200]


def test_a_dial_the_voice_does_not_take_is_refused_in_words(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        refused = change_settings(
            eng, {"overrides": {KOKORO.id: {VOICE: {"no_such_dial": 1}}}}
        )

    assert refused.status_code == 422
    assert refused.json()["error"] == {
        "version": 1,
        "code": "invalid_control",
        "message": "This Voice takes no setting named no_such_dial.",
    }


def test_an_empty_record_for_a_voice_restores_the_preset(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        for dials in ({"pause_sentence_ms": 900}, {}):
            saved = change_settings(eng, {"overrides": {KOKORO.id: {VOICE: dials}}})
            assert saved.status_code == 200
        assert saved_dials(settings_of(eng)) == {}


@pytest.mark.parametrize(
    ("method", "body"),
    [("GET", None), ("PATCH", {"speed": 2.0})],
)
def test_both_routes_need_the_launch_token(
    tmp_path: Path, method: str, body: dict[str, float] | None
) -> None:
    with engine(tmp_path) as eng:
        bare = AsgiClient(eng.http.app, {})
        wrong = AsgiClient(eng.http.app, {"Authorization": f"Bearer {'b' * 32}"})
        try:
            for client in (bare, wrong):
                response = client.request(method, "/settings", json=body)
                assert response.status_code == 401
        finally:
            bare.close()
            wrong.close()


def test_a_settings_change_to_one_field_leaves_the_others_alone(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        first = change_settings(eng, {"audioBudgetBytes": 4321, "keepAudioDays": 3})
        second = change_settings(eng, {"keepAudioDays": None})
        settings = settings_of(eng)

    assert first.status_code == second.status_code == 200
    assert settings["audioBudgetBytes"] == 4321
    assert settings["keepAudioDays"] is None
