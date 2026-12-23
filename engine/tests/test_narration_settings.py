"""The settings row of the new store, read and written through
`/settings`."""

import sqlite3
from pathlib import Path

from conftest import AUTH, TOKEN, revision
from fastapi.testclient import TestClient
from narration_harness import KOKORO, MANIFEST, VOICE, Clock, FakeSynthesizer

from readily_engine.narration.narrations import Narrations
from readily_engine.server.app import create_app


def client(home: Path) -> TestClient:
    narrations = Narrations(
        home=home,
        catalog=MANIFEST,
        synthesizers=lambda _entry: FakeSynthesizer(),
        export_folder=home / "exports",
        clock=Clock(),
    )
    return TestClient(create_app(token=TOKEN, narrations=narrations))


def test_every_setting_survives_the_engine_starting_again(tmp_path: Path) -> None:
    first = client(tmp_path)
    saved = first.patch(
        "/settings",
        headers=AUTH,
        json={
            "audioBudgetBytes": 1234,
            "keepAudioDays": 9,
            "speed": 1.5,
            "modelId": KOKORO.id,
            "voiceId": VOICE,
            "overrides": {KOKORO.id: {VOICE: {"pause_sentence_ms": 900}}},
            "revision": revision(first, headers=AUTH),
        },
    )
    assert saved.status_code == 200

    restarted = client(tmp_path).get("/settings", headers=AUTH).json()

    assert restarted["audioBudgetBytes"] == 1234
    assert restarted["keepAudioDays"] == 9
    assert restarted["speed"] == 1.5
    assert (restarted["modelId"], restarted["voiceId"]) == (KOKORO.id, VOICE)
    assert restarted["overrides"] == {KOKORO.id: {VOICE: {"pause_sentence_ms": 900}}}


def test_a_speed_saved_above_three_times_by_an_earlier_build_reads_as_three(
    tmp_path: Path,
) -> None:
    # Earlier builds offered up to 4x, though speech never played faster than 3x.
    client(tmp_path)
    with sqlite3.connect(tmp_path / "narrations.db") as db:
        db.execute("UPDATE settings SET speed = 4.0")

    assert client(tmp_path).get("/settings", headers=AUTH).json()["speed"] == 3.0


def test_settings_routes_answer_503_when_the_store_cannot_be_read(
    tmp_path: Path,
) -> None:
    """A client treats 500 as a bug and 503 as try again, so a store that has
    gone away must say 503 with the Engine's own code."""
    transport = client(tmp_path)
    with sqlite3.connect(tmp_path / "narrations.db") as other:
        other.execute("DROP TABLE settings")

    answers = [
        transport.get("/settings", headers=AUTH),
        transport.patch(
            "/settings", headers=AUTH, json={"speed": 2, "revision": "unread"}
        ),
    ]

    assert [a.status_code for a in answers] == [503] * 2
    assert {a.json()["error"]["code"] for a in answers} == {"engine_unavailable"}


def test_a_patch_naming_a_setting_as_null_that_cannot_be_null_changes_nothing(
    tmp_path: Path,
) -> None:
    # Only `keepAudioDays` means something as null (never clean up). A null
    # anywhere else is a request the Engine cannot carry out, so it refuses
    # the whole PATCH instead of saving the rest and quietly skipping it.
    transport = client(tmp_path)
    before = transport.get("/settings", headers=AUTH).json()

    for field in ("speed", "audioBudgetBytes", "overrides"):
        refused = transport.patch(
            "/settings",
            headers=AUTH,
            json={field: None, "keepAudioDays": 30, "revision": before["revision"]},
        )
        assert refused.status_code == 422, field
        assert refused.json()["error"]["code"] == "invalid_request"
    refused = transport.patch(
        "/settings",
        headers=AUTH,
        json={
            "modelId": None,
            "voiceId": None,
            "keepAudioDays": 30,
            "revision": before["revision"],
        },
    )
    assert refused.status_code == 422

    assert transport.get("/settings", headers=AUTH).json() == before


def test_a_change_built_on_settings_the_engine_no_longer_holds_writes_nothing(
    tmp_path: Path,
) -> None:
    first = client(tmp_path)
    read = first.get("/settings", headers=AUTH).json()
    dials = {"overrides": {KOKORO.id: {VOICE: {"pause_sentence_ms": 900}}}}
    applied = first.patch(
        "/settings", headers=AUTH, json={**dials, "revision": read["revision"]}
    )
    stale = first.patch(
        "/settings",
        headers=AUTH,
        json={
            "speed": 2.0,
            "overrides": {KOKORO.id: {VOICE: {}}},
            "revision": read["revision"],
        },
    )

    assert applied.status_code == 200
    assert applied.json()["revision"] != read["revision"]
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "settings_changed"
    restarted = client(tmp_path)
    after = restarted.get("/settings", headers=AUTH).json()
    assert after["speed"] == 1.0
    assert after["overrides"] == dials["overrides"]
    # The settings name the same revision for an Engine started again, so a
    # change built on them before the restart is still taken after it.
    again = restarted.patch(
        "/settings",
        headers=AUTH,
        json={"speed": 2.0, "revision": applied.json()["revision"]},
    )
    assert again.status_code == 200
    assert again.json()["speed"] == 2.0
