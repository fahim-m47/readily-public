"""How a Narration is kept, ended and cleaned up, through the real ASGI app.

A Narration lives as long as its event stream is open. Closing the stream
makes the Engine finish the Block in hand and stop, and a Narration that never
got a ready Block is deleted with it. Clean-up drops the audio of old and
least recently played Narrations, never the open one, and leaves their records
in History. Starting the Engine again is building a second Narrations over the
same data folder, and it is when clean-up and the deletion of leftovers run
(the plan says they run at Engine start, not that it is done by the time the
Engine is built, so these cases wait for the result).

Every case that needs the behaviour is a strict expected failure. The fake
model is held on a semaphore wherever a case needs a Block in hand.
"""

import threading
from pathlib import Path

from conftest import wait_until
from narration_harness import (
    DAY,
    FAILING_SOURCE,
    OTHER_SOURCE,
    SOURCE,
    Clock,
    FakeSynthesizer,
    block_bytes,
    block_text,
    engine,
    events,
    finish,
    first_snapshot,
    has_audio,
    holds_for,
    kinds,
    listed,
    listed_ids,
    narrate,
    ready_count,
    run_to_done,
    set_retention,
    snapshot,
    still_there,
)

from readily_engine.server.narration_wire import Failed


def test_a_failed_block_is_tried_once_stored_with_a_message_and_skipped(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng, FAILING_SOURCE)
        messages = run_to_done(eng, narration_id)
        stored = snapshot(eng, narration_id).blocks
        tried = [text for text in eng.synthesizer.texts if "FAIL" in text]
        failed = [block for block in stored if block.state.kind == "failed"]
        assert len(failed) == 1
        response = eng.http.get(f"/narrations/{narration_id}/blocks/{failed[0].n}")
        assert response.status_code == 404
    # Only that a message is stored and sent, not what it says.
    state = failed[0].state
    assert isinstance(state, Failed)
    assert state.message
    sent = [
        message.data
        for message in messages
        if message.event == "block" and message.data.state.kind == "failed"
    ]
    assert [change.n for change in sent] == [failed[0].n]
    assert sent[0].state == state
    assert len(tried) == 1
    assert {block.state.kind for block in stored if block.n != failed[0].n} == {"ready"}


def test_closing_the_stream_before_any_block_is_ready_deletes_the_narration(
    tmp_path: Path,
) -> None:
    allowed = threading.Semaphore(0)
    synthesizer = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            wait_until(synthesizer.started.is_set)
        allowed.release(10)
        wait_until(lambda: not still_there(eng, narration_id), timeout=5)
        assert listed_ids(eng) == []
        holds_for(lambda: len(synthesizer.texts) == 1)


def test_closing_after_a_ready_block_keeps_it_and_stops_after_the_block_in_hand(
    tmp_path: Path,
) -> None:
    allowed = threading.Semaphore(0)
    synthesizer = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            allowed.release(1)
            wait_until(lambda: len(synthesizer.texts) == 2)
            wait_until(lambda: has_audio(eng, narration_id, 0))
        allowed.release(10)
        wait_until(lambda: has_audio(eng, narration_id, 1), timeout=5)
        holds_for(lambda: len(synthesizer.texts) == 2)
        assert not has_audio(eng, narration_id, 2)
        rows = listed(eng).narrations
    assert [row.id for row in rows] == [narration_id]
    assert rows[0].ready_count == 2


def test_a_narration_that_never_had_audio_is_deleted_when_its_stream_closes(
    tmp_path: Path,
) -> None:
    with engine(tmp_path, FakeSynthesizer(fail_all=True)) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            messages = list(stream)
        assert messages[0].event == "snapshot"
        assert messages[-1].event == "done"
        wait_until(lambda: not still_there(eng, narration_id), timeout=5)
        assert listed_ids(eng) == []
        assert len(eng.synthesizer.texts) == len(messages[0].data.blocks)


def test_a_narration_that_was_never_opened_is_deleted_when_the_engine_starts(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as first:
        leftover = narrate(first)
    with engine(tmp_path) as restarted:
        wait_until(lambda: not still_there(restarted, leftover), timeout=5)


def test_a_kept_narration_survives_the_engine_starting_again(tmp_path: Path) -> None:
    with engine(tmp_path) as first:
        kept = finish(first)
    with engine(tmp_path) as restarted:
        assert listed_ids(restarted) == [kept]
        assert has_audio(restarted, kept)


def test_the_engine_works_on_the_newest_of_two_open_narrations(tmp_path: Path) -> None:
    allowed = threading.Semaphore(0)
    synthesizer = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, synthesizer) as eng:
        older = narrate(eng, SOURCE)
        newer = narrate(eng, OTHER_SOURCE)
        with events(eng, older) as older_stream:
            first_snapshot(older_stream)
            wait_until(synthesizer.started.is_set)
            with events(eng, newer) as newer_stream:
                newer_blocks = first_snapshot(newer_stream).blocks
                allowed.release(10)
                wait_until(lambda: has_audio(eng, newer, 0), timeout=5)
    # The Block in hand is the older one's, and the next is the newer one's.
    assert synthesizer.texts[1].strip() == block_text(OTHER_SOURCE, newer_blocks[0])


def test_a_snapshot_shows_the_block_in_hand_as_making(tmp_path: Path) -> None:
    allowed = threading.Semaphore(0)
    synthesizer = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            for message in stream:
                if message.event == "block" and message.data.state.kind == "making":
                    break
            with events(eng, narration_id) as again:
                during = first_snapshot(again)
            allowed.release(10)
    assert kinds(during.blocks)[:2] == ["making", "pending"]


def test_making_is_never_stored(tmp_path: Path) -> None:
    allowed = threading.Semaphore(0)
    synthesizer = FakeSynthesizer(allowed=allowed)
    held_permits = threading.Semaphore(0)
    held = FakeSynthesizer(allowed=held_permits)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            allowed.release(1)
            wait_until(lambda: len(synthesizer.texts) == 2)
            wait_until(lambda: has_audio(eng, narration_id, 0))
            # Block 0 is ready and Block 1 is in hand, as seen from outside.
            with engine(tmp_path, held) as restarted:
                # The restarted Engine's one producer is kept busy on a decoy
                # Narration, so it cannot pick Block 1 up and show it as making.
                decoy = narrate(restarted, OTHER_SOURCE)
                with events(restarted, decoy) as decoy_stream:
                    first_snapshot(decoy_stream)
                    wait_until(held.started.is_set)
                    stored = snapshot(restarted, narration_id).blocks
                held_permits.release(10)
            allowed.release(10)
    assert kinds(stored)[:2] == ["ready", "pending"]
    assert "making" not in kinds(stored)


def test_the_next_block_made_follows_the_cursor_then_falls_back_before_it(
    tmp_path: Path,
) -> None:
    allowed = threading.Semaphore(0)
    synthesizer = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            blocks = first_snapshot(stream).blocks
            wait_until(synthesizer.started.is_set)
            target = len(blocks) - 1
            moved = eng.http.patch(
                f"/narrations/{narration_id}/cursor",
                json={"block": target, "offsetSec": 0},
            )
            assert moved.status_code == 204
            allowed.release(10)
            list(stream)
    # The Block in hand is not interrupted. After it comes the Block at the
    # cursor, and with none left at or after it, the first one before it.
    order = [0, target, *range(1, target)]
    assert [text.strip() for text in synthesizer.texts] == [
        block_text(SOURCE, blocks[n]) for n in order
    ]


def test_clean_up_drops_the_audio_of_narrations_not_played_for_the_keep_days(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        set_retention(eng, days=7, budget=10**9)
        old = finish(eng)
        eng.clock.now += 8 * DAY
        recent = finish(eng)
        # Clean-up runs when a Narration finishes, which can be after done is sent.
        wait_until(lambda: not has_audio(eng, old), timeout=5)
        wait_until(lambda: ready_count(eng, old) == 0, timeout=5)
        assert has_audio(eng, recent)
        assert set(kinds(snapshot(eng, old).blocks)) == {"pending"}


def test_clean_up_drops_the_least_recently_played_until_under_the_budget(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        set_retention(eng, days=365, budget=10**9)
        first = finish(eng)
        size = sum(
            len(block_bytes(eng, first, block.n))
            for block in snapshot(eng, first).blocks
        )
        set_retention(eng, days=365, budget=round(size * 2.5))
        eng.clock.now += DAY
        second = finish(eng)
        eng.clock.now += DAY
        # Playing the first one is what makes it newer than the second.
        moved = eng.http.patch(
            f"/narrations/{first}/cursor", json={"block": 1, "offsetSec": 0}
        )
        assert moved.status_code == 204
        assert has_audio(eng, first)
        assert has_audio(eng, second)
        eng.clock.now += DAY
        third = finish(eng)
        wait_until(lambda: not has_audio(eng, second), timeout=5)
        assert has_audio(eng, first)
        assert has_audio(eng, third)


def test_clean_up_never_takes_the_open_narration(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        set_retention(eng, days=1, budget=1)
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            list(stream)
            assert has_audio(eng, narration_id)


def test_clean_up_runs_when_the_engine_starts(tmp_path: Path) -> None:
    clock = Clock()
    with engine(tmp_path, clock=clock) as first:
        set_retention(first, days=7, budget=10**9)
        old = finish(first)
    clock.now += 8 * DAY
    with engine(tmp_path, clock=clock) as restarted:
        wait_until(lambda: not has_audio(restarted, old), timeout=5)
        wait_until(lambda: ready_count(restarted, old) == 0, timeout=5)
        assert set(kinds(snapshot(restarted, old).blocks)) == {"pending"}


def test_a_cleaned_narration_stays_in_history_and_makes_its_audio_again(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        set_retention(eng, days=7, budget=10**9)
        old = finish(eng)
        eng.clock.now += 8 * DAY
        finish(eng)
        assert old in listed_ids(eng)
        wait_until(lambda: not has_audio(eng, old), timeout=5)
        moved = eng.http.patch(
            f"/narrations/{old}/cursor", json={"block": 0, "offsetSec": 0}
        )
        assert moved.status_code == 204
        run_to_done(eng, old)
        assert has_audio(eng, old)
        assert set(kinds(snapshot(eng, old).blocks)) == {"ready"}
