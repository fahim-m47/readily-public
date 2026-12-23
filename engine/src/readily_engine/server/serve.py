"""The bind lives here: `server/` owns where the Engine listens (B3)."""

import socket
import sys
from collections.abc import Callable
from datetime import UTC, datetime

import uvicorn
from fastapi import FastAPI

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.download.environment import default_data_dir
from readily_engine.generation import Synthesizer
from readily_engine.loading import synthesizer_for
from readily_engine.loading.registry import available_backends
from readily_engine.narration.export import default_audio_folder
from readily_engine.narration.narrations import Narrations
from readily_engine.server.app import create_app
from readily_engine.server.entries import chosen_here
from readily_engine.storage.layout import (
    exclude_reproducible_directories_in_background,
    initialize_layout,
)
from readily_engine.store import ModelStore

PORT_ANNOUNCEMENT = "READILY_ENGINE_PORT="

# The folders of models the Catalog no longer lists, removed at every start
# from a data folder that may still hold them: `wav2vec2` is the word aligner
# (about 378 MB).
RETIRED_MODEL_FOLDERS = ("wav2vec2",)


def bind(port: int) -> socket.socket:
    """Bind *and listen on* the Engine's listening socket. The host is not a
    parameter — anything but 127.0.0.1 is a threat-model amendment (B3).
    Port 0, the supervised default, asks the OS for a free port.

    Listening here, rather than leaving it to uvicorn, is what makes the
    port exclusively ours before `announce` puts it on stdout: `SO_REUSEADDR`
    lets a second process bind a merely-bound port on Linux, but never one
    already in LISTEN. Returning a listening socket closes that window on
    every platform instead of relying on macOS being the stricter one."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # A restarted Engine must not fail to bind because the previous launch's
    # connections are still in TIME_WAIT: a standalone Engine can be pinned
    # to a fixed port with READILY_ENGINE_PORT, and a bind that loses to a
    # lingering socket reads to the user as an Engine that will not start.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen()
    return sock


def announce(sock: socket.socket) -> None:
    """Tell the supervisor (or whoever ran the Engine by hand) the bound
    port, on stdout. Announced only after the bind, so the port on the wire
    is one this process already owns — a port promised before it is bound
    is a window for another local process to take it and be handed the
    launch token by the first health probe (threat model B3)."""
    port = sock.getsockname()[1]
    sys.stdout.write(f"{PORT_ANNOUNCEMENT}{port}\n")
    sys.stdout.flush()


def server_config(app: FastAPI, port: int) -> uvicorn.Config:
    """uvicorn on the loopback port, logging through the root logger.

    uvicorn's own log config would put a second handler on stderr in a
    second format; `None` leaves its loggers propagating to the root logger
    `readily_engine.logs` configures. No access log: the shell's health
    probe would fill the file with one line a second, and a request line
    names the Narration a reader is hearing.
    """
    return uvicorn.Config(
        app, host="127.0.0.1", port=port, log_config=None, access_log=False
    )


# One lazy Synthesizer per Catalog entry, made the first time the producer
# thread asks for it, so a model loads once and is unloaded by the producer.
def lazy_synthesizers(store: ModelStore) -> Callable[[CatalogEntry], Synthesizer]:
    made: dict[str, Synthesizer] = {}

    def synthesizer(entry: CatalogEntry) -> Synthesizer:
        if entry.id not in made:
            made[entry.id] = synthesizer_for(entry, store)
        return made[entry.id]

    return synthesizer


def serve(token: str, port: int) -> None:
    """Serve the Engine on the loopback socket `bind` owns. `import
    uvicorn` outside this package fails the bind-only-in-server Semgrep
    rule."""
    layout = initialize_layout(default_data_dir())
    catalog = load_manifest()
    store = ModelStore(layout.root)
    store.repair(catalog.models)
    store.remove_retired(RETIRED_MODEL_FOLDERS)
    backends = available_backends()
    narrations = Narrations(
        home=layout.root,
        catalog=catalog,
        synthesizers=lazy_synthesizers(store),
        export_folder=default_audio_folder(),
        clock=lambda: datetime.now(UTC),
    )
    sock = bind(port)
    announce(sock)
    # After the announcement, never before: this walks the provisioned
    # Python environment, and costs more than the supervisor's start
    # deadline has. See `EXCLUSION_TIMEOUT_SECONDS`.
    exclude_reproducible_directories_in_background(layout)
    saved: str | None = narrations.settings.row()["model"]
    narrations.prewarm(chosen_here(catalog, backends, saved))
    config = server_config(
        create_app(
            token,
            narrations=narrations,
            store=store,
            catalog=catalog,
            backends=backends,
        ),
        port,
    )
    uvicorn.Server(config).run(sockets=[sock])
