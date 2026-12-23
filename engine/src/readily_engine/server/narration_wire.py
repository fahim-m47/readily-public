"""The wire shapes of the narration routes, defined once.

The Engine serves no OpenAPI route; `scripts/api-types.sh` renders these
models to the webview's TypeScript types offline. Every field is camelCase on
the wire and snake_case here.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field

from readily_engine.audio.encoding import ExportFormat
from readily_engine.catalog.controls import Overrides
from readily_engine.chunking import Boundary
from readily_engine.wire import Wire


class Word(Wire):
    """One word of a Block: its character range in the Source and its time
    range in 1x seconds from the Block's start. `measured` is false when the
    model gave no timing and the time was spread by length."""

    start: int
    end: int
    start_sec: float
    end_sec: float
    measured: bool


class Pending(Wire):
    kind: Literal["pending"] = "pending"


class Making(Wire):
    kind: Literal["making"] = "making"


class Ready(Wire):
    """A Block with a file. Lengths are 1x seconds; `made_in_sec` is the wall
    time synthesis took, without model loading. It is stored with the Block."""

    kind: Literal["ready"] = "ready"
    speech_sec: float
    pause_sec: float
    made_in_sec: float
    words: list[Word]


class Failed(Wire):
    kind: Literal["failed"] = "failed"
    message: str


type BlockState = Annotated[
    Pending | Making | Ready | Failed, Field(discriminator="kind")
]


class BlockInfo(Wire):
    n: int
    start: int
    end: int
    boundary: Boundary
    state: BlockState


class Cursor(Wire):
    """Where the listener is. The request that moves it has the same shape."""

    block: int = Field(ge=0)
    offset_sec: float = Field(ge=0, allow_inf_nan=False)


class NarrationInfo(Wire):
    id: str
    source: str
    model: str
    voice: str
    controls: Overrides
    created_at: datetime
    cursor: Cursor


class Snapshot(Wire):
    narration: NarrationInfo
    blocks: list[BlockInfo]


class BlockChanged(Wire):
    n: int
    state: BlockState


class Done(Wire):
    pass


class SnapshotMessage(Wire):
    event: Literal["snapshot"] = "snapshot"
    data: Snapshot


class BlockMessage(Wire):
    event: Literal["block"] = "block"
    data: BlockChanged


class DoneMessage(Wire):
    event: Literal["done"] = "done"
    data: Done


type StreamMessage = Annotated[
    SnapshotMessage | BlockMessage | DoneMessage, Field(discriminator="event")
]


# The longest Source one Narration takes, in code points (Python's `len`, as
# the window's `Array.from` counts). A longer one is refused before it is cut
# into Blocks. The window refuses it first with the same number,
# `SOURCE_CHARACTER_LIMIT` in src/shell/estimate.ts, which a test holds to this.
SOURCE_CHARACTER_LIMIT = 1_000_000


class NarrateRequest(Wire):
    """A Source and the Voice to narrate it with. The dials are not here: the
    Engine resolves them from the reader's saved overrides (`PATCH /settings`)
    and stores the result on the Narration."""

    source: str = Field(min_length=1, max_length=SOURCE_CHARACTER_LIMIT)
    model: str
    voice: str


class NarrationCreated(Wire):
    id: str


class NarrationSummary(Wire):
    """One History row: a kept Narration. `cursor` is how far the reader got.
    `ready_count` of `block_count` Blocks have audio now, and `failed_count`
    never will; the rest are pending. `duration_sec` is the length of the ready
    Blocks, so it is the whole Narration only when none is pending."""

    id: str
    source_preview: str
    model: str
    voice: str
    created_at: datetime
    played_at: datetime | None
    cursor: Cursor
    block_count: int
    ready_count: int
    failed_count: int
    duration_sec: float


class NarrationList(Wire):
    narrations: list[NarrationSummary]


class ExportNarrationRequest(Wire):
    format: ExportFormat


class ExportResult(Wire):
    path: str
