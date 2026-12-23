"""The store's light read of a Narration's Blocks agrees with the full read."""

from datetime import UTC, datetime
from pathlib import Path

from readily_engine.chunking import Boundary
from readily_engine.narration.store import (
    MadeBlock,
    NarrationStore,
    NewBlock,
    NewNarration,
)
from readily_engine.server.narration_wire import Word


def test_outlines_match_the_blocks_in_every_state_without_reading_words(
    tmp_path: Path,
) -> None:
    store = NarrationStore(tmp_path / "narrations.db")
    store.create(
        NewNarration(
            id="a",
            now=datetime.now(UTC),
            source="x" * 30,
            model="kokoro",
            voice="af_heart",
            controls={},
        ),
        [NewBlock(i * 10, i * 10 + 10, Boundary.SENTENCE) for i in range(3)],
    )
    word = Word(start=0, end=5, start_sec=0.0, end_sec=0.3, measured=True)
    store.mark_ready("a", 0, MadeBlock(9600, 2400, 24000, 1.5, (word,)))
    store.mark_failed("a", 1, "no")

    full = store.blocks("a")
    assert full[0].words == (word,)
    assert [
        (b.n, b.start, b.end, b.boundary, b.state) for b in store.outlines("a")
    ] == [(b.n, b.start, b.end, b.boundary, b.state) for b in full]
    assert [
        (b.speech_frames, b.pause_frames, b.sample_rate) for b in store.outlines("a")
    ] == [(b.speech_frames, b.pause_frames, b.sample_rate) for b in full]
