"""History on the Narration routes: what a row tells the webview, deleting a
Narration, and opening a kept one again after the Engine restarted."""

import threading
from contextlib import suppress
from pathlib import Path

import pytest
from narration_harness import (
    SOURCE,
    Clock,
    FakeSynthesizer,
    engine,
    events,
    finish,
    first_snapshot,
    has_audio,
    kinds,
    listed,
    listed_ids,
    narrate,
    snapshot,
    still_there,
)

from readily_engine.narration.store import NarrationStore


def test_a_row_tells_model_voice_length_progress_and_how_much_is_made(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        narration_id = finish(eng)
        moved = eng.http.patch(
            f"/narrations/{narration_id}/cursor", json={"block": 1, "offsetSec": 0.5}
        )
        assert moved.status_code == 204
        (row,) = listed(eng).narrations
        blocks = snapshot(eng, narration_id).blocks
    assert row.id == narration_id
    assert row.model == "kokoro:82m"
    assert row.voice
    assert row.source_preview.startswith(SOURCE.split()[0])
    assert (row.cursor.block, row.cursor.offset_sec) == (1, 0.5)
    assert (row.block_count, row.ready_count, row.failed_count) == (
        len(blocks),
        len(blocks),
        0,
    )
    assert row.duration_sec > 0


def test_a_row_for_a_narration_still_being_made_counts_what_is_pending(
    tmp_path: Path,
) -> None:
    allowed = threading.Semaphore(1)
    gate = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, gate) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            for message in stream:
                if message.event == "block" and message.data.state.kind == "ready":
                    break
            (row,) = listed(eng).narrations
            allowed.release(100)
            list(stream)
    assert row.ready_count == 1
    assert row.block_count > 1


def test_deleting_a_narration_removes_its_row_its_audio_and_its_folder(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        keep = finish(eng)
        gone = finish(eng)
        folder = tmp_path / "home" / "narrations" / gone
        assert folder.is_dir()
        response = eng.http.delete(f"/narrations/{gone}")
        assert response.status_code == 204
        assert listed_ids(eng) == [keep]
        assert not has_audio(eng, gone)
        assert not still_there(eng, gone)
        assert eng.http.get(f"/narrations/{gone}/events").status_code == 404
        assert has_audio(eng, keep)
    assert not folder.exists()
    assert not list((tmp_path / "home" / "narrations").glob(".trash-*"))


def test_a_delete_killed_before_its_row_went_is_finished_by_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The kill lands while the database write is still to come, so the next
    # start must finish the delete from what is on disk.
    def killed(_store: NarrationStore, _narration_id: str) -> bool:
        raise OSError

    with engine(tmp_path) as first:
        keep = finish(first)
        gone = finish(first)
        before = first.http.get("/settings", params={"diskUsage": "true"}).json()
        with monkeypatch.context() as patch:
            patch.setattr(NarrationStore, "delete", killed)
            with suppress(OSError):
                first.http.delete(f"/narrations/{gone}")
    with engine(tmp_path) as restarted:
        assert listed_ids(restarted) == [keep]
        assert not still_there(restarted, gone)
        assert has_audio(restarted, keep)
        usage = restarted.http.get("/settings", params={"diskUsage": "true"}).json()
    assert 0 < usage["diskUsage"]["audioBytes"] < before["diskUsage"]["audioBytes"]
    assert [p.name for p in (tmp_path / "home" / "narrations").iterdir()] == [keep]


def test_a_start_without_the_database_keeps_the_audio_for_its_return(
    tmp_path: Path,
) -> None:
    # A database that is missing for one start says nothing about what the
    # reader deleted, so its Narrations play again once it is back.
    with engine(tmp_path) as first:
        keep = finish(first)
    home = tmp_path / "home"
    aside = tmp_path / "aside"
    aside.mkdir()
    for file in home.glob("narrations.db*"):
        file.rename(aside / file.name)
    with engine(tmp_path) as without:
        assert listed_ids(without) == []
    for file in home.glob("narrations.db*"):
        file.unlink()
    for file in aside.iterdir():
        file.rename(home / file.name)
    with engine(tmp_path) as restored:
        assert listed_ids(restored) == [keep]
        assert has_audio(restored, keep)


def test_deleting_one_that_is_not_there_is_not_found(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        assert eng.http.delete("/narrations/nope").status_code == 404


def test_a_kept_narration_reopens_after_a_restart_where_the_reader_left_it(
    tmp_path: Path,
) -> None:
    clock = Clock()
    with engine(tmp_path, clock=clock) as first:
        narration_id = finish(first)
        first.http.patch(
            f"/narrations/{narration_id}/cursor", json={"block": 2, "offsetSec": 0.25}
        )
        made = kinds(snapshot(first, narration_id).blocks)
    synthesizer = FakeSynthesizer()
    with engine(tmp_path, synthesizer, clock=clock) as restarted:
        assert listed_ids(restarted) == [narration_id]
        with events(restarted, narration_id) as stream:
            opened = first_snapshot(stream)
            rest = [message.event for message in stream]
        assert (opened.narration.cursor.block, opened.narration.cursor.offset_sec) == (
            2,
            0.25,
        )
        assert kinds(opened.blocks) == made
        assert rest == ["done"]
        assert has_audio(restarted, narration_id, 2)
    assert synthesizer.texts == []


@pytest.mark.parametrize("path", ["events", "blocks/0"])
def test_a_narration_that_was_never_there_is_not_found(
    tmp_path: Path, path: str
) -> None:
    with engine(tmp_path) as eng:
        assert eng.http.get(f"/narrations/nope/{path}").status_code == 404
