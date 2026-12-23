"""The Engine owns its bind (threat model B3): it binds `:0` itself and
announces the result, so the port never exists un-owned. A supervisor that
picked a port and released it would leave a window in which another local
user's process could take it — and be handed the launch token by the first
health probe."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, Protocol

import pytest
from asgi_client import AsgiClient, Response
from conftest import AUTH, TOKEN, revision
from fastapi import FastAPI

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.loading.registry import available_backends
from readily_engine.narration.narrations import STORE_FILE, Narrations
from readily_engine.server import serve as serve_module
from readily_engine.server.entries import default_here, runs_here
from readily_engine.server.serve import (
    PORT_ANNOUNCEMENT,
    announce,
    bind,
    server_config,
)
from readily_engine.store import ModelStore


@pytest.fixture
def bound():
    sock = bind(0)
    with sock:
        yield sock


def test_binding_port_zero_yields_a_real_loopback_port(bound):
    host, port = bound.getsockname()

    assert host == "127.0.0.1"
    assert port != 0


def test_the_announced_port_is_already_owned(bound):
    # The security property itself: by announcement time the bind is held,
    # so a rival bind — a would-be token thief — is refused by the kernel.
    #
    # This is why `bind` listens before it returns. `SO_REUSEADDR` lets a
    # second process bind a merely-bound port on Linux and refuses it only
    # once the port is in LISTEN, so drop the listen and this passes on a
    # Mac while the window reopens everywhere else. CI runs the Engine on
    # Linux precisely so that regression is loud rather than local.
    port = bound.getsockname()[1]

    with pytest.raises(OSError):
        bind(port)


def test_the_announcement_is_one_line_the_supervisor_can_parse(capsys):
    sock = bind(0)
    with sock:
        announce(sock)
        port = sock.getsockname()[1]

    assert capsys.readouterr().out == f"{PORT_ANNOUNCEMENT}{port}\n"


def test_uvicorn_logs_through_the_root_logger_and_keeps_no_access_log():
    # The root logger is the log file a reader sends; an access log would
    # fill it with health probes and name the Narration being fetched.
    config = server_config(FastAPI(), 0)
    assert config.log_config is None
    assert config.access_log is False


class ServedApp(Protocol):
    """The part of uvicorn's config the stand-in reads."""

    app: Callable[..., Any]


class Closable(Protocol):
    """The listening socket `serve` hands its server."""

    def close(self) -> None: ...


class ScriptedServer:
    """Stands in for uvicorn: hands the app `serve` built to `script` through
    an in-process client, then returns, so `serve` closes what it opened."""

    script: Callable[[Callable[[dict[str, str]], AsgiClient]], None]

    def __init__(self, config: ServedApp) -> None:
        self.app = config.app

    def run(self, sockets: list[Closable]) -> None:
        clients: list[AsgiClient] = []

        def client(headers: dict[str, str]) -> AsgiClient:
            clients.append(AsgiClient(self.app, headers))
            return clients[-1]

        try:
            type(self).script(client)
        finally:
            for opened in clients:
                opened.close()
            sockets[0].close()


def serve_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    script: Callable[[Callable[[dict[str, str]], AsgiClient]], None],
) -> list[str]:
    """Run `serve` over `tmp_path`'s data folder with nothing heard, shown or
    downloaded, and `script` standing in for the reader's app. Returns the
    ids of the Voice Models `serve` asked to be warmed."""
    prewarmed: list[str] = []
    monkeypatch.setattr(serve_module, "default_data_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(
        serve_module, "default_audio_folder", lambda: tmp_path / "audio"
    )
    monkeypatch.setattr(
        serve_module,
        "exclude_reproducible_directories_in_background",
        lambda _layout: None,
    )
    monkeypatch.setattr(
        Narrations, "prewarm", lambda _self, entry: prewarmed.append(entry.id)
    )
    monkeypatch.setattr(serve_module.uvicorn, "Server", ScriptedServer)
    ScriptedServer.script = script
    serve_module.serve(TOKEN, 0)
    return prewarmed


def saved_speed(client: AsgiClient) -> float:
    """The speed the Engine reports as saved."""
    speed = client.get("/settings").json()["speed"]
    assert isinstance(speed, float)
    return speed


def test_serve_wires_the_producer_and_the_app_and_leaves_an_old_data_folder_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    (data / "segments").mkdir(parents=True)
    old_audio = data / "segments" / "old.flac"
    old_audio.write_bytes(b"fLaC old audio")
    old_db = data / "readily.db"
    with closing(sqlite3.connect(old_db)) as db:
        db.execute("CREATE TABLE narrations(id TEXT)")
        db.execute("INSERT INTO narrations VALUES ('old')")
        db.commit()
    before = (old_db.read_bytes(), old_audio.read_bytes())
    answers: dict[str, Response] = {}

    def script(client: Callable[[dict[str, str]], AsgiClient]) -> None:
        answers["without"] = client({}).get("/narrations")
        answers["narrations"] = client(AUTH).get("/narrations")

    prewarmed = serve_once(monkeypatch, tmp_path, script)

    default = default_here(load_manifest(), available_backends())
    assert prewarmed == [default.id]
    assert answers["without"].status_code == 401
    narrations = answers["narrations"].json()
    assert isinstance(narrations, dict)
    assert narrations["narrations"] == []
    assert (old_db.read_bytes(), old_audio.read_bytes()) == before
    assert sorted(path.name for path in data.glob("readily.db*")) == ["readily.db"]


def test_a_fresh_install_keeps_a_changed_voice_and_speed_across_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    default = default_here(load_manifest(), available_backends())
    voice = next(v.id for v in default.voices if v.id != default.default_voice)
    seen: dict[str, object] = {}

    def first(client: Callable[[dict[str, str]], AsgiClient]) -> None:
        app = client(AUTH)
        seen["start speed"] = saved_speed(app)
        patched = app.patch(
            "/settings",
            json={
                "modelId": default.id,
                "voiceId": voice,
                "speed": 2.0,
                "revision": revision(app),
            },
        )
        assert patched.status_code == 200

    def second(client: Callable[[dict[str, str]], AsgiClient]) -> None:
        app = client(AUTH)
        seen["speed"] = saved_speed(app)
        chosen = app.get("/settings").json()
        seen["voice"] = (chosen["modelId"], chosen["voiceId"])

    serve_once(monkeypatch, tmp_path, first)
    with closing(sqlite3.connect(tmp_path / "data" / STORE_FILE)) as db:
        stored = db.execute("SELECT speed FROM settings").fetchone()
    assert stored == (2.0,)
    serve_once(monkeypatch, tmp_path, second)

    assert seen["start speed"] == 1.0
    assert seen["speed"] == 2.0
    assert seen["voice"] == (default.id, voice)


def test_a_restart_warms_the_voice_model_the_reader_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A reader on another model than the default must not pay its load on
    # the first Narration after every launch.
    catalog = load_manifest()
    default = default_here(catalog, available_backends())
    saved = next(
        e
        for e in catalog.models
        if e.id != default.id and runs_here(e, available_backends())
    )
    reported: list[str] = []

    def choose(client: Callable[[dict[str, str]], AsgiClient]) -> None:
        app = client(AUTH)
        patched = app.patch(
            "/settings",
            json={
                "modelId": saved.id,
                "voiceId": saved.default_voice,
                "revision": revision(app),
            },
        )
        assert patched.status_code == 200

    def restart(client: Callable[[dict[str, str]], AsgiClient]) -> None:
        reported.append(client(AUTH).get("/settings").json()["modelId"])

    serve_once(monkeypatch, tmp_path, choose)
    prewarmed = serve_once(monkeypatch, tmp_path, restart)

    assert prewarmed == reported == [saved.id]


def test_one_synthesizer_is_made_per_entry_and_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[str] = []

    def make(entry: CatalogEntry, _store: ModelStore) -> object:
        made.append(entry.id)
        return object()

    monkeypatch.setattr(serve_module, "synthesizer_for", make)
    first, second = load_manifest().models[:2]
    synthesizers = serve_module.lazy_synthesizers(ModelStore(tmp_path))
    assert synthesizers(first) is synthesizers(first)
    assert synthesizers(second) is not synthesizers(first)
    assert made == [first.id, second.id]
