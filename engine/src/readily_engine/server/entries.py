"""Naming a Catalog entry on the wire, and answering whether it can run.

The base app and the /settings router both let a request name a Voice, and
both refuse an unknown one the same way, so the request shape and the two
resolutions live here rather than in either module.
"""

from typing import Protocol

from starlette.exceptions import HTTPException as StarletteHTTPException

from readily_engine.catalog import CatalogEntry, Manifest
from readily_engine.loading.architecture import Backend
from readily_engine.loading.registry import architecture_named
from readily_engine.server.wire import ErrorCode


class Store(Protocol):
    """What HTTP needs from the model store; the invariant lives in
    `readily_engine.store` (B1), not here."""

    def installed(self, entry: CatalogEntry) -> bool: ...

    def disk_usage(self, entry: CatalogEntry) -> int: ...


def resolve_voice(catalog: Manifest, model_id: str, voice_id: str) -> CatalogEntry:
    """Answer the Catalog entry a settings route names, or refuse the request."""
    entry = catalog.resolve(model_id)
    if entry is None:
        raise StarletteHTTPException(404, detail=ErrorCode.UNKNOWN_MODEL)
    if voice_id not in {voice.id for voice in entry.voices}:
        raise StarletteHTTPException(422, detail=ErrorCode.INVALID_REQUEST)
    return entry


def runs_here(entry: CatalogEntry, backends: frozenset[Backend]) -> bool:
    """Whether this machine has the Backend the entry's Architecture runs on.

    The Backend itself stays off the wire (CONTEXT.md); the picker needs
    only the answer.
    """
    return architecture_named(entry.architecture).backend in backends


def default_here(catalog: Manifest, backends: frozenset[Backend]) -> CatalogEntry:
    """What a fresh install narrates with on this machine.

    The Manifest's default, unless its Backend is not here: the Intel build
    has no MLX, and a default it cannot run would stall the first run on a
    download the Engine itself refuses. Then the fast model stands in, and
    the Manifest's default is the last resort when neither runs.
    """
    default = catalog.default_entry
    if runs_here(default, backends):
        return default
    fast = catalog.default_fast_entry
    if fast is not None and runs_here(fast, backends):
        return fast
    return default


def chosen_here(
    catalog: Manifest, backends: frozenset[Backend], saved_model_id: str | None
) -> CatalogEntry:
    """The Voice Model the reader narrates with on this machine: the one
    they saved, unless this build has retired it or cannot run it here, which
    reads as `default_here`. `GET /settings` reports it and the Engine warms
    it at start, so the two never disagree."""
    entry = None if saved_model_id is None else catalog.resolve(saved_model_id)
    if entry is None or not runs_here(entry, backends):
        return default_here(catalog, backends)
    return entry
