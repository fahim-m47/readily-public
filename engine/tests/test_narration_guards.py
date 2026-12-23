"""Behaviours a reader keeps that the old-path suites alone guarded: a Source
with no speech is refused, one failing write does not stop the Engine making
later Narrations, a model switch frees the last model, measured words are
placed after the trimmed lead, word ranges start on their word, a failed
Export leaves no file behind, and a cursor moved back stays back."""

import contextlib
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from conftest import wait_until
from narration_harness import (
    KOKORO,
    MANIFEST,
    SOURCE,
    VOICE,
    FakeSynthesizer,
    engine,
    events,
    first_snapshot,
    narrate,
    run_to_done,
    snapshot,
)

import readily_engine.narration.narrations as narrations_module
from readily_engine.narration.producer import Producer
from readily_engine.narration.settings import StoredControls
from readily_engine.narration.store import NarrationStore
from readily_engine.server.narration_wire import Ready
from readily_engine.timings import Timing, place_timings


def test_a_source_with_no_speech_is_refused(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        response = eng.http.post(
            "/narrations",
            json={
                "source": "\u200b\u200b",
                "model": KOKORO.id,
                "voice": VOICE,
            },
        )
        assert response.status_code == 422


def test_the_producer_survives_an_unexpected_error(tmp_path: Path, monkeypatch) -> None:
    real = NarrationStore.mark_ready
    calls = {"n": 0}

    def flaky(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("disk I/O error")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(NarrationStore, "mark_ready", flaky)
    with engine(tmp_path) as eng:
        first = narrate(eng)
        with events(eng, first) as stream:
            first_snapshot(stream)
            wait_until(lambda: calls["n"] >= 1)
        second = narrate(eng, SOURCE + " again")
        reader = threading.Thread(target=run_to_done, args=(eng, second), daemon=True)
        reader.start()
        reader.join(5)
        assert not reader.is_alive(), "the second Narration was never made"
        assert all(b.state.kind == "ready" for b in snapshot(eng, second).blocks)


@dataclass
class Unloading(FakeSynthesizer):
    unloads: int = 0

    def unload(self) -> None:
        self.unloads += 1


def test_switching_model_unloads_the_last(tmp_path: Path) -> None:
    made: dict[str, Unloading] = {}
    producer = Producer(
        store=NarrationStore(tmp_path / "n.db"),
        files=tmp_path / "files",
        catalog=MANIFEST,
        synthesizers=lambda entry: made.setdefault(entry.id, Unloading()),
        clean_up=lambda _ids: 0,
        controls=StoredControls(),
    )
    a, b = MANIFEST.models[0], MANIFEST.models[1]
    producer._synthesizer(a)
    producer._synthesizer(b)
    assert made[a.id].unloads == 1


def test_a_measured_word_is_placed_after_the_trim() -> None:
    words = place_timings(
        (
            Timing(
                start_char=0,
                end_char=5,
                start_sec=0.3,
                end_sec=0.6,
                provenance="spoken",
            ),
        ),
        text="Hello",
        source_start=0,
        trim_start_sec=0.2,
        duration_sec=1.0,
        timeline_start_sec=0,
    )
    assert abs(words[0].start_sec - 0.1) < 1e-9


def test_every_word_range_starts_on_its_word(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        nid = narrate(eng)
        run_to_done(eng, nid)
        snap = snapshot(eng, nid)
    source = snap.narration.source
    for block in snap.blocks:
        assert isinstance(block.state, Ready)
        for word in block.state.words:
            text = source[word.start : word.end]
            assert text == text.strip(), (block.n, repr(text))


def test_a_failed_export_leaves_nothing_in_the_folder(
    tmp_path: Path, monkeypatch
) -> None:
    def broken(_pcm, _rate, path: Path) -> None:
        path.write_bytes(b"half")
        raise OSError("encoder died")

    monkeypatch.setattr(narrations_module, "export_encoders", lambda: {"wav": broken})
    with engine(tmp_path) as eng:
        nid = narrate(eng)
        run_to_done(eng, nid)
        with contextlib.suppress(OSError):
            eng.http.post(f"/narrations/{nid}/export", json={"format": "wav"})
        assert list(eng.export_folder.iterdir()) == []


def test_a_cursor_moved_back_is_kept(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        nid = narrate(eng)
        run_to_done(eng, nid)
        for block in (2, 0):
            eng.http.patch(
                f"/narrations/{nid}/cursor", json={"block": block, "offsetSec": 0}
            )
        assert snapshot(eng, nid).narration.cursor.block == 0
