"""What "supported" means for an Architecture (ADR 0014 §4): the one suite
every registered Architecture runs, across the seam the Engine reaches it
through — `synthesizer_for` over its committed Catalog entry, its own `load`,
and the Backend faked underneath it (`fakes.FakeOnnxRuntime`, `fakes.FakeMlx`).

An Architecture joins by subclassing `Conformance` as `TestConformance` in
its own `test_<architecture>.py`, naming its committed entry and declared
sample rate, and writing in `promote` whatever sidecar files its `load`
parses; every other expected file is written as placeholder bytes. Nothing
here names an Architecture, so detaching one changes nothing in this file.
`test_registry.py` refuses a registered Architecture without a subclass."""

import asyncio
import io
import json
import wave
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest
from annotated_types import Ge, Gt, Le, Lt
from fakes import FakeMlx, FakeOnnxRuntime, Feed, Store, clean_chunk, tone

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.generation import DegenerateDraw, controls_for
from readily_engine.loading import LazySynthesizer, synthesizer_for
from readily_engine.loading.parameters import ParameterMismatch
from readily_engine.loading.registry import architecture_named
from readily_engine.narration.narrations import Narrations
from readily_engine.server.narration_wire import NarrateRequest

# A rate the MLX fake reports that no Architecture declares.
UNDECLARED_RATE = 22_050

# Texts of growing length, for the runaway bound.
TEXTS = (
    "Hi.",
    "The lamp was lit before the rain began.",
    "The lamp was lit before the rain began, and by the time the last train "
    "had gone the whole street was dark except for that one window, where "
    "someone sat reading.",
)


def say(
    synthesizer: LazySynthesizer, text: str | None = None, voice: str | None = None
):
    """One Block through the protocol every Architecture implements: a text, a
    Voice and the Controls, here the warm-up draw's."""
    warmup = synthesizer.warmup
    return synthesizer.synthesize(
        warmup.text if text is None else text,
        warmup.voice if voice is None else voice,
        warmup.controls,
    )


class Backends:
    """Both Backends' fakes, installed together, so a draw is scripted the
    same way whichever one the Architecture loads."""

    def __init__(
        self,
        promoted: Path,
        graphs: Mapping[str, Callable[[Feed], list[np.ndarray]]],
        tokens_per_second: float | None,
    ):
        self.onnx = FakeOnnxRuntime(promoted, graphs)
        self.mlx = FakeMlx(tokens_per_second)

    def speak(self, *chunks: np.ndarray) -> None:
        """Make every draw from here on the concatenation of `chunks`."""
        self.onnx.speak(chunks)
        self.mlx.speak(chunks)

    @property
    def loaded(self) -> bool:
        return bool(self.onnx.paths or self.mlx.loaded)


class Conformance:
    # The committed Catalog entry to run, and the rate its audio comes at.
    model_id: ClassVar[str]
    sample_rate: ClassVar[int]
    # Answers for the named ONNX graphs; any other answers with the draw.
    graphs: ClassVar[Mapping[str, Callable[[Feed], list[np.ndarray]]]] = {}
    # The rate the MLX fake decodes `max_tokens` at, for an Architecture
    # whose only bound on a non-streaming draw is upstream's ceiling.
    tokens_per_second: ClassVar[float | None] = None
    # Whether a draw that never ends is cut at a budget the text earns. An
    # Architecture whose graphs return one finished draw has no runaway to
    # cut, says so here, and must hand back the whole draw.
    runaway_budget: ClassVar[bool] = True

    def promote(self, model_dir: Path, entry: CatalogEntry) -> None:
        """Write the sidecar files `load` parses into `model_dir`."""

    @pytest.fixture
    def entry(self) -> CatalogEntry:
        entry = load_manifest().find(self.model_id)
        assert entry is not None, f"no committed entry {self.model_id}"
        return entry

    @pytest.fixture
    def runner(self) -> Iterator[asyncio.Runner]:
        """An event loop made before `backends` forbids sockets, since the
        loop opens its own wake-up socket, and closed after it is lifted."""
        with asyncio.Runner() as runner:
            runner.get_loop()
            yield runner

    @pytest.fixture
    def backends(self, runner, monkeypatch, tmp_path) -> Backends:
        def refuse(*_args, **_kwargs):
            raise AssertionError("an Architecture opened a socket")

        monkeypatch.setattr("socket.socket", refuse)
        backends = Backends(tmp_path, self.graphs, self.tokens_per_second)
        backends.onnx.install(monkeypatch)
        backends.mlx.model.sample_rate = self.sample_rate
        backends.mlx.install(monkeypatch)
        return backends

    @pytest.fixture
    def synthesizer(self, entry, backends, tmp_path) -> LazySynthesizer:
        store = Store(tmp_path)
        model_dir = store.promoted_dir(entry)
        for path in architecture_named(entry.architecture).expected_files(entry):
            (model_dir / path).parent.mkdir(parents=True, exist_ok=True)
            (model_dir / path).write_bytes(b"placeholder")
        self.promote(model_dir, entry)
        return synthesizer_for(entry, store)

    def test_the_architecture_declares_the_rate_its_audio_comes_at(self, entry):
        assert architecture_named(entry.architecture).sample_rate == self.sample_rate

    def test_every_voice_the_entry_offers_is_drawn_through_the_one_call(
        self, synthesizer, backends, entry
    ):
        backends.speak(tone(400, 1.0))

        for voice in entry.voices:
            assert len(say(synthesizer, voice=voice.id).pcm), voice.id

    def test_a_directory_the_store_has_not_promoted_is_never_loaded(
        self, entry, backends, tmp_path
    ):
        synthesizer = synthesizer_for(entry, Store(tmp_path))

        assert synthesizer.prewarm() is False
        with pytest.raises(FileNotFoundError):
            say(synthesizer)
        assert not backends.loaded

    def test_a_voice_the_entry_does_not_offer_is_refused(self, synthesizer):
        with pytest.raises(ValueError):
            say(synthesizer, voice="no-such-voice")

    def test_audio_comes_at_the_declared_sample_rate(self, synthesizer, backends):
        # The Backend reports a rate no Architecture declares, so one that
        # stamps its own rate over the Backend's is caught either way.
        backends.speak(tone(400, 1.0))

        audio = say(synthesizer)

        assert audio.sample_rate == self.sample_rate
        assert len(audio.pcm)

    def test_audio_at_another_rate_than_declared_is_refused(
        self, synthesizer, backends, entry
    ):
        if architecture_named(entry.architecture).backend != "mlx-audio":
            pytest.skip("only the MLX lane meets a rate it did not choose")
        backends.mlx.model.sample_rate = UNDECLARED_RATE
        backends.speak(tone(400, 1.0))

        with pytest.raises(ValueError, match="declares"):
            say(synthesizer)

    def test_a_narration_made_through_the_producer_comes_at_the_declared_rate(
        self, synthesizer, backends, runner, entry, tmp_path
    ):
        # The seam the Engine really uses: the producer asks the Architecture
        # for a Block and stores it, so a Block file carries the rate the
        # Catalog told the webview to open its audio output at.
        backends.speak(tone(400, 1.0))
        narrations = Narrations(
            home=tmp_path / "home",
            catalog=load_manifest(),
            synthesizers=lambda _entry: synthesizer,
            export_folder=tmp_path / "exports",
            clock=lambda: datetime.now(UTC),
        )

        async def made() -> bytes:
            created = await narrations.create(
                NarrateRequest(
                    source="Ready, Zyntrix.",
                    model=entry.id,
                    voice=entry.default_voice,
                )
            )
            messages = await narrations.open_events(created)
            async with asyncio.timeout(20):
                async for message in messages:
                    if message.event == "done":
                        break
            return (await narrations.block_audio(created, 0, 1.0)).wav

        wav = runner.run(made())
        with wave.open(io.BytesIO(wav)) as file:
            assert file.getframerate() == self.sample_rate
            assert file.getnframes()

    def test_a_silent_draw_is_degenerate(self, synthesizer, backends):
        backends.speak(np.zeros(240_000, dtype=np.float32))

        with pytest.raises(DegenerateDraw):
            say(synthesizer)

    def test_a_longer_text_is_never_cut_shorter(self, synthesizer, backends):
        # ADR 0014 keeps the runaway budget inside the Architecture, so it is
        # held here by what it does: a draw that never ends is cut, and a
        # longer text earns a longer draw before it is. One without a budget
        # cuts nothing.
        draw = [clean_chunk()] * 60
        backends.speak(*draw)

        audios = [say(synthesizer, text) for text in TEXTS]
        seconds = [len(audio.pcm) / audio.sample_rate for audio in audios]

        drawn = sum(map(len, draw)) / audios[0].sample_rate
        if self.runaway_budget:
            assert all(cut < drawn for cut in seconds)
            assert all(a < b for a, b in pairwise(seconds))
        else:
            assert seconds == [drawn] * len(TEXTS)

    def test_the_warm_up_draw_is_one_a_narration_could_make(
        self, synthesizer, backends, entry
    ):
        architecture = architecture_named(entry.architecture)
        warmup = synthesizer.warmup

        assert warmup.voice == entry.default_voice
        assert warmup.text == architecture.warmup_text
        architecture.parameters.model_validate(warmup.controls.parameters)
        assert synthesizer.prewarm() is True
        assert backends.loaded

    def test_committed_knobs_round_trip_through_the_schema(self, entry):
        # The Controls carry a plain mapping and `generate` parses it with
        # the Architecture's schema, so what the Catalog pins, on every entry
        # the Architecture runs, must survive the schema unchanged, byte for
        # byte.
        schema = architecture_named(entry.architecture).parameters
        for pinned in load_manifest().models:
            if pinned.architecture != entry.architecture:
                continue
            controls = controls_for(pinned, pinned.default_voice, "Hi.")

            parsed = schema.model_validate(controls.parameters)

            assert json.dumps(
                parsed.model_dump(exclude_none=True), sort_keys=True
            ) == json.dumps(pinned.generation_parameters, sort_keys=True), pinned.id

    @pytest.mark.parametrize("value", ["off-schema", "out-of-range"])
    def test_a_knob_the_schema_would_refuse_is_refused_at_boot(
        self, entry, tmp_path, value
    ):
        schema = architecture_named(entry.architecture).parameters
        pinned = entry.generation_parameters
        refused = (
            [{**pinned, "no_such_knob": 1}]
            if value == "off-schema"
            else [
                {**pinned, name: bad}
                for name, field in schema.model_fields.items()
                for bad in _beyond(field.metadata, field.annotation)
            ]
        )
        for knobs in refused:
            wrong = entry.model_copy(update={"generation_parameters": knobs})
            with pytest.raises(ParameterMismatch):
                synthesizer_for(wrong, Store(tmp_path))


def _beyond(bounds: list[object], annotation: object) -> list[float]:
    """One value past each bound a schema field declares."""
    step = 1 if int in (getattr(annotation, "__args__", ()) or (annotation,)) else 0.5
    values = []
    for bound in bounds:
        match bound:
            case Ge(ge=float() | int() as limit):
                values.append(limit - step)
            case Gt(gt=limit):
                values.append(limit)
            case Le(le=float() | int() as limit):
                values.append(limit + step)
            case Lt(lt=limit):
                values.append(limit)
            case _:
                pass
    return values
