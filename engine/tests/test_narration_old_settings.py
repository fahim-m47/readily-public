"""An updating reader's settings carry over from the old readily.db when the
new store is first made, and nothing else does. Read through the settings
routes, which is all a reader sees."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from conftest import AUTH, revision
from fastapi.testclient import TestClient
from narration_harness import KOKORO, MANIFEST, VOICE
from test_narration_settings import client

# The settings table of the last old schema (version 8), as the old Engine
# left it.
OLD_SETTINGS = """
    CREATE TABLE settings (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        selected_model_id TEXT,
        selected_voice_id TEXT,
        segment_budget_bytes INTEGER NOT NULL CHECK (segment_budget_bytes > 0),
        keep_audio_days INTEGER CHECK (keep_audio_days >= 0),
        speed REAL NOT NULL DEFAULT 1.0,
        control_overrides TEXT NOT NULL DEFAULT '{}'
    )
"""
OTHER_VOICE = next(v.id for v in KOKORO.voices if v.id != VOICE)


def old_database(
    home: Path,
    *,
    model: str | None = KOKORO.id,
    voice: str | None = VOICE,
    speed: float = 1.75,
    budget: int = 1_073_741_824,
    days: int | None = 7,
    overrides: str = json.dumps({KOKORO.id: {VOICE: {"pause_sentence_ms": 900}}}),
) -> Path:
    path = home / "readily.db"
    home.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute(OLD_SETTINGS)
        db.execute(
            "INSERT INTO settings VALUES (1, ?, ?, ?, ?, ?, ?)",
            (model, voice, budget, days, speed, overrides),
        )
        db.execute("CREATE TABLE narrations(id TEXT)")
        db.execute("INSERT INTO narrations VALUES ('old')")
        db.commit()
    return path


def crashed_wal_database(home: Path) -> list[Path]:
    """An old readily.db in WAL mode whose newest writes sit unmerged in the
    -wal, as a crashed old app leaves it. Opening it read-write would merge
    them into readily.db and delete the -wal."""
    maker = home / "maker"
    old_database(maker)
    with closing(sqlite3.connect(maker / "readily.db")) as db:
        db.execute("PRAGMA journal_mode = WAL")
    live = sqlite3.connect(maker / "readily.db")
    live.execute("PRAGMA wal_autocheckpoint = 0")
    live.execute("UPDATE settings SET speed = 1.25")
    live.commit()
    files = [home / "readily.db", home / "readily.db-wal"]
    for file in files:
        shutil.copy(maker / file.name, file)
    live.close()
    shutil.rmtree(maker)
    return files


def saved(app: TestClient) -> dict[str, object]:
    settings = app.get("/settings", headers=AUTH).json()
    return {
        "model": settings["modelId"],
        "voice": settings["voiceId"],
        "speed": settings["speed"],
        "budget": settings["audioBudgetBytes"],
        "days": settings["keepAudioDays"],
        "overrides": settings["overrides"].get(KOKORO.id, {}).get(VOICE, {}),
    }


def defaults(tmp_path: Path) -> dict[str, object]:
    """What a reader with no old file sees."""
    return saved(client(tmp_path / "fresh"))


CARRIED = {
    "model": KOKORO.id,
    "voice": VOICE,
    "speed": 1.75,
    "budget": 1_073_741_824,
    "days": 7,
    "overrides": {"pause_sentence_ms": 900},
}


def test_every_setting_arrives_and_the_old_file_is_left_as_it_was(
    tmp_path: Path,
) -> None:
    old = old_database(tmp_path)
    before = old.read_bytes()

    assert saved(client(tmp_path)) == CARRIED
    assert old.read_bytes() == before


def test_a_crashed_wal_old_file_is_not_merged_or_changed_by_a_start(
    tmp_path: Path,
) -> None:
    files = crashed_wal_database(tmp_path)
    before = [file.read_bytes() for file in files]
    assert len(before[1]) > 0

    assert saved(client(tmp_path))["speed"] == 1.25
    assert [file.read_bytes() for file in files] == before


def test_a_second_start_keeps_what_the_reader_changed_since(tmp_path: Path) -> None:
    old_database(tmp_path)
    first = client(tmp_path)
    changed = first.patch(
        "/settings",
        headers=AUTH,
        json={
            "speed": 2.5,
            "modelId": KOKORO.id,
            "voiceId": OTHER_VOICE,
            "revision": revision(first, headers=AUTH),
        },
    )
    assert changed.status_code == 200

    again = saved(client(tmp_path))
    assert again["speed"] == 2.5
    assert again["voice"] == OTHER_VOICE


def test_no_old_file_means_defaults(tmp_path: Path) -> None:
    assert saved(client(tmp_path)) == defaults(tmp_path)


def test_an_unreadable_or_unknown_old_file_means_defaults_and_a_start(
    tmp_path: Path,
) -> None:
    garbage = tmp_path / "garbage"
    garbage.mkdir()
    (garbage / "readily.db").write_bytes(b"not a database" * 100)
    other = tmp_path / "other"
    other.mkdir()
    with closing(sqlite3.connect(other / "readily.db")) as db:
        db.execute("CREATE TABLE unrelated(x)")
        db.commit()

    assert saved(client(garbage)) == defaults(tmp_path)
    assert saved(client(other)) == defaults(tmp_path)


def test_a_value_the_new_build_refuses_falls_back_alone(tmp_path: Path) -> None:
    old_database(
        tmp_path,
        model="gone-model:1b",
        speed=0.1,
        days=10**9,
        overrides="not json",
    )

    assert saved(client(tmp_path)) == defaults(tmp_path) | {"budget": 1_073_741_824}


def test_a_speed_above_three_times_arrives_as_three(tmp_path: Path) -> None:
    # The old app offered up to 4x, though speech never played faster than 3x.
    old_database(tmp_path, speed=4.0)

    assert saved(client(tmp_path)) == CARRIED | {"speed": 3.0}


def test_a_bad_budget_falls_back_to_the_default_alone(tmp_path: Path) -> None:
    old = old_database(tmp_path)
    with closing(sqlite3.connect(old)) as db:
        db.execute("PRAGMA ignore_check_constraints = ON")
        db.execute("UPDATE settings SET segment_budget_bytes = -1")
        db.commit()

    assert saved(client(tmp_path)) == CARRIED | {"budget": 5 * 1024**3}


def test_a_voice_the_model_lacks_drops_the_pair_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    old_database(tmp_path, voice="no-such-voice")
    fresh = defaults(tmp_path)

    assert saved(client(tmp_path)) == CARRIED | {
        "model": fresh["model"],
        "voice": fresh["voice"],
    }


def test_a_relative_data_folder_still_carries_the_old_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_database(tmp_path / "data")
    monkeypatch.chdir(tmp_path)

    assert saved(client(Path("data"))) == CARRIED


def test_a_saved_word_timing_choice_is_dropped_and_the_rest_is_kept(
    tmp_path: Path,
) -> None:
    # The old Engine offered a Word timing control, and a reader could have
    # saved the wav2vec2 aligner as its value. That choice no longer exists.
    qwen = MANIFEST.find("qwen3-tts:0.6b")
    assert qwen is not None
    voice = qwen.default_voice
    saved_overrides = {
        qwen.id: {
            voice: {"word_timing": "wav2vec2:base-960h", "pause_sentence_ms": 900}
        }
    }
    old_database(
        tmp_path, model=qwen.id, voice=voice, overrides=json.dumps(saved_overrides)
    )

    overrides = client(tmp_path).get("/settings", headers=AUTH).json()["overrides"]

    assert overrides == {qwen.id: {voice: {"pause_sentence_ms": 900}}}
