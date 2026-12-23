"""Fixtures every Engine test suite shares.

Two things lived in five and two copies respectively: the launch token and
its Authorization header, and a complete valid Catalog entry. Both are the
kind of literal that has to change everywhere at once — a new required field
on `CatalogEntry` used to mean editing two full entry literals — so they live
here once.
"""

import copy
import hashlib
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from readily_engine.catalog import CatalogEntry, Manifest, load_manifest
from readily_engine.generation import Synthesizer
from readily_engine.narration.narrations import Narrations

# A launch token of the right shape (32 hex characters, threat model B3).
TOKEN = "a" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}

# Small files with real hashes, so store and download tests verify for real.
FILES = {
    "model.onnx": b"onnx bytes that stand in for weights",
    "voices/pack.bin": b"voice pack bytes",
}

# One complete, valid Catalog entry: every field `CatalogEntry` requires,
# and the shape a curation PR would write. It names a model and an
# Architecture no registry holds, so a test that needs a real Architecture
# has to say which one rather than inheriting Kokoro's by default.
ENTRY: dict[str, Any] = {
    "name": "acme",
    "tag": "1m",
    "default_tag": True,
    "display_name": "Acme",
    "version": 1,
    "tier": "instant",
    "architecture": "fixture",
    "seeded": True,
    "license": "Apache-2.0",
    "copyright_notice": None,
    "ram_class_gb": 0.5,
    "source": {"hf_repo": "acme/voices", "revision": "0" * 40},
    "attribution": None,
    "files": [{"path": "model.onnx", "sha256": "a" * 64, "size_bytes": 12}],
    "voices": [{"id": "narrator", "name": "Narrator", "language": "en-US"}],
    "default_voice": "narrator",
    "tunables": {
        "chunk_budget_chars": 450,
        "first_block_chars": 150,
        "pause_sentence_ms": 80,
        "pause_paragraph_break_ms": 400,
    },
}

# One complete, valid Manifest around it.
MANIFEST: dict[str, Any] = {
    "default_model": "acme",
    "models": [ENTRY],
}


def revision(client: Any, **request: Any) -> str:
    """The revision a `PATCH /settings` names: the one `GET /settings` answers
    now. `request` is what the client needs to be let in, such as headers."""
    return client.get("/settings", **request).json()["revision"]


def entry_of(manifest: Manifest, entry_id: str) -> CatalogEntry:
    """The entry a test knows the Catalog holds, so a missing one fails there."""
    entry = manifest.find(entry_id)
    assert entry is not None, entry_id
    return entry


def entry_dict(**overrides: object) -> dict[str, Any]:
    """A copy of `ENTRY` with the given top-level fields replaced."""
    return {**copy.deepcopy(ENTRY), **overrides}


def make_entry(
    files: dict[str, bytes] | None = None, **overrides: object
) -> CatalogEntry:
    """A parsed entry. `files` replaces the file list with real SHA-256s of
    the given contents, so a store test can install what it declared."""
    if files is not None:
        overrides.setdefault(
            "files",
            [
                {
                    "path": path,
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size_bytes": len(content),
                }
                for path, content in files.items()
            ],
        )
    return CatalogEntry.model_validate(entry_dict(**overrides))


def writing_fetch(files: dict[str, bytes]):
    """A `Fetch` that writes `files` into staging instead of downloading."""

    def fetch(entry: CatalogEntry, staging_dir: Path) -> None:
        del entry
        for path, content in files.items():
            target = staging_dir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

    return fetch


def wait_until(predicate: Callable[[], object], timeout: float = 2.0) -> None:
    """Poll `predicate` until it holds, failing the test after `timeout`."""
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("condition was not reached")
        time.sleep(0.005)


_IDLE_HOMES: list[tempfile.TemporaryDirectory[str]] = []


def idle_narrations() -> Narrations:
    """A Narrations over a folder of its own, for the tests of everything but
    narrating. It never makes audio: nothing opens its streams."""
    home = tempfile.TemporaryDirectory(prefix="readily-idle-")
    _IDLE_HOMES.append(home)
    return Narrations(
        home=Path(home.name),
        catalog=load_manifest(),
        synthesizers=_no_synthesizer,
        export_folder=Path(home.name) / "exports",
        clock=lambda: datetime.now(UTC),
    )


def _no_synthesizer(_entry: CatalogEntry) -> Synthesizer:
    raise AssertionError("this test does not narrate")
