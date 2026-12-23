"""How the producer treats a model that is slow to arrive, a Narration that is
already finished, two readers of one Narration, and files that are going away."""

import asyncio
import logging
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from conftest import wait_until
from narration_harness import (
    DAY,
    KOKORO,
    MANIFEST,
    OTHER_SOURCE,
    SOURCE,
    VOICE,
    Clock,
    FakeSynthesizer,
    engine,
    events,
    finish,
    first_snapshot,
    has_audio,
    holds_for,
    kinds,
    narrate,
    run_to_done,
    set_retention,
    snapshot,
)

from readily_engine.narration import producer as producer_module
from readily_engine.narration.cleanup import audio_bytes
from readily_engine.narration.narrations import Narrations
from readily_engine.server.narration_wire import NarrateRequest, Ready


class _LoadFails(FakeSynthesizer):
    def __init__(self) -> None:
        super().__init__()
        self.unloads = 0

    def prewarm(self) -> bool:
        raise RuntimeError("the load died halfway")

    def unload(self) -> None:
        self.unloads += 1


def test_a_model_whose_load_raised_is_unloaded_so_its_memory_is_not_held(
    tmp_path: Path,
) -> None:
    synthesizer = _LoadFails()
    with engine(tmp_path, synthesizer) as eng:
        run_to_done(eng, narrate(eng))
    assert synthesizer.unloads >= 1


class _DownloadedLate(FakeSynthesizer):
    """Not installed on the first warm-up. Once it is, the first warm-up that
    finds it takes `LOAD` seconds, and `generate` pays the same if nothing
    warmed it, as a lazy model does."""

    LOAD = 0.4

    def __init__(self) -> None:
        super().__init__()
        self.warm = False
        self.warm_ups = 0

    def prewarm(self) -> bool:
        self.warm_ups += 1
        if self.warm_ups == 1:
            return False
        time.sleep(self.LOAD)
        self.warm = True
        return True

    def synthesize(self, text, voice, controls):
        if not self.warm:
            time.sleep(self.LOAD)
            self.warm = True
        return super().synthesize(text, voice, controls)


def test_a_model_downloaded_between_warm_up_and_the_block_is_not_timed(
    tmp_path: Path,
) -> None:
    synthesizer = _DownloadedLate()
    with engine(tmp_path, synthesizer) as eng:
        messages = run_to_done(eng, narrate(eng))
    ready = [
        m.data.state
        for m in messages
        if m.event == "block" and isinstance(m.data.state, Ready)
    ]
    assert ready
    assert ready[0].made_in_sec < _DownloadedLate.LOAD / 2


def test_a_finished_narration_reopened_while_another_block_is_in_hand_ends_at_once(
    tmp_path: Path,
) -> None:
    held = FakeSynthesizer()
    with engine(tmp_path, held) as eng:
        finished = finish(eng)
        held.allowed = threading.Semaphore(0)
        held.started.clear()
        other = narrate(eng)
        with events(eng, other) as busy:
            first_snapshot(busy)
            assert held.started.wait(2)
            started = time.monotonic()
            with events(eng, finished) as reopened:
                names = [message.event for message in reopened]
            assert names == ["snapshot", "done"]
            assert time.monotonic() - started < 1
            held.allowed.release(100)


def test_two_streams_on_one_narration_each_get_the_snapshot_and_done(
    tmp_path: Path,
) -> None:
    allowed = threading.Semaphore(0)
    gate = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, gate) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as first, events(eng, narration_id) as second:
            first_snapshot(first)
            first_snapshot(second)
            allowed.release(100)
            assert [m.event for m in first][-1] == "done"
            assert [m.event for m in second][-1] == "done"


def test_closing_one_of_two_streams_does_not_stop_the_other_or_lose_the_narration(
    tmp_path: Path,
) -> None:
    allowed = threading.Semaphore(0)
    gate = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, gate) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as survivor:
            first_snapshot(survivor)
            with events(eng, narration_id) as leaving:
                first_snapshot(leaving)
            allowed.release(100)
            assert [m.event for m in survivor][-1] == "done"
        assert has_audio(eng, narration_id)


def test_the_producer_lock_is_free_while_a_removed_narrations_files_go(
    tmp_path: Path, monkeypatch
) -> None:
    narrations = Narrations(
        home=tmp_path / "home",
        catalog=MANIFEST,
        synthesizers=lambda _entry: FakeSynthesizer(),
        export_folder=tmp_path / "exports",
        clock=Clock(),
    )
    created = asyncio.run(
        narrations.create(NarrateRequest(source=SOURCE, model=KOKORO.id, voice=VOICE))
    )
    deleting = threading.Event()
    release = threading.Event()
    deleter = threading.current_thread()

    def slow_empty(_files: Path) -> None:
        if threading.current_thread() is not deleter:
            deleting.set()
            release.wait(5)

    monkeypatch.setattr(producer_module, "empty_trash", slow_empty)
    worker = threading.Thread(target=narrations.producer.delete, args=(created,))
    worker.start()
    try:
        assert deleting.wait(2)
        asked = threading.Thread(target=narrations.producer.is_gone, args=(created,))
        asked.start()
        asked.join(1)
        assert not asked.is_alive()
    finally:
        release.set()
        worker.join(5)


def test_deleting_a_narration_does_not_wait_for_its_files_to_be_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    narrations = Narrations(
        home=tmp_path / "home",
        catalog=MANIFEST,
        synthesizers=lambda _entry: FakeSynthesizer(),
        export_folder=tmp_path / "exports",
        clock=Clock(),
    )
    created = asyncio.run(
        narrations.create(NarrateRequest(source=SOURCE, model=KOKORO.id, voice=VOICE))
    )
    release = threading.Event()
    monkeypatch.setattr(producer_module, "empty_trash", lambda _files: release.wait(5))
    try:
        started = time.monotonic()
        assert narrations.producer.delete(created)
        assert time.monotonic() - started < 1
    finally:
        release.set()


def test_the_block_in_hand_keeps_its_narrations_audio_when_its_reader_has_gone(
    tmp_path: Path,
) -> None:
    gate = FakeSynthesizer(allowed=threading.Semaphore(100))
    with engine(tmp_path, gate) as eng:
        other = finish(eng, OTHER_SOURCE)
        gate.allowed = threading.Semaphore(1)
        spoken_before = len(gate.texts)
        making = narrate(eng)
        with events(eng, making) as stream:
            first_snapshot(stream)
            for message in stream:
                if message.event == "block" and message.data.state.kind == "ready":
                    break
            # The first Block took the one permit; the second has begun.
            wait_until(lambda: len(gate.texts) >= spoken_before + 2, timeout=5)
        with events(eng, other) as reading:
            first_snapshot(reading)
            set_retention(eng, days=365, budget=1000)
            holds_for(lambda: has_audio(eng, making), seconds=0.3)
        gate.allowed.release(100)


def test_the_audio_of_a_narration_waiting_for_the_trash_is_not_counted(
    tmp_path: Path,
) -> None:
    (tmp_path / "n1").mkdir()
    (tmp_path / "n1" / "0.wav").write_bytes(b"x" * 10)
    (tmp_path / ".trash-ab").mkdir()
    (tmp_path / ".trash-ab" / "0.wav").write_bytes(b"x" * 1000)
    assert audio_bytes(tmp_path) == 10


def test_a_block_file_removed_after_it_was_listed_is_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "n1").mkdir()
    (tmp_path / "n1" / "0.wav").write_bytes(b"x" * 10)
    (tmp_path / "n1" / "1.wav").write_bytes(b"x" * 20)
    listed = Path.glob

    # Clean-up or the trash takes a file after the walk has found it: any
    # check of what kind of file it is answers as it did when it was listed.
    def glob_then_remove(self: Path, pattern: str) -> list[Path]:
        paths = list(listed(self, pattern))
        (tmp_path / "n1" / "1.wav").unlink()
        return paths

    monkeypatch.setattr(Path, "glob", glob_then_remove)
    monkeypatch.setattr(Path, "is_file", lambda _self: True)
    assert audio_bytes(tmp_path) == 10


def test_the_narration_the_reader_just_finished_keeps_its_audio_until_another_opens(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        set_retention(eng, days=7, budget=10**9)
        listened = finish(eng)
        eng.clock.now += 8 * DAY
        set_retention(eng, days=7, budget=10**9)
        holds_for(lambda: has_audio(eng, listened), seconds=0.3)
        later = finish(eng)
        wait_until(lambda: not has_audio(eng, listened), timeout=5)
        assert has_audio(eng, later)


def test_a_restart_removes_unfinished_block_files_and_folders_in_the_trash(
    tmp_path: Path,
) -> None:
    clock = Clock()
    with engine(tmp_path, clock=clock) as first:
        narration_id = finish(first)
    files = tmp_path / "home" / "narrations"
    leftover = files / narration_id / ".3.wav.4242.part"
    leftover.write_bytes(b"half a Block")
    (files / ".trash-abc").mkdir()
    (files / ".trash-abc" / "0.wav").write_bytes(b"old")
    with engine(tmp_path, clock=clock):
        assert not leftover.exists()
        assert not (files / ".trash-abc").exists()
        assert (files / narration_id / "0.wav").exists()


def test_a_stored_narration_with_a_value_its_model_no_longer_admits_resumes(
    tmp_path: Path,
) -> None:
    # A stored Narration's controls answer to the rule a reader's saved dials
    # do: a value the entry's range no longer admits falls back to the
    # entry's own, and the remaining Blocks are still made.
    clock = Clock()
    with engine(tmp_path, clock=clock) as first:
        narration_id = finish(first)
        total = len(snapshot(first, narration_id).blocks)
    files = tmp_path / "home" / "narrations" / narration_id
    with sqlite3.connect(tmp_path / "home" / "narrations.db") as db:
        db.execute(
            "UPDATE narrations SET controls = '{\"pause_sentence_ms\": 999999999}'"
        )
        db.execute(
            "UPDATE blocks SET state = 'pending', speech_frames = NULL, "
            "pause_frames = NULL, sample_rate = NULL, made_in_sec = NULL, "
            "words = NULL WHERE n >= 1"
        )
    for n in range(1, total):
        (files / f"{n}.wav").unlink()

    resumed = FakeSynthesizer()
    with engine(tmp_path, synthesizer=resumed, clock=clock) as eng:
        run_to_done(eng, narration_id)

        assert len(resumed.texts) == total - 1
        assert kinds(snapshot(eng, narration_id).blocks) == ["ready"] * total


def test_a_stored_narration_with_a_control_its_model_no_longer_declares_resumes(
    tmp_path: Path,
) -> None:
    # Narrations stored before the Word timing choice was removed hold
    # "word_timing" among their controls, and the model declares no such
    # control now. Resuming one must still make its remaining Blocks.
    clock = Clock()
    with engine(tmp_path, clock=clock) as first:
        narration_id = finish(first)
        total = len(snapshot(first, narration_id).blocks)
    files = tmp_path / "home" / "narrations" / narration_id
    with sqlite3.connect(tmp_path / "home" / "narrations.db") as db:
        db.execute('UPDATE narrations SET controls = \'{"word_timing": "off"}\'')
        db.execute(
            "UPDATE blocks SET state = 'pending', speech_frames = NULL, "
            "pause_frames = NULL, sample_rate = NULL, made_in_sec = NULL, "
            "words = NULL WHERE n >= 1"
        )
    for n in range(1, total):
        (files / f"{n}.wav").unlink()

    resumed = FakeSynthesizer()
    with engine(tmp_path, synthesizer=resumed, clock=clock) as eng:
        run_to_done(eng, narration_id)

        assert len(resumed.texts) == total - 1
        assert kinds(snapshot(eng, narration_id).blocks) == ["ready"] * total
        assert all(has_audio(eng, narration_id, n) for n in range(total))


def test_a_control_stale_in_both_a_narration_and_the_saved_dials_is_reported_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Clock()
    with engine(tmp_path, clock=clock) as first:
        narration_id = finish(first)
        total = len(snapshot(first, narration_id).blocks)
    with sqlite3.connect(tmp_path / "home" / "narrations.db") as db:
        db.execute('UPDATE narrations SET controls = \'{"colour": "red"}\'')
        db.execute(
            "UPDATE settings SET overrides = ?",
            (f'{{"{KOKORO.id}": {{"{VOICE}": {{"colour": "red"}}}}}}',),
        )
        db.execute(
            "UPDATE blocks SET state = 'pending', speech_frames = NULL, "
            "pause_frames = NULL, sample_rate = NULL, made_in_sec = NULL, "
            "words = NULL WHERE n >= 1"
        )
    for n in range(1, total):
        (tmp_path / "home" / "narrations" / narration_id / f"{n}.wav").unlink()

    with caplog.at_level(logging.WARNING), engine(tmp_path, clock=clock) as eng:
        assert eng.http.get("/settings").status_code == 200
        run_to_done(eng, narration_id)

    warned = [r.getMessage() for r in caplog.records if "colour" in r.getMessage()]
    assert len(warned) == 1, warned
