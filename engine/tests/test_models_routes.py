"""The Voice Model routes: `GET /models`, `POST /models/{id}/pull` and
`DELETE /models/{id}`.

A reader downloads a Voice Model once, then narrates offline. Every test
drives the real app, store and download manager in-process; only the call to
Hugging Face is faked, as a callable that writes into staging and watches the
cancel event the manager hands it. Nothing here touches the network.
"""

import hashlib
import json
import os
import signal
import socket  # nosemgrep: engine-socket-only-in-server
import subprocess  # nosemgrep: engine-no-process-spawn
import sys
import threading
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from asgi_client import AsgiClient
from conftest import AUTH, FILES, MANIFEST, TOKEN, entry_dict, wait_until
from narration_harness import Clock, Engine, FakeSynthesizer, events

from readily_engine.catalog import CatalogEntry, Manifest
from readily_engine.loading.architecture import Backend
from readily_engine.narration.narrations import Narrations
from readily_engine.server.app import create_app
from readily_engine.store import ModelStore
from readily_engine.store.pulls import Pulls

BACKENDS: frozenset[Backend] = frozenset({"onnxruntime"})
ALPHA = "alpha:1m"
BETA = "beta:1m"
TESTS = Path(__file__).parent

type PullFetch = Callable[[CatalogEntry, Path, threading.Event], None]


def catalog_of(*names: str, files: dict[str, bytes] = FILES) -> Manifest:
    """A Catalog of one-file-set entries named `<name>:1m`, each of which
    runs on the onnxruntime Backend."""
    pins = [
        {
            "path": path,
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
        }
        for path, content in files.items()
    ]
    models = [
        entry_dict(name=name, architecture="kokoro", files=pins, display_name=name)
        for name in names
    ]
    return Manifest.model_validate(
        {**MANIFEST, "default_model": names[0], "models": models}
    )


def writing(files: dict[str, bytes]) -> PullFetch:
    def fetch(entry: CatalogEntry, staging: Path, cancel: threading.Event) -> None:
        del entry, cancel
        for path, content in files.items():
            target = staging / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

    return fetch


@dataclass
class Gate:
    """A fetch that writes half a file, says so, and waits to be told to
    finish or to stop. `stopped` is set when the manager cancelled it."""

    started: threading.Event
    release: threading.Event
    stopped: threading.Event

    @classmethod
    def new(cls) -> "Gate":
        return cls(threading.Event(), threading.Event(), threading.Event())

    def fetch(self) -> PullFetch:
        def fetch(entry: CatalogEntry, staging: Path, cancel: threading.Event) -> None:
            (staging / "model.onnx").write_bytes(FILES["model.onnx"][:5])
            self.started.set()
            while not self.release.is_set():
                if cancel.wait(0.01):
                    self.stopped.set()
                    raise RuntimeError("the download was stopped")
            writing(FILES)(entry, staging, cancel)

        return fetch


@dataclass
class Setup:
    http: AsgiClient
    store: ModelStore
    narrations: Narrations
    synthesizer: FakeSynthesizer
    home: Path


@contextmanager
def app(
    tmp_path: Path,
    fetch: PullFetch,
    *names: str,
    synthesizer: FakeSynthesizer | None = None,
) -> Generator[Setup]:
    catalog = catalog_of(*(names or ("alpha", "beta")))
    store = ModelStore(tmp_path / "data")
    synthesizer = synthesizer or FakeSynthesizer()

    def synthesizers(entry: CatalogEntry) -> FakeSynthesizer:
        # The model is loaded from the store, and only when it is there.
        assert store.installed(entry)
        assert (store.promoted_dir(entry) / "model.onnx").read_bytes() == FILES[
            "model.onnx"
        ]
        return synthesizer

    narrations = Narrations(
        home=tmp_path / "home",
        catalog=catalog,
        synthesizers=synthesizers,
        export_folder=tmp_path / "exports",
        clock=Clock(),
    )
    http = AsgiClient(
        create_app(
            TOKEN,
            store=store,
            pulls=Pulls(store, fetch),
            catalog=catalog,
            backends=BACKENDS,
            narrations=narrations,
        ),
        AUTH,
    )
    try:
        yield Setup(http, store, narrations, synthesizer, tmp_path)
    finally:
        http.close()


def messages(lines: Iterator[str]) -> Iterator[tuple[str, dict]]:
    name = ""
    for line in lines:
        if line.startswith("event: "):
            name = line.removeprefix("event: ")
        elif line.startswith("data: "):
            yield name, json.loads(line.removeprefix("data: "))


def pull(setup: Setup, model_id: str) -> list[tuple[str, dict]]:
    """Pull to the end of the stream and return what it said."""
    with setup.http.stream(f"/models/{model_id}/pull", method="POST") as (
        status,
        lines,
    ):
        assert status == 200
        return list(messages(lines))


def state_of(setup: Setup, model_id: str) -> dict:
    response = setup.http.get("/models")
    assert response.status_code == 200
    (model,) = [m for m in response.json()["models"] if m["id"] == model_id]
    return model["state"]


def test_the_listing_gives_every_entry_its_state_voices_and_dials(tmp_path: Path):
    with app(tmp_path, writing(FILES)) as setup:
        body = setup.http.get("/models").json()

    assert [m["id"] for m in body["models"]] == [ALPHA, BETA]
    alpha = body["models"][0]
    assert alpha["state"] == {
        "kind": "available",
        "bytes": sum(len(c) for c in FILES.values()),
    }
    assert [v["id"] for v in alpha["voices"]] == ["narrator"]
    assert alpha["parameters"]
    assert alpha["presets"]


def test_a_pull_streams_progress_then_done_and_installs(tmp_path: Path):
    with app(tmp_path, writing(FILES)) as setup:
        said = pull(setup, ALPHA)

        assert said[-1] == ("done", {})
        assert {name for name, _ in said[:-1]} <= {"progress"}
        assert state_of(setup, ALPHA)["kind"] == "installed"
        assert setup.store.installed(catalog_of("alpha").models[0])


def test_a_file_altered_in_staging_is_refused_and_never_promoted(tmp_path: Path):
    altered = {**FILES, "model.onnx": b"tampered bytes"}
    with app(tmp_path, writing(altered)) as setup:
        said = pull(setup, ALPHA)

        name, data = said[-1]
        assert (name, data["code"]) == ("failed", "verification_failed")
        assert data["message"]
        assert state_of(setup, ALPHA)["kind"] == "available"
        assert not (setup.home / "data" / "models").exists() or not any(
            (setup.home / "data" / "models").rglob("*")
        )
        assert not (setup.home / "data" / "staging" / "alpha" / "1m").exists()


def test_a_finished_download_narrates_with_the_network_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    with app(tmp_path, writing(FILES)) as setup:
        assert pull(setup, ALPHA)[-1][0] == "done"

        def no_network(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("narrating reached for the network")

        for name in ("connect", "connect_ex"):
            monkeypatch.setattr(socket.socket, name, no_network)
        monkeypatch.setattr(socket, "create_connection", no_network)
        monkeypatch.setattr(socket, "getaddrinfo", no_network)

        response = setup.http.post(
            "/narrations",
            json={
                "source": "One short sentence to read.",
                "model": ALPHA,
                "voice": "narrator",
            },
        )
        assert response.is_success
        engine = Engine(setup.http, setup.synthesizer, Clock(), tmp_path / "exports")
        with events(engine, response.json()["id"]) as stream:
            assert list(stream)[-1].event == "done"
        assert setup.synthesizer.texts


def test_aborting_the_pull_stops_the_download_and_installs_nothing(tmp_path: Path):
    gate = Gate.new()
    with app(tmp_path, gate.fetch()) as setup:
        with setup.http.stream(f"/models/{ALPHA}/pull", method="POST") as (
            status,
            lines,
        ):
            assert status == 200
            assert gate.started.wait(5)
            assert next(messages(lines))[0] == "progress"

        assert gate.stopped.wait(5)
        assert state_of(setup, ALPHA)["kind"] == "available"
        assert not setup.store.installed(catalog_of("alpha").models[0])
        # The slot is free again: the reader can pull straight away.
        gate.release.set()
        assert pull(setup, ALPHA)[-1] == ("done", {})


def test_a_download_that_errors_is_reported_failed_never_done(tmp_path: Path):
    def broken(entry: CatalogEntry, staging: Path, cancel: threading.Event) -> None:
        raise OSError("the connection dropped")

    with app(tmp_path, broken) as setup:
        events_seen = pull(setup, ALPHA)

        assert [name for name, _ in events_seen][-1] == "failed"
        assert events_seen[-1][1]["code"] == "download_failed"
        assert state_of(setup, ALPHA)["kind"] == "available"


def test_a_pull_without_room_for_the_model_fails_before_downloading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fetched: list[str] = []

    def fetch(entry: CatalogEntry, staging: Path, cancel: threading.Event) -> None:
        fetched.append(entry.id)

    with app(tmp_path, fetch) as setup:
        monkeypatch.setattr(setup.store, "free_bytes", lambda: 0)

        events_seen = pull(setup, ALPHA)

        assert events_seen[-1][0] == "failed"
        assert events_seen[-1][1]["code"] == "insufficient_disk_space"
        assert fetched == []


def test_cancelling_then_pulling_again_straight_away_is_not_refused(tmp_path: Path):
    gate = Gate.new()
    store = ModelStore(tmp_path / "data")
    entry = catalog_of("alpha").models[0]
    runs: list[Path] = []

    def fetch(entry: CatalogEntry, staging: Path, cancel: threading.Event) -> None:
        runs.append(staging)
        if len(runs) == 1:
            gate.started.set()
            cancel.wait(5)
            raise RuntimeError("the download was stopped")
        writing(FILES)(entry, staging, cancel)

    pulls = Pulls(store, fetch)
    first = pulls.start(entry)
    assert gate.started.wait(5)
    first.cancel.set()

    second = pulls.start(entry)

    assert second.finished.wait(5)
    assert second.failure is None
    assert store.installed(entry)


def test_a_second_pull_while_one_runs_is_refused_in_plain_words(tmp_path: Path):
    gate = Gate.new()
    with (
        app(tmp_path, gate.fetch()) as setup,
        setup.http.stream(f"/models/{ALPHA}/pull", method="POST") as (_, lines),
    ):
        assert gate.started.wait(5)

        refused = setup.http.post(f"/models/{BETA}/pull")

        assert refused.status_code == 409
        error = refused.json()["error"]
        assert error["code"] == "model_busy"
        assert "one Voice Model at a time" in error["message"]
        gate.release.set()
        assert list(messages(lines))[-1] == ("done", {})


def test_delete_removes_the_model_and_is_idempotent(tmp_path: Path):
    with app(tmp_path, writing(FILES)) as setup:
        assert pull(setup, ALPHA)[-1][0] == "done"

        assert setup.http.delete(f"/models/{ALPHA}").status_code == 204
        assert state_of(setup, ALPHA)["kind"] == "available"
        assert not setup.store.promoted_dir(catalog_of("alpha").models[0]).exists()

        assert setup.http.delete(f"/models/{ALPHA}").status_code == 204
        assert setup.http.delete("/models/nope:1m").status_code == 404


def test_a_model_being_pulled_cannot_be_deleted_but_another_can(tmp_path: Path):
    gate = Gate.new()
    with (
        app(tmp_path, gate.fetch()) as setup,
        setup.http.stream(f"/models/{ALPHA}/pull", method="POST") as (_, lines),
    ):
        assert gate.started.wait(5)

        assert setup.http.delete(f"/models/{ALPHA}").status_code == 409
        assert setup.http.delete(f"/models/{BETA}").status_code == 204
        gate.release.set()
        list(messages(lines))


CHILD = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_models_routes import catalog_of, Gate
from readily_engine.store import ModelStore
from readily_engine.store.pulls import Pulls

store = ModelStore(Path(sys.argv[2]))
entry = catalog_of("alpha").models[0]
gate = Gate.new()
Pulls(store, gate.fetch()).start(entry)
gate.started.wait(10)
Path(sys.argv[3]).write_text("partway")
time.sleep(60)
"""


def test_a_pull_interrupted_by_an_engine_exit_is_repaired_by_the_next_start(
    tmp_path: Path,
):
    data = tmp_path / "data"
    marker = tmp_path / "partway"
    child = subprocess.Popen(  # nosemgrep: engine-no-process-spawn
        [sys.executable, "-c", CHILD, str(TESTS), str(data), str(marker)],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    try:
        wait_until(marker.exists, timeout=20)
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait()

    store = ModelStore(data)
    entry = catalog_of("alpha").models[0]
    store.repair(catalog_of("alpha").models)
    assert not store.installed(entry)

    with app(tmp_path, writing(FILES), "alpha", "beta") as setup:
        assert state_of(setup, ALPHA)["kind"] == "available"
        assert pull(setup, ALPHA)[-1] == ("done", {})
        assert state_of(setup, ALPHA)["kind"] == "installed"
