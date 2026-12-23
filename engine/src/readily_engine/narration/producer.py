"""The one thread that makes Blocks, and the streams it reports to.

A Narration is made while a reader holds its event stream open. One thread
makes one Block at a time, never interrupts it, and never tries it twice.
After each Block it looks again: the first pending Block at or after the
listener's cursor, else the first pending before it, else it sends `done`.
The Engine works on the newest open Narration. Everything the streams and the
thread share is guarded by one lock, taken before the store's own.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from readily_engine.catalog import CatalogEntry, Manifest
from readily_engine.generation import Synthesizer, controls_for
from readily_engine.narration.blockfile import (
    BlockAudio,
    BlockPlace,
    block_path,
    prepare_block,
    write_block_file,
)
from readily_engine.narration.cleanup import delete_narration, empty_trash
from readily_engine.narration.settings import StoredControls
from readily_engine.narration.store import MadeBlock, NarrationStore, block_state
from readily_engine.server.narration_wire import (
    BlockChanged,
    BlockMessage,
    Done,
    DoneMessage,
    Making,
    Snapshot,
    SnapshotMessage,
    StreamMessage,
    Word,
)
from readily_engine.timings import place_timings

logger = logging.getLogger(__name__)

# Seconds the thread rests after something unexpected, so a broken store
# cannot make it spin.
_REST_SECONDS = 0.5


@runtime_checkable
class Unloads(Protocol):
    def unload(self) -> None: ...


@runtime_checkable
class Prewarms(Protocol):
    def prewarm(self) -> bool: ...


@dataclass(eq=False)
class OpenStream:
    """One reader's stream. Messages reach its queue through the reader's
    event loop, because the producer thread is not on it."""

    narration_id: str
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[StreamMessage | None]
    opened: int
    done_sent: bool = False

    def send(self, message: StreamMessage | None) -> None:
        # A closed loop means the reader is already gone.
        with suppress(RuntimeError):
            self.loop.call_soon_threadsafe(self.queue.put_nowait, message)


@dataclass(frozen=True)
class _Made:
    temporary: Path
    audio: BlockAudio
    made_in_sec: float
    words: tuple[Word, ...]


class Producer:
    """`files` holds the Block files. `clean_up` is given the Narrations with
    an open stream and returns the bytes it freed."""

    def __init__(  # noqa: PLR0913 -- the Producer's collaborators, each named at its one call site
        self,
        *,
        store: NarrationStore,
        files: Path,
        catalog: Manifest,
        synthesizers: Callable[[CatalogEntry], Synthesizer],
        clean_up: Callable[[frozenset[str]], int],
        controls: StoredControls,
    ) -> None:
        self._store = store
        self._controls = controls
        self._warm: CatalogEntry | None = None
        self._files = files
        self._catalog = catalog
        self._synthesizers = synthesizers
        self._clean_up = clean_up
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self._streams: list[OpenStream] = []
        self._opened = 0
        # The Block in hand, and whether its `making` has been sent. A snapshot
        # shows it as making only after that, so a model load still counts as
        # pending.
        self._making: tuple[str, int] | None = None
        self._making_sent = False
        # Narrations to remove once the Block in hand is finished.
        self._doomed: set[str] = set()
        self._made_since_clean_up = False
        # The Narration of the newest stream opened, which stays out of
        # clean-up after that stream ends at `done`: its reader may still be
        # listening to the file. Opening another Narration releases it.
        self._latest: str | None = None
        self._resident: tuple[str, Synthesizer] | None = None
        threading.Thread(
            target=self._run, name="narration-producer", daemon=True
        ).start()

    # The reader's stream, with its snapshot already queued first. `snapshot`
    # is given the Block in hand and returns None for an unknown Narration.
    # None back means there is no such Narration.
    def attach(
        self,
        narration_id: str,
        loop: asyncio.AbstractEventLoop,
        snapshot: Callable[[int | None], Snapshot | None],
    ) -> OpenStream | None:
        with self._lock:
            if narration_id in self._doomed:
                return None
            hand = self._making if self._making_sent else None
            first = snapshot(hand[1] if hand and hand[0] == narration_id else None)
            if first is None:
                return None
            self._opened += 1
            self._latest = narration_id
            stream = OpenStream(narration_id, loop, asyncio.Queue(), self._opened)
            stream.send(SnapshotMessage(data=first))
            self._streams.append(stream)
            if all(block.state.kind in ("ready", "failed") for block in first.blocks):
                self._finish(stream)
            self._wake.notify_all()
            return stream

    # The reader has gone. Its Narration goes with it when this was the last
    # stream and no Block was ever made for it.
    def detach(self, stream: OpenStream) -> None:
        self._leave(stream)
        self._clear_trash()

    # The locked half of `detach`.
    def _leave(self, stream: OpenStream) -> None:
        with self._lock:
            if stream not in self._streams:
                return
            self._streams.remove(stream)
            id_ = stream.narration_id
            if any(other.narration_id == id_ for other in self._streams):
                return
            narration = self._store.get(id_)
            if narration is None or narration.kept or id_ in self._doomed:
                return
            self._discard(id_)

    # Tell a reader there is nothing left to make, which ends its stream. A
    # stream opened on a Narration with nothing pending is finished at once,
    # so it never waits for the Block another Narration has in hand.
    def _finish(self, stream: OpenStream) -> None:
        stream.done_sent = True
        stream.send(DoneMessage(data=Done()))
        stream.send(None)

    # Delete what `to_trash` set aside on a thread of its own, so a caller on
    # the event loop does not wait on a folder of thousands of Block files.
    def _clear_trash(self) -> None:
        threading.Thread(target=empty_trash, args=(self._files,), daemon=True).start()

    # Remove a Narration and end its streams. False when there is none.
    def delete(self, narration_id: str) -> bool:
        with self._lock:
            if self.is_gone(narration_id):
                return False
            for stream in [s for s in self._streams if s.narration_id == narration_id]:
                self._streams.remove(stream)
                stream.send(None)
            self._discard(narration_id)
        self._clear_trash()
        return True

    # Whether the Narration is missing or being removed, so a lookup says 404.
    def is_gone(self, narration_id: str) -> bool:
        with self._lock:
            return narration_id in self._doomed or self._store.get(narration_id) is None

    def wake(self) -> None:
        with self._lock:
            self._wake.notify_all()

    # Run clean-up with new streams held off, so it cannot take a Narration
    # that is being opened.
    def sweep(self) -> int:
        with self._lock:
            freed = self._clean_up(self._protected())
        self._clear_trash()
        return freed

    # What clean-up must leave alone: Narrations with an open stream, the one
    # a Block is being made for, and the one the reader opened last.
    def _protected(self) -> frozenset[str]:
        ids = {s.narration_id for s in self._streams}
        if self._making is not None:
            ids.add(self._making[0])
        if self._latest is not None:
            ids.add(self._latest)
        return frozenset(ids)

    def _discard(self, narration_id: str) -> None:
        if self._making is not None and self._making[0] == narration_id:
            self._doomed.add(narration_id)
        else:
            self._remove(narration_id)

    def _remove(self, narration_id: str) -> None:
        delete_narration(self._store, self._files, narration_id)

    def _publish(self, narration_id: str, message: StreamMessage) -> None:
        for stream in self._streams:
            if stream.narration_id == narration_id:
                stream.send(message)

    # Load `entry` on the producer thread, so it is resident for the first
    # Block instead of that Block waiting on a cold model.
    def prewarm(self, entry: CatalogEntry) -> None:
        with self._wake:
            self._warm = entry
            self._wake.notify_all()

    def _run(self) -> None:
        while True:
            try:
                job = self._next_job()
                empty_trash(self._files)
                if job is None:
                    self._load_warm()
                    continue
                narration_id, n = job
                self._make(narration_id, n)
                empty_trash(self._files)
            except Exception:
                logger.exception("The narration producer hit an unexpected error")
                time.sleep(_REST_SECONDS)

    def _load_warm(self) -> None:
        with self._wake:
            entry, self._warm = self._warm, None
        if entry is None:
            return
        try:
            self._synthesizer(entry)
        except Exception:
            logger.exception("The Voice Model could not be loaded at start")

    # Wait for work, and take it, or None when there is a model to load first.
    # The Block in hand is set under the same lock that found it, so a delete
    # during its load still waits for it.
    def _next_job(self) -> tuple[str, int] | None:
        with self._wake:
            while True:
                if self._warm is not None:
                    return None
                job = self._pick()
                if job is not None:
                    self._making = job
                    self._making_sent = False
                    return job
                self._wake.wait()

    # The Block to make next, and `done` to every stream whose Narration has
    # nothing left, which ends that stream. The response must end: WebKitGTK
    # can hold the last bytes of an open response from the page for good.
    # Clean-up follows a finished Narration, once.
    def _pick(self) -> tuple[str, int] | None:
        job: tuple[str, int] | None = None
        finished = False
        for stream in sorted(self._streams, key=lambda s: s.opened, reverse=True):
            id_ = stream.narration_id
            narration = self._store.get(id_)
            if narration is None or id_ in self._doomed:
                continue
            pending = [b.n for b in self._store.outlines(id_) if b.state == "pending"]
            if pending:
                if job is None:
                    cursor = narration.cursor.block
                    job = (id_, next((n for n in pending if n >= cursor), pending[0]))
            elif not stream.done_sent:
                self._finish(stream)
                finished = True
        if finished and self._made_since_clean_up:
            self._made_since_clean_up = False
            self._clean_up(self._protected())
        return job

    def _make(self, narration_id: str, n: int) -> None:
        made: _Made | None = None
        failure = ""
        try:
            made = self._render(narration_id, n)
        except Exception as error:
            logger.exception("Block %d of Narration %s failed", n, narration_id)
            failure = f"This part could not be read aloud ({type(error).__name__})."
        with self._lock:
            self._making = None
            if narration_id in self._doomed:
                self._doomed.discard(narration_id)
                self._remove(narration_id)
                return
            if made is None:
                self._store.mark_failed(narration_id, n, failure)
            else:
                made.temporary.replace(block_path(self._files, narration_id, n))
                self._store.mark_ready(
                    narration_id,
                    n,
                    MadeBlock(
                        speech_frames=len(made.audio.speech),
                        pause_frames=made.audio.pause_frames,
                        sample_rate=made.audio.sample_rate,
                        made_in_sec=made.made_in_sec,
                        words=made.words,
                    ),
                )
                self._made_since_clean_up = True
            block = self._store.block(narration_id, n)
            if block is not None:
                self._publish(
                    narration_id,
                    BlockMessage(data=BlockChanged(n=n, state=block_state(block))),
                )

    # Synthesize one Block and write its file under a temporary name. Holds no
    # lock: the model can take seconds.
    def _render(self, narration_id: str, n: int) -> _Made:
        narration = self._store.get(narration_id)
        blocks = self._store.outlines(narration_id)
        if narration is None or n >= len(blocks):
            raise LookupError("the Block is gone")
        block = blocks[n]
        entry = self._catalog.find(narration.model)
        if entry is None:
            raise LookupError("the Voice Model is not in the Catalog")
        # A Narration made under an older Catalog may carry a control the
        # entry no longer takes; what is left composes as the reader's
        # saved dials do.
        effective = entry.compose(
            self._controls.admit(entry, narration.voice, narration.controls)
        )
        synthesizer = self._synthesizer(entry)
        if self._resident is None:
            # The model was not installed a moment ago. A download that has
            # finished since is loaded here, before the clock starts, not
            # inside `synthesize` where it would count as the Block's time.
            synthesizer = self._synthesizer(entry)
        # `making` means synthesis has started, so it follows any model load.
        with self._lock:
            self._making_sent = True
            self._publish(
                narration_id, BlockMessage(data=BlockChanged(n=n, state=Making()))
            )
        raw = narration.source[block.start : block.end]
        text = raw.strip()
        drawn_with = controls_for(
            effective.entry, narration.voice, text, seed=effective.seed
        )
        started = time.perf_counter()
        result = synthesizer.synthesize(text, narration.voice, drawn_with)
        made_in_sec = time.perf_counter() - started
        place = BlockPlace(
            policy=effective.entry.tunables.pause_policy,
            previous=blocks[n - 1].boundary if n else None,
            boundary=block.boundary,
            last=n == len(blocks) - 1,
        )
        audio = prepare_block(result.pcm, result.sample_rate, place)
        rate = audio.sample_rate
        words = tuple(
            Word(
                start=timing.source_start,
                end=timing.source_end,
                start_sec=timing.start_sec,
                end_sec=timing.end_sec,
                measured=timing.provenance != "estimated",
            )
            for timing in place_timings(
                result.timings,
                text=text,
                source_start=block.start + len(raw) - len(raw.lstrip()),
                trim_start_sec=audio.trim_start_frames / rate,
                duration_sec=len(audio.speech) / rate,
                timeline_start_sec=0.0,
            )
        )
        temporary = write_block_file(block_path(self._files, narration_id, n), audio)
        return _Made(temporary, audio, made_in_sec, words)

    # One model stays resident: switching to another unloads the last, then
    # warms the new one before it is timed. A synthesizer whose prewarm
    # returned False is not resident, so the next Block loads it again before
    # it is timed.
    def _synthesizer(self, entry: CatalogEntry) -> Synthesizer:
        if self._resident is not None and self._resident[0] == entry.id:
            return self._resident[1]
        if self._resident is not None and isinstance(self._resident[1], Unloads):
            self._resident[1].unload()
        self._resident = None
        synthesizer = self._synthesizers(entry)
        try:
            warmed = not isinstance(synthesizer, Prewarms) or synthesizer.prewarm()
        except Exception:
            # A load that died halfway may hold memory the next try would
            # double.
            if isinstance(synthesizer, Unloads):
                synthesizer.unload()
            raise
        if warmed:
            self._resident = (entry.id, synthesizer)
        return synthesizer
