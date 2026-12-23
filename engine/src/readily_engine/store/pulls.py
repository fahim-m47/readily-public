"""One Voice Model download at a time, and the delete that must not meet it.

A download lives as long as the request that asked for it: the route reads a
`Pull` until it ends, and cancels it if the reader goes away first. The store
owns the verify-promote invariant; this module only runs `store.install` on a
background thread and sorts what happened into the outcomes a reader is told.
"""

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from readily_engine.catalog import CatalogEntry
from readily_engine.store.store import (
    ModelStore,
    NotEnoughSpace,
    Phase,
    StoreUnwritable,
    VerificationError,
)
from readily_engine.wire import Wire

logger = logging.getLogger(__name__)

# Downloads a pull of `entry` into `staging`, and stops soon after `cancel`
# is set by raising.
CancellableFetch = Callable[[CatalogEntry, Path, threading.Event], None]

# How long a new pull waits for one that was just cancelled to let go of the
# slot, so cancelling and asking again straight away is not refused.
_CANCEL_GRACE_SECONDS = 10.0


class PullBusy(Exception):
    """Another download is running, or this model is being deleted."""


class Progress(Wire):
    """How far a pull has got, as its stream reports it."""

    phase: Phase
    received_bytes: int
    total_bytes: int


class Failure(Wire):
    """Why a download ended without a model, as a code the shell branches on
    and a sentence the reader can read."""

    code: Literal[
        "verification_failed",
        "store_unwritable",
        "insufficient_disk_space",
        "download_failed",
    ]
    message: str


class Pull:
    """A download in flight, read by the route that asked for it."""

    def __init__(self, entry: CatalogEntry, store: ModelStore) -> None:
        self.entry = entry
        self.cancel = threading.Event()
        self.finished = threading.Event()
        self.failure: Failure | None = None
        self._store = store
        self._phase: Phase = "downloading"

    def progress(self) -> Progress:
        """Staged bytes clamped to the manifest total: the downloader's
        resume metadata can push raw staging size past it."""
        total = self.entry.download_bytes
        staged = self._store.staged_bytes(self.entry)
        return Progress(
            phase=self._phase, received_bytes=min(staged, total), total_bytes=total
        )

    def set_phase(self, phase: Phase) -> None:
        self._phase = phase


class Pulls:
    """The one download slot, and the deletes ordered around it. A pull and a
    delete of the same model are the two writers of its directories, so one
    is refused while the other runs; a delete of any other model goes ahead
    beside a download."""

    def __init__(self, store: ModelStore, fetch: CancellableFetch) -> None:
        self._store = store
        self._fetch = fetch
        self._lock = threading.Lock()
        self._active: Pull | None = None
        self._deleting: set[str] = set()

    def start(self, entry: CatalogEntry) -> Pull:
        """Start downloading `entry`, or raise `PullBusy`. An installed model
        ends at once as a success. A download the reader just cancelled is
        given a moment to let go of the slot first."""
        with self._lock:
            earlier = self._active
        if earlier is not None and earlier.cancel.is_set():
            earlier.finished.wait(_CANCEL_GRACE_SECONDS)
        with self._lock:
            if entry.id in self._deleting:
                raise PullBusy
            if self._active is not None and not self._active.finished.is_set():
                raise PullBusy
            pull = Pull(entry, self._store)
            self._active = pull
        threading.Thread(
            target=self._run, args=(pull,), daemon=True, name="readily-download"
        ).start()
        return pull

    def delete(self, entry: CatalogEntry) -> None:
        """Delete `entry`'s files and any partial download. Deleting what is
        not there is not an error. Raises `PullBusy` while `entry` is being
        downloaded, and `StoreUnwritable` when its folder cannot be changed."""
        with self._lock:
            pulling = self._active
            if (
                pulling is not None
                and pulling.entry.id == entry.id
                and not pulling.finished.is_set()
            ) or entry.id in self._deleting:
                raise PullBusy
            self._deleting.add(entry.id)
        try:
            self._store.delete(entry)
        finally:
            with self._lock:
                self._deleting.discard(entry.id)

    def _run(self, pull: Pull) -> None:
        entry = pull.entry
        try:
            self._store.install(
                entry,
                lambda artifact, staging: self._fetch(entry, staging, pull.cancel),
                on_phase=pull.set_phase,
            )
        except NotEnoughSpace:
            logger.warning("Model %s skipped: not enough free disk space", entry.id)
            pull.failure = Failure(
                code="insufficient_disk_space",
                message=(
                    "There is not enough free disk space to download this Voice Model."
                ),
            )
        except VerificationError:
            logger.exception("Model %s failed verification", entry.id)
            pull.failure = Failure(
                code="verification_failed",
                message="The downloaded files failed verification.",
            )
        except StoreUnwritable as error:
            logger.error("Model %s cannot be replaced: %s", entry.id, error)
            pull.failure = Failure(
                code="store_unwritable",
                message=(
                    f"Readily cannot replace a broken copy of this model because "
                    f"the folder {error.folder} is not writable. Give Readily "
                    f"write access to it."
                ),
            )
        except Exception:
            if pull.cancel.is_set():
                logger.info("Model %s download cancelled", entry.id)
            else:
                logger.exception("Model %s download failed", entry.id)
                pull.failure = Failure(
                    code="download_failed",
                    message="The download could not be completed.",
                )
        finally:
            pull.finished.set()
