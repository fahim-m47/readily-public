"""What the Narration routes refuse at their edges: a speed outside 0.5x to
3x, a cursor outside its Block, an Export before every Block is made, and a
huge Source that must not stall the Engine."""

import asyncio
import threading
import time
from pathlib import Path

import pytest
from narration_harness import (
    KOKORO,
    MANIFEST,
    SOURCE,
    VOICE,
    Clock,
    FakeSynthesizer,
    block_bytes,
    engine,
    events,
    first_snapshot,
    narrate,
    run_to_done,
    snapshot,
    wav_seconds,
)

from readily_engine.narration import narrations as narrations_module
from readily_engine.narration.narrations import STORE_FILE, Narrations
from readily_engine.narration.store import NarrationStore
from readily_engine.server.narration_wire import NarrateRequest, Ready
from readily_engine.server.wire import ErrorCode, error_body


def test_half_speed_doubles_a_block_and_the_edges_of_the_range_are_accepted(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        normal = wav_seconds(block_bytes(eng, narration_id, 0))
        slow = eng.http.get(
            f"/narrations/{narration_id}/blocks/0", params={"speed": 0.5}
        )
        fast = eng.http.get(
            f"/narrations/{narration_id}/blocks/0", params={"speed": 3.0}
        )
    assert slow.status_code == fast.status_code == 200
    assert wav_seconds(slow.content) == pytest.approx(normal * 2, abs=0.05)


@pytest.mark.parametrize("speed", [0, 0.49, 3.01, 4.0, -1, 100])
def test_a_speed_outside_half_to_three_is_refused_at_the_route(
    tmp_path: Path, speed: float
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        response = eng.http.get(
            f"/narrations/{narration_id}/blocks/0", params={"speed": speed}
        )
    assert response.status_code == 422


def _first_block_seconds(eng, narration_id: str) -> float:
    state = snapshot(eng, narration_id).blocks[0].state
    assert isinstance(state, Ready)
    return state.speech_sec + state.pause_sec


def test_a_cursor_past_the_end_of_a_ready_block_is_refused_and_not_kept(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        length = _first_block_seconds(eng, narration_id)
        inside = eng.http.patch(
            f"/narrations/{narration_id}/cursor",
            json={"block": 0, "offsetSec": length},
        )
        past = eng.http.patch(
            f"/narrations/{narration_id}/cursor",
            json={"block": 0, "offsetSec": length + 0.5},
        )
        kept = snapshot(eng, narration_id).narration.cursor
    assert inside.status_code == 204
    assert past.status_code == 422
    assert kept.offset_sec == pytest.approx(length)


def test_a_cursor_exactly_at_the_end_of_a_ready_block_is_kept_and_a_hair_past_is_not(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        block = NarrationStore(tmp_path / "home" / STORE_FILE).block(narration_id, 0)
        assert block is not None
        end = (block.speech_frames + block.pause_frames) / block.sample_rate
        at = eng.http.patch(
            f"/narrations/{narration_id}/cursor", json={"block": 0, "offsetSec": end}
        )
        past = eng.http.patch(
            f"/narrations/{narration_id}/cursor",
            json={"block": 0, "offsetSec": end + 1e-6},
        )
    assert (at.status_code, past.status_code) == (204, 422)


@pytest.mark.parametrize("offset", ["Infinity", "NaN", "-Infinity"])
def test_a_cursor_that_is_not_a_finite_number_is_refused_on_any_block(
    tmp_path: Path, offset: str
) -> None:
    allowed = threading.Semaphore(0)
    gate = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, gate) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            refused = eng.http.patch(
                f"/narrations/{narration_id}/cursor",
                json={"block": 1, "offsetSec": float(offset)},
            )
            allowed.release(100)
            list(stream)
        kept = snapshot(eng, narration_id).narration.cursor
    assert refused.status_code == 422
    assert kept.offset_sec == 0


def test_a_cursor_on_a_block_the_narration_does_not_have_is_refused(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        response = eng.http.patch(
            f"/narrations/{narration_id}/cursor",
            json={"block": 999, "offsetSec": 0},
        )
    assert response.status_code == 422


def test_export_waits_until_every_block_is_made_then_names_what_it_waits_for(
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
            early = eng.http.post(
                f"/narrations/{narration_id}/export", json={"format": "wav"}
            )
            allowed.release(100)
            list(stream)
        later = eng.http.post(
            f"/narrations/{narration_id}/export", json={"format": "wav"}
        )
    assert early.status_code == 409
    assert early.json() == error_body(ErrorCode.EXPORT_NOT_READY)
    assert later.status_code == 200


def test_a_huge_source_does_not_stall_the_event_loop_while_it_is_cut_into_blocks(
    tmp_path: Path, monkeypatch
) -> None:
    real_chunk = narrations_module.chunk

    def slow_chunk(*args, **kwargs):
        time.sleep(0.4)
        return real_chunk(*args, **kwargs)

    monkeypatch.setattr(narrations_module, "chunk", slow_chunk)
    narrations = Narrations(
        home=tmp_path / "home",
        catalog=MANIFEST,
        synthesizers=lambda _entry: FakeSynthesizer(),
        export_folder=tmp_path / "exports",
        clock=Clock(),
    )

    async def longest_pause_while_creating() -> float:
        longest = 0.0
        stop = asyncio.Event()

        async def tick() -> None:
            nonlocal longest
            last = time.monotonic()
            while not stop.is_set():
                await asyncio.sleep(0.01)
                now = time.monotonic()
                longest = max(longest, now - last)
                last = now

        ticking = asyncio.create_task(tick())
        await narrations.create(
            NarrateRequest(source=SOURCE, model=KOKORO.id, voice=VOICE)
        )
        stop.set()
        await ticking
        return longest

    assert asyncio.run(longest_pause_while_creating()) < 0.2
