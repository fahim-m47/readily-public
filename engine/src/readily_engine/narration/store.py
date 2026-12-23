"""The new SQLite store: Narrations, their Blocks and the settings row.

Block audio lives in files beside this database, never in it, so a row says
what a file holds and the file can be dropped by clean-up without losing the
Narration. `making` is never stored: a crash cannot leave a Block stuck in it.
"""

import sqlite3
import threading
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import TypeAdapter

from readily_engine.catalog.controls import Overrides
from readily_engine.chunking import Boundary
from readily_engine.server.narration_wire import (
    BlockState,
    Cursor,
    Failed,
    Making,
    Pending,
    Ready,
    Word,
)

SCHEMA_VERSION = 1

_SCHEMA = (
    """
    CREATE TABLE narrations (
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        played_at TEXT NOT NULL,
        kept INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL,
        model TEXT NOT NULL,
        voice TEXT NOT NULL,
        controls TEXT NOT NULL,
        cursor_block INTEGER NOT NULL DEFAULT 0,
        cursor_offset_sec REAL NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX narration_recency ON narrations(created_at DESC, id DESC)",
    """
    CREATE TABLE blocks (
        narration_id TEXT NOT NULL REFERENCES narrations(id) ON DELETE CASCADE,
        n INTEGER NOT NULL,
        start_char INTEGER NOT NULL,
        end_char INTEGER NOT NULL,
        boundary TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('pending', 'ready', 'failed')),
        speech_frames INTEGER,
        pause_frames INTEGER,
        sample_rate INTEGER,
        made_in_sec REAL,
        words TEXT,
        error TEXT,
        PRIMARY KEY (narration_id, n)
    )
    """,
    """
    CREATE TABLE settings (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        model TEXT,
        voice TEXT,
        speed REAL NOT NULL,
        overrides TEXT NOT NULL,
        keep_audio_days INTEGER CHECK (keep_audio_days >= 0),
        audio_budget_bytes INTEGER NOT NULL CHECK (audio_budget_bytes > 0)
    )
    """,
    "INSERT INTO settings VALUES (1, NULL, NULL, 1.0, '{}', NULL, 5368709120)",
)

_CONTROLS: TypeAdapter[Overrides] = TypeAdapter(Overrides)
_WORDS: TypeAdapter[list[Word]] = TypeAdapter(list[Word])


@dataclass(frozen=True)
class StoredNarration:
    id: str
    created_at: datetime
    played_at: datetime
    kept: bool
    source: str
    model: str
    voice: str
    controls: Overrides
    cursor: Cursor


@dataclass(frozen=True)
class NewNarration:
    id: str
    now: datetime
    source: str
    model: str
    voice: str
    controls: Overrides


@dataclass(frozen=True)
class MadeBlock:
    """What a written Block file holds, recorded when the Block is ready."""

    speech_frames: int
    pause_frames: int
    sample_rate: int
    made_in_sec: float
    words: tuple[Word, ...]


@dataclass(frozen=True)
class NewBlock:
    start: int
    end: int
    boundary: Boundary


@dataclass(frozen=True)
class StoredBlock:
    """One Block row. Frames, rate and words are set only when it is ready,
    the error only when it failed."""

    n: int
    start: int
    end: int
    boundary: Boundary
    state: Literal["pending", "ready", "failed"]
    speech_frames: int
    pause_frames: int
    sample_rate: int
    made_in_sec: float
    words: tuple[Word, ...]
    error: str


@dataclass(frozen=True)
class BlockOutline:
    """A Block row without its words, error and time to make: what the callers
    that only count, order or pick Blocks read, so they do not parse a long
    Narration's words. Frames and rate are zero until it is ready."""

    n: int
    start: int
    end: int
    boundary: Boundary
    state: Literal["pending", "ready", "failed"]
    speech_frames: int
    pause_frames: int
    sample_rate: int


@dataclass(frozen=True)
class PlayedAudio:
    """A Narration's ready Blocks and when it was last played, for clean-up."""

    id: str
    played_at: datetime
    ready: tuple[int, ...]


class StorageUnavailable(RuntimeError):
    """The Narration database could not be used right now."""


@contextmanager
def _unavailable() -> Generator[None]:
    try:
        yield
    except sqlite3.OperationalError as error:
        raise StorageUnavailable(str(error)) from error


class NarrationStore:
    """One connection shared by the event loop and the producer thread, each
    taking the lock for as long as it uses it."""

    def __init__(
        self,
        path: Path,
        on_create: Callable[[sqlite3.Connection], None] | None = None,
    ) -> None:
        """`on_create` runs once, in the transaction that makes the schema, so
        a store made earlier is never touched by it."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(
            path, check_same_thread=False, isolation_level=None, timeout=10
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.RLock()
        with self.write() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                for statement in _SCHEMA:
                    db.execute(statement)
                if on_create is not None:
                    on_create(db)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # SQLite refusing the database (locked, missing table, unreadable) is the
    # store being unavailable, which a route answers as 503, not a bug.
    @contextmanager
    def read(self) -> Generator[sqlite3.Connection]:
        with self._lock, _unavailable():
            yield self._connection

    @contextmanager
    def write(self) -> Generator[sqlite3.Connection]:
        with self._lock, _unavailable():
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                yield self._connection
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            self._connection.execute("COMMIT")

    def create(self, narration: NewNarration, blocks: Sequence[NewBlock]) -> None:
        with self.write() as db:
            db.execute(
                "INSERT INTO narrations(id, created_at, played_at, source, model, "
                "voice, controls) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    narration.id,
                    narration.now.isoformat(),
                    narration.now.isoformat(),
                    narration.source,
                    narration.model,
                    narration.voice,
                    _CONTROLS.dump_json(narration.controls).decode(),
                ),
            )
            db.executemany(
                "INSERT INTO blocks(narration_id, n, start_char, end_char, "
                "boundary, state) VALUES (?, ?, ?, ?, ?, 'pending')",
                [
                    (narration.id, n, block.start, block.end, block.boundary.value)
                    for n, block in enumerate(blocks)
                ],
            )

    def get(self, narration_id: str) -> StoredNarration | None:
        with self.read() as db:
            row = db.execute(
                "SELECT * FROM narrations WHERE id = ?", (narration_id,)
            ).fetchone()
        return None if row is None else _narration(row)

    def all(self) -> list[StoredNarration]:
        """Every kept Narration, newest made first, as main orders History."""
        with self.read() as db:
            rows = db.execute(
                "SELECT * FROM narrations WHERE kept = 1 "
                "ORDER BY created_at DESC, id DESC"
            ).fetchall()
        return [_narration(row) for row in rows]

    def blocks(self, narration_id: str) -> list[StoredBlock]:
        with self.read() as db:
            rows = db.execute(
                "SELECT * FROM blocks WHERE narration_id = ? ORDER BY n",
                (narration_id,),
            ).fetchall()
        return [_block(row) for row in rows]

    def outlines(self, narration_id: str) -> list[BlockOutline]:
        """Every Block of the Narration in order, without its words."""
        with self.read() as db:
            rows = db.execute(
                "SELECT n, start_char, end_char, boundary, state, speech_frames, "
                "pause_frames, sample_rate FROM blocks "
                "WHERE narration_id = ? ORDER BY n",
                (narration_id,),
            ).fetchall()
        return [
            BlockOutline(
                n=row["n"],
                start=row["start_char"],
                end=row["end_char"],
                boundary=Boundary(row["boundary"]),
                state=row["state"],
                speech_frames=row["speech_frames"] or 0,
                pause_frames=row["pause_frames"] or 0,
                sample_rate=row["sample_rate"] or 0,
            )
            for row in rows
        ]

    def block(self, narration_id: str, n: int) -> StoredBlock | None:
        with self.read() as db:
            row = db.execute(
                "SELECT * FROM blocks WHERE narration_id = ? AND n = ?",
                (narration_id, n),
            ).fetchone()
        return None if row is None else _block(row)

    def mark_ready(self, narration_id: str, n: int, made: MadeBlock) -> None:
        """Record a written file, and keep the Narration for good."""
        with self.write() as db:
            db.execute(
                "UPDATE blocks SET state = 'ready', speech_frames = ?, "
                "pause_frames = ?, sample_rate = ?, made_in_sec = ?, words = ?, "
                "error = NULL WHERE narration_id = ? AND n = ?",
                (
                    made.speech_frames,
                    made.pause_frames,
                    made.sample_rate,
                    made.made_in_sec,
                    _WORDS.dump_json(list(made.words), by_alias=True).decode(),
                    narration_id,
                    n,
                ),
            )
            db.execute("UPDATE narrations SET kept = 1 WHERE id = ?", (narration_id,))

    def mark_failed(self, narration_id: str, n: int, message: str) -> None:
        with self.write() as db:
            db.execute(
                "UPDATE blocks SET state = 'failed', error = ? "
                "WHERE narration_id = ? AND n = ?",
                (message, narration_id, n),
            )

    def set_cursor(self, narration_id: str, cursor: Cursor, now: datetime) -> bool:
        with self.write() as db:
            moved = db.execute(
                "UPDATE narrations SET cursor_block = ?, cursor_offset_sec = ?, "
                "played_at = ? WHERE id = ?",
                (cursor.block, cursor.offset_sec, now.isoformat(), narration_id),
            )
        return moved.rowcount > 0

    def delete(self, narration_id: str) -> bool:
        with self.write() as db:
            deleted = db.execute("DELETE FROM narrations WHERE id = ?", (narration_id,))
        return deleted.rowcount > 0

    def unkept(self) -> list[str]:
        """Narrations that never got a Block, left by an Engine that quit."""
        with self.read() as db:
            rows = db.execute("SELECT id FROM narrations WHERE kept = 0").fetchall()
        return [row["id"] for row in rows]

    def played_audio(self) -> list[PlayedAudio]:
        with self.read() as db:
            rows = db.execute(
                "SELECT narrations.id, played_at, "
                "group_concat(CASE WHEN state = 'ready' THEN n END) AS ready "
                "FROM narrations JOIN blocks ON narration_id = narrations.id "
                "GROUP BY narrations.id"
            ).fetchall()
        return [
            PlayedAudio(
                id=row["id"],
                played_at=datetime.fromisoformat(row["played_at"]),
                ready=tuple(int(n) for n in (row["ready"] or "").split(",") if n),
            )
            for row in rows
        ]

    def drop_audio(self, narration_id: str) -> None:
        """Send every ready Block back to pending, keeping the Narration. A
        failed Block stays failed: there was never a file to lose."""
        with self.write() as db:
            db.execute(
                "UPDATE blocks SET state = 'pending', speech_frames = NULL, "
                "pause_frames = NULL, sample_rate = NULL, made_in_sec = NULL, "
                "words = NULL WHERE narration_id = ? AND state = 'ready'",
                (narration_id,),
            )


# What the wire says of a stored Block. `making` is told by the producer, which
# alone knows what is in hand, so it comes in as an argument.
def block_state(block: StoredBlock, *, making: bool = False) -> BlockState:
    if block.state == "ready":
        rate = block.sample_rate
        return Ready(
            speech_sec=block.speech_frames / rate,
            pause_sec=block.pause_frames / rate,
            made_in_sec=block.made_in_sec,
            words=list(block.words),
        )
    if block.state == "failed":
        return Failed(message=block.error)
    return Making() if making else Pending()


def _narration(row: sqlite3.Row) -> StoredNarration:
    return StoredNarration(
        id=row["id"],
        created_at=datetime.fromisoformat(row["created_at"]),
        played_at=datetime.fromisoformat(row["played_at"]),
        kept=bool(row["kept"]),
        source=row["source"],
        model=row["model"],
        voice=row["voice"],
        controls=_CONTROLS.validate_json(row["controls"]),
        cursor=Cursor(block=row["cursor_block"], offset_sec=row["cursor_offset_sec"]),
    )


def _block(row: sqlite3.Row) -> StoredBlock:
    return StoredBlock(
        n=row["n"],
        start=row["start_char"],
        end=row["end_char"],
        boundary=Boundary(row["boundary"]),
        state=row["state"],
        speech_frames=row["speech_frames"] or 0,
        pause_frames=row["pause_frames"] or 0,
        sample_rate=row["sample_rate"] or 0,
        made_in_sec=row["made_in_sec"] or 0.0,
        words=tuple(_WORDS.validate_json(row["words"] or "[]")),
        error=row["error"] or "",
    )
