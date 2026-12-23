"""The Engine's Voice Model download: the one sanctioned network call.

Fetches a Catalog entry's files — exactly the ones the manifest names,
never "the whole repo", so an upstream that gains a malicious extra file
gains nothing (threat model B1) — at the entry's immutable pinned revision,
into the store's staging directory. Resumable: an interrupted download's
partial files stay in staging and the next call continues them. This module
downloads only; verification and promotion belong to `readily_engine.store`.
"""

import threading
from pathlib import Path
from typing import TYPE_CHECKING

from tqdm.auto import tqdm

from readily_engine.catalog import CatalogEntry, model_file_path

if TYPE_CHECKING:
    from tqdm.asyncio import tqdm_asyncio


class DownloadCancelled(Exception):
    """The download was stopped because its caller set the cancel event."""


def _stoppable(cancel: threading.Event) -> "type[tqdm_asyncio[object]]":
    """The progress bar `snapshot_download` reports every received chunk to,
    made to raise once `cancel` is set. It is the one hook the client offers
    into a download in flight. It never draws: the Hub client switches off
    only its own bars, and a drawn one would land in the Engine's log. A
    hidden bar is still told of every chunk."""

    class Stoppable(tqdm):
        def __init__(self, *args: object, **kwargs: object) -> None:
            kwargs["disable"] = True
            super().__init__(*args, **kwargs)  # pyright: ignore[reportArgumentType, reportCallIssue, reportUnknownMemberType] -- tqdm's overloads cannot type the keywords the Hub client passes through

        def update(self, n: float | None = 1) -> bool | None:
            if cancel.is_set():
                raise DownloadCancelled
            return super().update(n)

    return Stoppable


def fetch_entry(
    entry: CatalogEntry, staging_dir: Path, cancel: threading.Event
) -> None:
    """Download `entry`'s manifest-named files into `staging_dir`, stopping
    with `DownloadCancelled` soon after `cancel` is set. What was received
    stays in staging, so the next call continues from it.

    Every path is re-validated here rather than trusted, so this entry point
    cannot widen the allow-patterns beyond what `ManifestFile` would have
    accepted (threat model B1).
    """
    # Imported at call time: `download.environment` must configure the HF
    # environment (telemetry off, metadata confined) before the client
    # loads, and huggingface_hub reads that environment at import.
    from huggingface_hub import (  # noqa: PLC0415 -- after download.environment has configured it; see above
        snapshot_download,  # pyright: ignore[reportUnknownVariableType] -- the Hub client's own signature leaves `tqdm_class` and `user_agent` unparameterised
    )

    snapshot_download(
        repo_id=entry.source.hf_repo,
        revision=entry.source.revision,
        token=False,
        local_dir=str(staging_dir),
        # Exact relative paths, not glob patterns: `model_file_path` keeps
        # them clean of wildcard characters.
        allow_patterns=[model_file_path(file.path) for file in entry.files],
        tqdm_class=_stoppable(cancel),
    )
