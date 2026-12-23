"""Shared setup for the narration contract suites: a fake model, an in-process
Engine around it, and the helpers that read its wire.

The fake gives each character 10 ms of constant tone, so a Block's speech
length is the length of the text the Engine handed the model. Every expectation
is built from the texts the fake recorded and the Source's own Blocks, never
from the Engine's arithmetic. main sends `Source[start:end].strip()` to the
model, so texts are compared stripped.
"""

import json
import threading
import time
import wave
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import numpy as np
from asgi_client import AsgiClient, Response
from conftest import AUTH, TOKEN, revision
from pydantic import TypeAdapter

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.chunking import Boundary, chunk
from readily_engine.generation import Controls, GeneratedAudio
from readily_engine.loading.architecture import Backend
from readily_engine.loading.registry import architecture_named
from readily_engine.narration.narrations import Narrations
from readily_engine.server.app import create_app
from readily_engine.server.narration_wire import (
    BlockInfo,
    BlockMessage,
    DoneMessage,
    NarrationCreated,
    NarrationList,
    Snapshot,
    SnapshotMessage,
    StreamMessage,
)
from readily_engine.store import ModelStore

SAMPLE_RATE = 24_000
SECONDS_PER_CHARACTER = 0.01
# The test client lower-cases header names, as HTTP lets any client.
HEADER = "x-readily-speech-seconds"
MANIFEST = load_manifest()
KOKORO = MANIFEST.models[0]
VOICE = KOKORO.voices[0].id
DAY = timedelta(days=1)


def sentence(adjective: str) -> str:
    return f"The {adjective} fox jumps over the lazy dog while the cat sleeps. "


def paragraph(adjective: str) -> str:
    return (sentence(adjective) * 3).strip()


# Four paragraphs of three sentences, each worded differently so a Block's
# text says which Block it is. Only sentence and paragraph boundaries.
SOURCE = "\n\n".join(paragraph(word) for word in ("quick", "brown", "agile", "swift"))
OTHER_SOURCE = "\n\n".join(
    paragraph(word) for word in ("hasty", "clumsy", "sleepy", "tawny")
)
# One paragraph, with a FAIL in the middle one, that the fake model refuses.
FAILING_SOURCE = "\n\n".join(
    [paragraph("quick"), "FAIL " + paragraph("brown"), paragraph("agile")]
)
# No sentence ends within the first 150 characters, so Block 0 is cut
# mid-sentence, and so is Block 1.
MID_SENTENCE_SOURCE = (
    "one two three, four five six seven eight nine ten eleven twelve thirteen " * 8
).strip()


@dataclass
class FakeSynthesizer:
    """Constant tone, 10 ms per character, after `delay` seconds. A text
    containing FAIL raises, and with `fail_all` every call does. With
    `allowed` set, each call waits for a permit, so a test can stop the
    producer with one Block in hand. `texts`, `voices` and `controls` record every call
    when it starts.
    `prewarm` is the model load: it takes `load_seconds`, then sets `loaded`,
    and `loaded_on` names the thread each load ran on."""

    allowed: threading.Semaphore | None = None
    delay: float = 0.0
    fail_all: bool = False
    texts: list[str] = field(default_factory=list)
    voices: list[str] = field(default_factory=list)
    controls: list[Controls] = field(default_factory=list)
    started: threading.Event = field(default_factory=threading.Event)
    load_seconds: float = 0.0
    loaded: threading.Event = field(default_factory=threading.Event)
    loaded_on: list[str] = field(default_factory=list)

    def prewarm(self) -> bool:
        self.loaded_on.append(threading.current_thread().name)
        time.sleep(self.load_seconds)
        self.loaded.set()
        return True

    def synthesize(self, text: str, voice: str, controls: Controls) -> GeneratedAudio:
        self.texts.append(text)
        self.voices.append(voice)
        self.controls.append(controls)
        self.started.set()
        if self.allowed is not None and not self.allowed.acquire(timeout=5):
            raise AssertionError("the test never let this Block through")
        time.sleep(self.delay)
        if self.fail_all or "FAIL" in text:
            raise RuntimeError("the fake model fell over")
        frames = round(len(text) * SECONDS_PER_CHARACTER * SAMPLE_RATE)
        return GeneratedAudio(np.full(frames, 0.5, dtype=np.float32), SAMPLE_RATE)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2030, 1, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Engine:
    http: AsgiClient
    synthesizer: FakeSynthesizer
    clock: Clock
    export_folder: Path


@dataclass(frozen=True)
class Machine:
    """Whether the catalog's models are in the model store, and which Backends
    this machine has."""

    installed: bool = True
    backends: frozenset[Backend] = frozenset(
        {architecture_named(KOKORO.architecture).backend}
    )


@contextmanager
def engine(
    tmp_path: Path,
    synthesizer: FakeSynthesizer | None = None,
    clock: Clock | None = None,
    prewarm: CatalogEntry | None = None,
    machine: Machine | None = None,
) -> Generator[Engine]:
    """An Engine over `tmp_path/home`. Starting a second one over the same
    `tmp_path` is starting the Engine again on the same data folder; give it
    the same `clock` to carry the time on. `machine` is what the Engine
    can narrate with here; by default Kokoro is installed and runs."""
    synthesizer = synthesizer or FakeSynthesizer()
    clock = clock or Clock()
    export_folder = tmp_path / "exports"
    export_folder.mkdir(exist_ok=True)
    narrations = Narrations(
        home=tmp_path / "home",
        catalog=MANIFEST,
        synthesizers=lambda _entry: synthesizer,
        export_folder=export_folder,
        clock=clock,
    )
    if prewarm is not None:
        narrations.prewarm(prewarm)
    machine = machine or Machine()
    store = ModelStore(tmp_path / "models")
    if machine.installed:
        for artifact in MANIFEST.models:
            store.promoted_dir(artifact).mkdir(parents=True, exist_ok=True)
    app = create_app(
        token=TOKEN,
        narrations=narrations,
        store=store,
        catalog=MANIFEST,
        backends=machine.backends,
    )
    http = AsgiClient(app, AUTH)
    try:
        yield Engine(http, synthesizer, clock, export_folder)
    finally:
        http.close()


def narrate(eng: Engine, source: str = SOURCE) -> str:
    response = eng.http.post(
        "/narrations",
        json={"source": source, "model": KOKORO.id, "voice": VOICE},
    )
    assert response.is_success
    return NarrationCreated.model_validate(response.json()).id


_MESSAGE: TypeAdapter[SnapshotMessage | BlockMessage | DoneMessage] = TypeAdapter(
    StreamMessage
)


@contextmanager
def events(eng: Engine, narration_id: str) -> Generator[Iterator[StreamMessage]]:
    """The stream's messages, ending after `done` or when the server ends the
    stream."""

    def messages(lines: Iterator[str]) -> Iterator[StreamMessage]:
        name = ""
        for line in lines:
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
                yield _MESSAGE.validate_python({"event": name, "data": data})
                if name == "done":
                    return

    with eng.http.stream(f"/narrations/{narration_id}/events") as (status, lines):
        assert status == 200
        yield messages(lines)


def run_to_done(eng: Engine, narration_id: str) -> list[StreamMessage]:
    with events(eng, narration_id) as stream:
        return list(stream)


def first_snapshot(stream: Iterator[StreamMessage]) -> Snapshot:
    message = next(stream)
    assert message.event == "snapshot"
    return message.data


def snapshot(eng: Engine, narration_id: str) -> Snapshot:
    with events(eng, narration_id) as stream:
        return first_snapshot(stream)


def finish(eng: Engine, source: str = SOURCE) -> str:
    narration_id = narrate(eng, source)
    run_to_done(eng, narration_id)
    return narration_id


def kinds(blocks: list[BlockInfo]) -> list[str]:
    return [block.state.kind for block in blocks]


def block_text(source: str, block: BlockInfo) -> str:
    return source[block.start : block.end].strip()


def listed(eng: Engine) -> NarrationList:
    response = eng.http.get("/narrations")
    assert response.status_code == 200
    return NarrationList.model_validate(response.json())


def listed_ids(eng: Engine) -> list[str]:
    return [row.id for row in listed(eng).narrations]


def ready_count(eng: Engine, narration_id: str) -> int:
    """How many Blocks of a listed Narration are ready, read from History so
    that asking does not open the Narration and start it making audio again."""
    rows = [row for row in listed(eng).narrations if row.id == narration_id]
    assert rows
    return rows[0].ready_count


def still_there(eng: Engine, narration_id: str) -> bool:
    """Whether the Narration exists, read by moving its cursor to the start."""
    response = eng.http.patch(
        f"/narrations/{narration_id}/cursor", json={"block": 0, "offsetSec": 0}
    )
    return response.status_code != 404


def has_audio(eng: Engine, narration_id: str, n: int = 0) -> bool:
    return eng.http.get(f"/narrations/{narration_id}/blocks/{n}").status_code == 200


def block_bytes(eng: Engine, narration_id: str, n: int) -> bytes:
    response = eng.http.get(f"/narrations/{narration_id}/blocks/{n}")
    assert response.status_code == 200
    return response.content


def holds_for(predicate: Callable[[], bool], seconds: float = 0.3) -> None:
    """Fail as soon as `predicate` stops holding, and pass if it holds for
    `seconds`. For `nothing more happens`, which can only be watched for."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        assert predicate()
        time.sleep(0.005)


def wav_seconds(content: bytes) -> float:
    with wave.open(BytesIO(content)) as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 3
        assert wav.getframerate() == SAMPLE_RATE
        return wav.getnframes() / SAMPLE_RATE


def authored_pause(boundary: Boundary, *, is_last: bool) -> float:
    if is_last:
        return 0.0
    tunables = KOKORO.tunables
    return {
        Boundary.SENTENCE: tunables.pause_sentence_ms / 1000,
        Boundary.PARAGRAPH: tunables.pause_paragraph_break_ms / 1000,
        Boundary.MID_SENTENCE: 0.0,
    }[boundary]


def spoken_seconds(eng: Engine, source: str, block: BlockInfo) -> float:
    """The speech the fake made for a Block: the length of the text it was
    given, found by comparing stripped."""
    wanted = block_text(source, block)
    heard = [text for text in eng.synthesizer.texts if text.strip() == wanted]
    assert heard, f"the model was never given {wanted!r}"
    return len(heard[0]) * SECONDS_PER_CHARACTER


def file_seconds(eng: Engine, source: str, blocks: list[BlockInfo]) -> list[float]:
    """What each Block's file should last at 1x: its speech, then the pause its
    boundary calls for, and none after the last Block."""
    return [
        spoken_seconds(eng, source, block)
        + authored_pause(block.boundary, is_last=index == len(blocks) - 1)
        for index, block in enumerate(blocks)
    ]


def change_settings(eng: Engine, body: Mapping[str, object]) -> Response:
    """`PATCH /settings` with `body`, built on the settings as they stand."""
    return eng.http.patch("/settings", json={**body, "revision": revision(eng.http)})


def set_retention(eng: Engine, *, days: int, budget: int) -> None:
    response = change_settings(eng, {"audioBudgetBytes": budget, "keepAudioDays": days})
    assert response.status_code == 200


def source_blocks(source: str) -> list[BlockInfo]:
    """The Blocks the chunker cuts a Source into, in the wire's shape."""
    return [
        BlockInfo.model_validate(
            {
                "n": n,
                "start": block.start,
                "end": block.end,
                "boundary": block.boundary,
                "state": {"kind": "pending"},
            }
        )
        for n, block in enumerate(chunk(source, KOKORO.tunables).blocks)
    ]
