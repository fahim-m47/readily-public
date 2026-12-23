"""What the producer tells a reader and when it loads the model, through the
real ASGI app and the Narrations service.

The fake model's load takes a known time, so a case can tell whether a message
came before or after it.
"""

import asyncio
import time
from pathlib import Path

from narration_harness import (
    KOKORO,
    MANIFEST,
    SOURCE,
    VOICE,
    Clock,
    FakeSynthesizer,
    engine,
    events,
    first_snapshot,
    holds_for,
    kinds,
    narrate,
    run_to_done,
)

from readily_engine.generation import Draw, controls_for
from readily_engine.loading import LazySynthesizer
from readily_engine.narration.narrations import Narrations
from readily_engine.server.narration_wire import NarrateRequest, NarrationCreated


def test_making_is_sent_after_the_model_has_loaded(tmp_path: Path) -> None:
    """A player counts head start from `making`, so a cold load must not be
    counted as time the Engine spent on the Block."""
    synthesizer = FakeSynthesizer(load_seconds=0.3)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            loaded_at_making = None
            for message in stream:
                if message.event == "block" and message.data.state.kind == "making":
                    loaded_at_making = synthesizer.loaded.is_set()
                    break
    assert loaded_at_making is True


def test_the_producer_thread_loads_the_default_model_before_any_request(
    tmp_path: Path,
) -> None:
    """The load happens off the request path, once, and the first Block reuses
    it instead of loading a second copy."""
    synthesizer = FakeSynthesizer()
    with engine(tmp_path, synthesizer, prewarm=KOKORO) as eng:
        assert synthesizer.loaded.wait(2)
        assert synthesizer.loaded_on == ["narration-producer"]
        narration_id = narrate(eng)
        with events(eng, narration_id) as stream:
            first_snapshot(stream)
            for message in stream:
                if message.event == "block" and message.data.state.kind == "ready":
                    break
    assert synthesizer.loaded_on == ["narration-producer"]


def test_a_stream_closed_before_it_is_read_leaves_nothing_making_blocks(
    tmp_path: Path,
) -> None:
    """The response can be dropped before it starts reading the stream; the
    producer must not go on making Blocks for a reader who is gone."""
    synthesizer = FakeSynthesizer()
    narrations = Narrations(
        home=tmp_path / "home",
        catalog=MANIFEST,
        synthesizers=lambda _entry: synthesizer,
        export_folder=tmp_path / "exports",
        clock=Clock(),
    )

    async def open_and_drop() -> None:
        created = await narrations.create(
            NarrateRequest(source=SOURCE, model=KOKORO.id, voice=VOICE)
        )
        messages = await narrations.open_events(created)
        await messages.aclose()  # pyright: ignore[reportAttributeAccessIssue] -- an async generator at runtime

    asyncio.run(open_and_drop())
    holds_for(lambda: not synthesizer.texts, seconds=0.5)


def test_every_block_is_made_in_the_voice_the_reader_chose(tmp_path: Path) -> None:
    chosen = KOKORO.voices[1].id
    assert chosen != VOICE
    with engine(tmp_path) as eng:
        response = eng.http.post(
            "/narrations",
            json={
                "source": SOURCE,
                "model": KOKORO.id,
                "voice": chosen,
            },
        )
        run_to_done(eng, NarrationCreated.model_validate(response.json()).id)

    assert eng.synthesizer.voices == [chosen] * len(eng.synthesizer.texts) != []


class _DownloadedLater:
    """A model loader that finds nothing installed until the reader downloads
    the model, and records when each load finished."""

    def __init__(self, load_seconds: float) -> None:
        self.load_seconds = load_seconds
        self.installed = False
        self.finished_at: float | None = None

    def __call__(self, _directory: Path) -> FakeSynthesizer:
        time.sleep(self.load_seconds)
        self.finished_at = time.monotonic()
        return FakeSynthesizer()


def test_a_model_downloaded_after_start_loads_before_making_and_is_not_timed(
    tmp_path: Path,
) -> None:
    """The start-up load finds the default model missing. Once the reader has
    downloaded it, the first Block loads it, then sends `making`, and its
    `made_in_sec` leaves the load out."""
    loader = _DownloadedLater(load_seconds=0.6)
    lazy = LazySynthesizer(
        tmp_path / "model",
        loader,
        Draw("Warm up.", VOICE, controls_for(KOKORO, VOICE, "Warm up.", seed=0)),
        lambda: loader.installed,
        model_id=KOKORO.id,
        voices=frozenset({VOICE}),
    )
    narrations = Narrations(
        home=tmp_path / "home",
        catalog=MANIFEST,
        synthesizers=lambda _entry: lazy,
        export_folder=tmp_path / "exports",
        clock=Clock(),
    )
    narrations.prewarm(KOKORO)
    time.sleep(0.3)
    loader.installed = True

    async def first_block() -> tuple[float, float, float]:
        created = await narrations.create(
            NarrateRequest(source=SOURCE, model=KOKORO.id, voice=VOICE)
        )
        messages = await narrations.open_events(created)
        making_at = ready_made_in = None
        async for message in messages:
            if message.event != "block":
                continue
            if message.data.state.kind == "making":
                making_at = time.monotonic()
            elif message.data.state.kind == "ready":
                ready_made_in = message.data.state.made_in_sec
                break
        await messages.aclose()  # pyright: ignore[reportAttributeAccessIssue] -- an async generator at runtime
        assert making_at is not None and ready_made_in is not None
        assert loader.finished_at is not None
        return making_at, loader.finished_at, ready_made_in

    making_at, load_finished_at, made_in_sec = asyncio.run(first_block())
    assert making_at >= load_finished_at
    assert made_in_sec < 0.3


def test_a_stream_opened_during_a_model_load_sees_the_block_as_pending(
    tmp_path: Path,
) -> None:
    """A player starts its head-start clock from a Block shown as `making`, so
    during a load the snapshot must still show it pending."""
    synthesizer = FakeSynthesizer(load_seconds=0.6)
    with engine(tmp_path, synthesizer) as eng:
        narration_id = narrate(eng)
        with events(eng, narration_id) as first:
            first_snapshot(first)
            assert holds_for_load_started(synthesizer)
            with events(eng, narration_id) as stream:
                snapshot_kinds = kinds(first_snapshot(stream).blocks)
                loaded_at_snapshot = synthesizer.loaded.is_set()
                seen = []
                for message in stream:
                    if message.event == "block" and message.data.n == 0:
                        seen.append(message.data.state.kind)
                        if message.data.state.kind == "ready":
                            break
    assert not loaded_at_snapshot
    assert snapshot_kinds[0] == "pending"
    assert seen == ["making", "ready"]


def holds_for_load_started(synthesizer: FakeSynthesizer) -> bool:
    deadline = time.monotonic() + 2
    while not synthesizer.loaded_on and time.monotonic() < deadline:
        time.sleep(0.01)
    return bool(synthesizer.loaded_on)
