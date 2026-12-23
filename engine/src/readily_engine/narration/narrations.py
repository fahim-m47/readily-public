"""The narration service the new routes call: one Narration is a Source cut
into Blocks, one WAV file per Block, a cursor, and a kept flag.

A Narration is made while its event stream is open (see `producer`), kept once
its first Block is ready, and listed in History from then on.
"""

import asyncio
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from readily_engine.audio import FloatPcm
from readily_engine.audio.encoding import Encoder, ExportFormat, export_encoders
from readily_engine.catalog import CatalogEntry, Manifest
from readily_engine.chunking import chunk
from readily_engine.generation import Synthesizer
from readily_engine.narration.blockfile import block_path, read_block_pcm, stretch_block
from readily_engine.narration.cleanup import audio_bytes, clean_up, remove_leftovers
from readily_engine.narration.export import file_stem, publish_export
from readily_engine.narration.producer import Producer
from readily_engine.narration.settings import (
    SettingsStore,
    StoredControls,
    carry_old_settings,
)
from readily_engine.narration.store import (
    NarrationStore,
    NewBlock,
    NewNarration,
    StoredNarration,
    block_state,
)
from readily_engine.server.narration_wire import (
    BlockInfo,
    Cursor,
    NarrateRequest,
    NarrationInfo,
    NarrationList,
    NarrationSummary,
    Snapshot,
    StreamMessage,
)

# The new store, beside the old `readily.db`, which has another schema and is
# left untouched until Milestone C. Its settings, and only those, are copied
# into the new store when it is first made.
STORE_FILE = "narrations.db"
OLD_STORE_FILE = "readily.db"
# Block files live at `<home>/narrations/<id>/<n>.wav`.
FILES_FOLDER = "narrations"
_PREVIEW_CHARACTERS = 120


class NarrationNotFound(Exception):
    """No Narration has this id."""


class BlockHasNoAudio(Exception):
    """The Block is pending, being made, or failed, so it has no file."""


class UnknownModel(Exception):
    """The request names a Voice Model the Catalog does not have."""


class NarrationNotReady(Exception):
    """A Block is still to be made, so there is not yet a whole to export."""


class InvalidNarration(Exception):
    """The request names a Voice the Model lacks, or a Source with no speech."""


@dataclass(frozen=True)
class BlockAudio:
    """A Block file at a speed: WAV bytes, and the seconds of speech in them
    before the pause, which the response carries as X-Readily-Speech-Seconds."""

    wav: bytes
    speech_sec: float


class Narrations:
    """`home` holds the database and the Block files. `synthesizers` gives the
    Synthesizer for a Catalog entry, `export_folder` is where Export writes,
    and `clock` is read for every created and played time, so a test can age
    a Narration."""

    def __init__(
        self,
        *,
        home: Path,
        catalog: Manifest,
        synthesizers: Callable[[CatalogEntry], Synthesizer],
        export_folder: Path,
        clock: Callable[[], datetime],
    ) -> None:
        self.home = home
        self.files = home / FILES_FOLDER
        self.catalog = catalog
        self.export_folder = export_folder
        self.clock = clock
        self.store = NarrationStore(
            home / STORE_FILE,
            on_create=lambda db: carry_old_settings(db, home / OLD_STORE_FILE, catalog),
        )
        controls = StoredControls()
        self.settings = SettingsStore(
            self.store.read,
            self.store.write,
            lambda: audio_bytes(self.files),
            self._sweep,
            controls,
        )
        self.producer = Producer(
            store=self.store,
            files=self.files,
            catalog=catalog,
            synthesizers=synthesizers,
            clean_up=self._clean_up,
            controls=controls,
        )
        remove_leftovers(self.store, self.files)
        # A Narration that never got a Block was left by an Engine that quit.
        for narration_id in self.store.unkept():
            self.store.delete(narration_id)
            shutil.rmtree(self.files / narration_id, ignore_errors=True)
        self._sweep()

    def _sweep(self) -> int:
        return self.producer.sweep()

    def _clean_up(self, open_ids: frozenset[str]) -> int:
        return clean_up(self.store, self.settings, self.files, open_ids, self.clock())

    def prewarm(self, entry: CatalogEntry) -> None:
        """Load `entry` on the producer thread now, so the first request does
        not wait on a cold model."""
        self.producer.prewarm(entry)

    async def create(self, request: NarrateRequest) -> str:
        """Store the Narration and return its id. Generation starts when the
        first reader opens its events."""
        entry = self.catalog.resolve(request.model)
        if entry is None:
            raise UnknownModel
        if not any(voice.id == request.voice for voice in entry.voices):
            raise InvalidNarration
        # Chunking and the store's writes take about two seconds a megabyte of
        # text, which must not hold up every other request.
        return await asyncio.to_thread(self._create, request, entry)

    def _create(self, request: NarrateRequest, entry: CatalogEntry) -> str:
        effective = self.settings.effective_controls(entry, request.voice)
        chunked = chunk(request.source, effective.entry.tunables)
        if not chunked.blocks:
            raise InvalidNarration
        narration_id = uuid.uuid4().hex
        self.store.create(
            NewNarration(
                id=narration_id,
                now=self.clock(),
                source=chunked.source,
                model=entry.id,
                voice=request.voice,
                controls=effective.values,
            ),
            [NewBlock(b.start, b.end, b.boundary) for b in chunked.blocks],
        )
        return narration_id

    async def open_events(self, narration_id: str) -> AsyncIterator[StreamMessage]:
        """The snapshot, then one message per Block change, then done, which
        ends it. Closing the iterator stops generation after the Block in hand."""
        if self.producer.is_gone(narration_id):
            raise NarrationNotFound
        return self._messages(narration_id)

    # The stream attaches on the first read, inside the try that detaches it,
    # so a reader that closes it unread leaves nothing attached for the
    # producer to keep making Blocks for.
    async def _messages(self, narration_id: str) -> AsyncIterator[StreamMessage]:
        stream = self.producer.attach(
            narration_id,
            asyncio.get_running_loop(),
            lambda making: self._snapshot(narration_id, making),
        )
        if stream is None:
            return
        try:
            while (message := await stream.queue.get()) is not None:
                yield message
        finally:
            self.producer.detach(stream)

    def _snapshot(self, narration_id: str, making: int | None) -> Snapshot | None:
        narration = self.store.get(narration_id)
        if narration is None:
            return None
        return Snapshot(
            narration=NarrationInfo(
                id=narration.id,
                source=narration.source,
                model=narration.model,
                voice=narration.voice,
                controls=narration.controls,
                created_at=narration.created_at,
                cursor=narration.cursor,
            ),
            blocks=[
                BlockInfo(
                    n=block.n,
                    start=block.start,
                    end=block.end,
                    boundary=block.boundary,
                    state=block_state(block, making=block.n == making),
                )
                for block in self.store.blocks(narration_id)
            ],
        )

    async def block_audio(self, narration_id: str, n: int, speed: float) -> BlockAudio:
        """Block `n` stretched to `speed`; nothing stretched is stored."""
        if self.producer.is_gone(narration_id):
            raise NarrationNotFound
        block = self.store.block(narration_id, n)
        if block is None or block.state != "ready":
            raise BlockHasNoAudio
        path = block_path(self.files, narration_id, n)
        try:
            contents = await asyncio.to_thread(path.read_bytes)
        except OSError:
            raise BlockHasNoAudio from None
        if speed == 1:
            return BlockAudio(contents, block.speech_frames / block.sample_rate)
        stretched = await asyncio.to_thread(
            stretch_block, contents, speech_frames=block.speech_frames, speed=speed
        )
        return BlockAudio(stretched.wav, stretched.speech_sec)

    async def move_cursor(self, narration_id: str, cursor: Cursor) -> None:
        """Save the cursor and set the played time. The Block must exist, and
        a ready one has no position past its own end."""
        if self.producer.is_gone(narration_id):
            raise NarrationNotFound
        block = self.store.block(narration_id, cursor.block)
        if block is None:
            raise InvalidNarration
        if block.state == "ready" and cursor.offset_sec > (
            (block.speech_frames + block.pause_frames) / block.sample_rate
        ):
            raise InvalidNarration
        if not self.store.set_cursor(narration_id, cursor, self.clock()):
            raise NarrationNotFound
        self.producer.wake()

    async def history(self) -> NarrationList:
        """The kept Narrations, newest made first."""
        return NarrationList(
            narrations=[
                self._summary(narration)
                for narration in self.store.all()
                if not self.producer.is_gone(narration.id)
            ]
        )

    def _summary(self, narration: StoredNarration) -> NarrationSummary:
        blocks = self.store.outlines(narration.id)
        ready = [block for block in blocks if block.state == "ready"]
        return NarrationSummary(
            id=narration.id,
            source_preview=" ".join(narration.source.split())[:_PREVIEW_CHARACTERS],
            model=narration.model,
            voice=narration.voice,
            created_at=narration.created_at,
            played_at=narration.played_at,
            cursor=narration.cursor,
            block_count=len(blocks),
            ready_count=len(ready),
            failed_count=sum(block.state == "failed" for block in blocks),
            duration_sec=sum(
                (block.speech_frames + block.pause_frames) / block.sample_rate
                for block in ready
            ),
        )

    async def delete(self, narration_id: str) -> None:
        """Remove the Narration and its files; end its stream if open."""
        if not self.producer.delete(narration_id):
            raise NarrationNotFound

    async def export(self, narration_id: str, fmt: ExportFormat) -> Path:
        """Write the whole Narration to `export_folder`; return the file."""
        narration = self.store.get(narration_id)
        if narration is None or self.producer.is_gone(narration_id):
            raise NarrationNotFound
        if fmt not in (encoders := export_encoders()):
            raise InvalidNarration
        return await asyncio.to_thread(
            self._write_export, narration, encoders[fmt], fmt
        )

    def _write_export(
        self, narration: StoredNarration, encoder: Encoder, fmt: ExportFormat
    ) -> Path:
        blocks = self.store.outlines(narration.id)
        if any(block.state == "pending" for block in blocks):
            raise NarrationNotReady
        pieces: list[FloatPcm] = []
        rate = 0
        for block in blocks:
            if block.state != "ready":
                continue
            pcm, rate = read_block_pcm(
                block_path(self.files, narration.id, block.n).read_bytes()
            )
            pieces.append(pcm)
        if not pieces:
            raise InvalidNarration
        self.export_folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".readily-export-", suffix=".nosync", dir=self.export_folder
        ) as staging:
            temporary = Path(staging) / f"export.{fmt}"
            encoder(np.concatenate(pieces), rate, temporary)
            return publish_export(
                temporary, self.export_folder, file_stem(narration.source), fmt
            )
