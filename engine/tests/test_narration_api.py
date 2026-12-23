"""The narration routes, driven in-process through the real ASGI app with a
fake model: a Source is narrated into one WAV file per Block, followed through
an event stream, fetched at a speed, listed, deleted and exported.

The behaviour is not built yet, so every case that needs it is a strict
expected failure: the suite goes red the moment one starts to pass, and the
marker is then removed. How a Narration is kept, ended and cleaned up is in
test_narration_keeping.py; the fake and the helpers are in narration_harness.py.
"""

import itertools
import re
import sys
import threading
from pathlib import Path

import pytest
from asgi_client import Response
from conftest import wait_until
from narration_harness import (
    DAY,
    FAILING_SOURCE,
    HEADER,
    KOKORO,
    MID_SENTENCE_SOURCE,
    OTHER_SOURCE,
    SOURCE,
    VOICE,
    FakeSynthesizer,
    Machine,
    authored_pause,
    block_bytes,
    block_text,
    change_settings,
    engine,
    events,
    file_seconds,
    first_snapshot,
    has_audio,
    listed,
    listed_ids,
    narrate,
    run_to_done,
    snapshot,
    source_blocks,
    spoken_seconds,
    still_there,
    wav_seconds,
)

from readily_engine.chunking import Boundary, normalize
from readily_engine.server.narration_wire import (
    SOURCE_CHARACTER_LIMIT,
    Cursor,
    ExportResult,
    Ready,
)
from readily_engine.server.wire import ErrorCode, error_body


def test_the_fixture_sources_are_already_normalized() -> None:
    """Block offsets index the Source the Engine stores, which is the chunker's
    normalized one. A fixture that normalization would change would make every
    expectation read the wrong text."""
    for source in (SOURCE, OTHER_SOURCE, FAILING_SOURCE, MID_SENTENCE_SOURCE):
        assert normalize(source) == source


def test_the_source_makes_several_blocks_of_each_boundary() -> None:
    blocks = source_blocks(SOURCE)
    assert len(blocks) >= 4
    assert {block.boundary for block in blocks} >= {
        Boundary.SENTENCE,
        Boundary.PARAGRAPH,
    }


def test_the_mid_sentence_source_is_cut_mid_sentence_before_its_last_block() -> None:
    blocks = source_blocks(MID_SENTENCE_SOURCE)
    assert len(blocks) >= 3
    assert {block.boundary for block in blocks[:-1]} == {Boundary.MID_SENTENCE}


def test_narrating_follows_each_block_from_pending_through_making_to_ready(
    tmp_path: Path,
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        messages = run_to_done(eng, narration_id)

    first, *changes, last = messages
    assert first.event == "snapshot"
    assert last.event == "done"
    seen = {block.n: [block.state.kind] for block in first.data.blocks}
    for message in changes:
        assert message.event == "block"
        seen[message.data.n].append(message.data.state.kind)
    for states in seen.values():
        collapsed = [state for state, _ in itertools.groupby(states)]
        assert collapsed in (["pending", "making", "ready"], ["making", "ready"])
    assert first.data.narration.id == narration_id
    assert first.data.narration.model == KOKORO.id
    assert first.data.narration.cursor == Cursor(block=0, offset_sec=0)


def test_a_block_file_holds_the_speech_then_the_authored_pause(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        blocks = snapshot(eng, narration_id).blocks
        lasts = file_seconds(eng, SOURCE, blocks)
        for block, last in zip(blocks, lasts, strict=True):
            response = eng.http.get(f"/narrations/{narration_id}/blocks/{block.n}")
            assert response.status_code == 200
            assert response.headers["content-type"] == "audio/wav"
            speech = spoken_seconds(eng, SOURCE, block)
            assert float(response.headers[HEADER]) == pytest.approx(speech, abs=0.01)
            assert wav_seconds(response.content) == pytest.approx(last, abs=0.01)
            assert isinstance(block.state, Ready)
            assert block.state.speech_sec == pytest.approx(speech, abs=0.01)
            assert block.state.pause_sec == pytest.approx(last - speech, abs=0.01)


def test_a_block_cut_mid_sentence_has_no_pause(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng, MID_SENTENCE_SOURCE)
        run_to_done(eng, narration_id)
        blocks = snapshot(eng, narration_id).blocks
        assert blocks[0].boundary == Boundary.MID_SENTENCE
        for block in blocks[:-1]:
            speech = spoken_seconds(eng, MID_SENTENCE_SOURCE, block)
            assert isinstance(block.state, Ready)
            assert block.state.pause_sec == 0
            file = eng.http.get(f"/narrations/{narration_id}/blocks/{block.n}")
            assert wav_seconds(file.content) == pytest.approx(speech, abs=0.01)


@pytest.mark.parametrize("speed", [1.5, 2.0, 3.0])
def test_a_block_at_a_speed_is_shorter_and_its_header_gives_the_speech_length(
    tmp_path: Path, speed: float
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        block = snapshot(eng, narration_id).blocks[0]
        response = eng.http.get(
            f"/narrations/{narration_id}/blocks/0", params={"speed": speed}
        )
        speech_at_1x = spoken_seconds(eng, SOURCE, block)
    assert response.status_code == 200
    speech = speech_at_1x / speed
    pause = authored_pause(block.boundary, is_last=False) / speed
    assert float(response.headers[HEADER]) == pytest.approx(speech, abs=0.03)
    assert wav_seconds(response.content) == pytest.approx(speech + pause, abs=0.03)


@pytest.mark.parametrize("speed", ["1", "1.0"])
def test_speed_one_returns_the_stored_file_as_it_is(tmp_path: Path, speed: str) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        stored = block_bytes(eng, narration_id, 0)
        at_one = eng.http.get(
            f"/narrations/{narration_id}/blocks/0", params={"speed": speed}
        )
    assert at_one.content == stored


def test_a_block_that_is_not_ready_has_no_file(tmp_path: Path) -> None:
    allowed = threading.Semaphore(0)
    synthesizer = FakeSynthesizer(allowed=allowed)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            wait_until(synthesizer.started.is_set)
            for n in (0, 1):
                response = eng.http.get(f"/narrations/{narration_id}/blocks/{n}")
                assert response.status_code == 404
            allowed.release(10)
            list(stream)
        assert has_audio(eng, narration_id, 0)


def test_moving_the_cursor_is_kept_for_the_next_reader(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        moved = eng.http.patch(
            f"/narrations/{narration_id}/cursor", json={"block": 2, "offsetSec": 1.25}
        )
        assert moved.status_code == 204
        cursor = snapshot(eng, narration_id).narration.cursor
        assert cursor == Cursor(block=2, offset_sec=1.25)


def refused_narrate(tmp_path: Path, body: dict[str, str], machine: Machine) -> Response:
    """POST a Narration that should be refused, and check nothing was made."""
    synthesizer = FakeSynthesizer()
    with engine(tmp_path, synthesizer, machine=machine) as eng:
        response = eng.http.post("/narrations", json=body)
        assert not synthesizer.texts
        return response


@pytest.mark.parametrize(
    ("machine", "code"),
    [
        (Machine(installed=False), ErrorCode.MODEL_NOT_INSTALLED),
        (Machine(backends=frozenset()), ErrorCode.MODEL_UNSUPPORTED),
        # Unsupported is asked before the disk, as on main.
        (Machine(installed=False, backends=frozenset()), ErrorCode.MODEL_UNSUPPORTED),
    ],
)
def test_a_model_this_machine_cannot_narrate_with_is_refused_as_main_does(
    tmp_path: Path, machine: Machine, code: ErrorCode
) -> None:
    body = {"source": SOURCE, "model": KOKORO.id, "voice": VOICE}
    refused = refused_narrate(tmp_path, body, machine)
    assert refused.status_code == 409
    assert refused.json() == error_body(code)


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (
            {
                "source": SOURCE,
                "model": "no-such:model",
                "voice": VOICE,
            },
            404,
        ),
        (
            {"source": SOURCE, "model": KOKORO.id, "voice": "x"},
            422,
        ),
    ],
)
def test_an_unknown_model_or_voice_is_refused_before_the_disk_is_asked(
    tmp_path: Path, body: dict[str, str], status: int
) -> None:
    refused = refused_narrate(
        tmp_path, body, Machine(installed=False, backends=frozenset())
    )
    assert refused.status_code == status


@pytest.mark.parametrize(
    ("length", "status", "code"),
    [
        (SOURCE_CHARACTER_LIMIT, 409, ErrorCode.MODEL_NOT_INSTALLED),
        (SOURCE_CHARACTER_LIMIT + 1, 422, ErrorCode.INVALID_REQUEST),
    ],
)
def test_a_source_longer_than_the_window_allows_is_refused(
    tmp_path: Path, length: int, status: int, code: ErrorCode
) -> None:
    """The window counts code points, so a Source of clefs (two UTF-16 units
    each) at the limit must pass. A machine without the model answers before
    the Source is cut, so reaching that refusal shows the length was taken."""
    body = {"source": "\U0001d11e" * length, "model": KOKORO.id, "voice": VOICE}
    refused = refused_narrate(tmp_path, body, Machine(installed=False))
    assert refused.status_code == status
    assert refused.json() == error_body(code)


def test_the_window_refuses_a_source_at_the_engines_limit() -> None:
    """The window refuses a long paste itself, so it keeps a copy of the
    number. The Engine's is the one that counts; this holds the copy to it."""
    estimate = (Path(__file__).parents[2] / "src/shell/estimate.ts").read_text()
    window = re.search(r"export const SOURCE_CHARACTER_LIMIT = ([\d_]+);", estimate)
    assert window is not None
    assert int(window[1]) == SOURCE_CHARACTER_LIMIT


@pytest.mark.parametrize(
    "cursor", [{"block": -1, "offsetSec": 0}, {"block": 0, "offsetSec": -0.5}]
)
def test_a_cursor_before_the_start_is_refused(
    tmp_path: Path, cursor: dict[str, float]
) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        refused = eng.http.patch(f"/narrations/{narration_id}/cursor", json=cursor)
        assert refused.status_code == 422
        assert snapshot(eng, narration_id).narration.cursor == Cursor(
            block=0, offset_sec=0
        )


def test_history_lists_only_narrations_that_got_audio(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        never_opened = narrate(eng)
        kept = narrate(eng)
        run_to_done(eng, kept)
        rows = listed(eng).narrations
    assert [row.id for row in rows] == [kept]
    assert never_opened not in [row.id for row in rows]
    assert rows[0].model == KOKORO.id
    assert rows[0].block_count == rows[0].ready_count > 0


def test_history_lists_the_most_recently_created_first(tmp_path: Path) -> None:
    """History is ordered as main orders it today: by when the Narration was
    made, newest first, however recently one was played."""
    with engine(tmp_path) as eng:
        older = narrate(eng)
        run_to_done(eng, older)
        eng.clock.now += DAY
        newer = narrate(eng)
        run_to_done(eng, newer)
        assert listed_ids(eng) == [newer, older]
        eng.clock.now += DAY
        moved = eng.http.patch(
            f"/narrations/{older}/cursor", json={"block": 1, "offsetSec": 0}
        )
        assert moved.status_code == 204
        rows = listed(eng).narrations
    assert [row.id for row in rows] == [newer, older]
    assert rows[1].played_at == eng.clock.now


def test_deleting_a_narration_removes_it_and_its_files(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        assert eng.http.delete(f"/narrations/{narration_id}").status_code == 204
        assert listed_ids(eng) == []
        assert eng.http.get(f"/narrations/{narration_id}/blocks/0").status_code == 404
        assert eng.http.get(f"/narrations/{narration_id}/events").status_code == 404
        assert eng.http.delete(f"/narrations/{narration_id}").status_code == 404


def test_the_stream_ends_after_done(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        with eng.http.stream(f"/narrations/{narration_id}/events") as (status, lines):
            assert status == 200
            names = [line for line in lines if line.startswith("event: ")]

    assert names[-1] == "event: done"


def test_deleting_the_open_narration_ends_its_stream(tmp_path: Path) -> None:
    allowed = threading.Semaphore(0)
    with engine(tmp_path, FakeSynthesizer(allowed=allowed)) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            assert eng.http.delete(f"/narrations/{narration_id}").status_code == 204
            allowed.release(10)
            list(stream)
        # The row goes once the Block in hand has finished, which can be after
        # the stream has ended.
        wait_until(lambda: not still_there(eng, narration_id), timeout=5)
        assert eng.http.get(f"/narrations/{narration_id}/events").status_code == 404


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/narrations/nope/events", None),
        ("GET", "/narrations/nope/blocks/0", None),
        ("PATCH", "/narrations/nope/cursor", {"block": 0, "offsetSec": 0}),
        ("DELETE", "/narrations/nope", None),
        ("POST", "/narrations/nope/export", {"format": "wav"}),
    ],
)
def test_a_narration_that_does_not_exist_is_not_found(
    tmp_path: Path, method: str, path: str, body: dict[str, object] | None
) -> None:
    with engine(tmp_path) as eng:
        assert eng.http.request(method, path, json=body).status_code == 404


def test_a_ready_block_carries_its_words_and_the_seconds_it_took_to_make(
    tmp_path: Path,
) -> None:
    with engine(tmp_path, FakeSynthesizer(delay=0.05)) as eng:
        narration_id = narrate(eng)
        messages = run_to_done(eng, narration_id)
        stored = snapshot(eng, narration_id).blocks
    sent = {
        message.data.n: message.data.state
        for message in messages
        if message.event == "block" and message.data.state.kind == "ready"
    }
    for block in stored:
        state = block.state
        assert isinstance(state, Ready)
        assert state.made_in_sec is not None
        assert 0.04 <= state.made_in_sec <= 2
        assert sent[block.n] == state
        assert state.words
        # The fake gives no word times, so they are spread by length.
        assert not any(word.measured for word in state.words)
        starts = [word.start for word in state.words]
        assert starts == sorted(starts)
        for word in state.words:
            assert block.start <= word.start < word.end <= block.end
            assert 0 <= word.start_sec <= word.end_sec <= state.speech_sec + 0.01


def test_a_saved_override_changes_the_pause_in_the_file(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        saved = change_settings(
            eng, {"overrides": {KOKORO.id: {VOICE: {"pause_sentence_ms": 1000}}}}
        )
        assert saved.status_code == 200
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        info = snapshot(eng, narration_id)
        block = info.blocks[0]
        assert block.boundary == Boundary.SENTENCE
        file = eng.http.get(f"/narrations/{narration_id}/blocks/0")
        speech = spoken_seconds(eng, SOURCE, block)
    assert info.narration.controls["pause_sentence_ms"] == 1000
    assert wav_seconds(file.content) == pytest.approx(speech + 1.0, abs=0.01)


def test_export_writes_every_block_as_one_wav(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        blocks = snapshot(eng, narration_id).blocks
        response = eng.http.post(
            f"/narrations/{narration_id}/export", json={"format": "wav"}
        )
        assert response.status_code == 200
        path = Path(ExportResult.model_validate(response.json()).path)
        assert path.parent == eng.export_folder
        expected = sum(file_seconds(eng, SOURCE, blocks))
        assert wav_seconds(path.read_bytes()) == pytest.approx(expected, abs=0.05)


def test_export_leaves_out_a_failed_block_with_its_pause(tmp_path: Path) -> None:
    source = "\n\n".join(["The quick fox.", "FAIL The brown fox.", "The agile fox."])
    with engine(tmp_path) as eng:
        narration_id = narrate(eng, source)
        run_to_done(eng, narration_id)
        blocks = snapshot(eng, narration_id).blocks
        assert [block.state.kind for block in blocks][-1] == "ready"
        failed = [block for block in blocks if block.state.kind == "failed"]
        assert len(failed) == 1
        response = eng.http.post(
            f"/narrations/{narration_id}/export", json={"format": "wav"}
        )
        assert response.status_code == 200
        lasts = file_seconds(eng, source, blocks)
        expected = sum(
            last
            for block, last in zip(blocks, lasts, strict=True)
            if block.state.kind == "ready"
        )
        path = Path(ExportResult.model_validate(response.json()).path)
        assert wav_seconds(path.read_bytes()) == pytest.approx(expected, abs=0.05)
        assert block_text(source, failed[0]).startswith("FAIL")


@pytest.mark.skipif(
    sys.platform != "darwin", reason="M4A comes from afconvert, which only macOS has"
)
def test_export_can_write_an_m4a(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        narration_id = narrate(eng)
        run_to_done(eng, narration_id)
        response = eng.http.post(
            f"/narrations/{narration_id}/export", json={"format": "m4a"}
        )
        assert response.status_code == 200
        path = Path(ExportResult.model_validate(response.json()).path)
        assert path.parent == eng.export_folder
        assert path.suffix == ".m4a"
        assert path.read_bytes()[4:8] == b"ftyp"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/narrations"),
        ("GET", "/narrations"),
        ("GET", "/narrations/x/events"),
        ("GET", "/narrations/x/blocks/0"),
        ("PATCH", "/narrations/x/cursor"),
        ("DELETE", "/narrations/x"),
        ("POST", "/narrations/x/export"),
    ],
)
def test_every_narration_route_needs_the_launch_token(
    tmp_path: Path, method: str, path: str
) -> None:
    with engine(tmp_path) as eng:
        response = eng.http.request(
            method, path, headers={"Authorization": "Bearer nope"}
        )
    assert response.status_code == 401


def test_the_webview_may_read_the_speech_length_header(tmp_path: Path) -> None:
    with engine(tmp_path) as eng:
        response = eng.http.get("/health", headers={"Origin": "tauri://localhost"})
    exposed = response.headers["access-control-expose-headers"].lower()
    assert HEADER.lower() in exposed
