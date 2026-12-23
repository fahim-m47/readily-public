"""The Catalog file is read once, at start, and an entry the Engine may not
ship stops the start with a message that names it.

These tests read the committed `catalog/manifest.json` and copies of it with
one entry spoiled, through `load_manifest` and `GET /models`, so they hold
however the file's schema is arranged.
"""

import copy
import hashlib
import json
from pathlib import Path

import pytest
from conftest import AUTH, TOKEN, idle_narrations
from fastapi.testclient import TestClient

from readily_engine.catalog import MANIFEST_PATH, load_manifest
from readily_engine.loading.registry import REGISTRY
from readily_engine.server.app import create_app
from readily_engine.store import ModelStore

LISTING = Path(__file__).parent / "fixtures" / "models_listing.json"


def spoiled_catalog(tmp_path: Path, entry_id: str, **changes: object) -> Path:
    """A copy of the committed file in which one entry has `changes` applied;
    a value of `...` removes the field."""
    raw = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    entry = next(m for m in raw["models"] if f"{m['name']}:{m['tag']}" == entry_id)
    for field, value in changes.items():
        if value is ...:
            del entry[field]
        else:
            entry[field] = value
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path


def test_every_committed_entry_loads_and_names_an_architecture_the_engine_has():
    entries = load_manifest().models

    assert len(entries) == 9
    for entry in entries:
        assert entry.architecture in REGISTRY, entry.id


@pytest.mark.parametrize("licence", ["GPL-3.0", "CC-BY-NC-4.0", "Apache 2.0", ""])
def test_an_entry_on_no_allowed_licence_stops_the_load_and_is_named(
    tmp_path: Path, licence: str
):
    path = spoiled_catalog(tmp_path, "supertonic:99m", license=licence)

    with pytest.raises(ValueError) as refused:
        load_manifest(path)

    message = str(refused.value)
    assert "supertonic:99m" in message
    assert "licen" in message
    assert "kokoro:82m" not in message


def test_a_licence_is_one_string_on_the_entry_and_a_missing_one_is_refused(
    tmp_path: Path,
):
    path = spoiled_catalog(tmp_path, "kokoro:82m", license=...)

    with pytest.raises(ValueError, match=r"kokoro:82m.*license"):
        load_manifest(path)


@pytest.mark.parametrize(
    "sha256", [..., "", "a" * 63, "A" * 64, "g" * 64, hashlib.md5(b"").hexdigest()]
)
def test_a_file_with_a_missing_or_malformed_sha256_stops_the_load_and_is_named(
    tmp_path: Path, sha256: object
):
    raw = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    entry = next(m for m in raw["models"] if m["name"] == "kitten-tts")
    files = copy.deepcopy(entry["files"])
    if sha256 is ...:
        del files[0]["sha256"]
    else:
        files[0]["sha256"] = sha256
    path = spoiled_catalog(tmp_path, "kitten-tts:15m", files=files)

    with pytest.raises(ValueError) as refused:
        load_manifest(path)

    assert "kitten-tts:15m" in str(refused.value)
    assert files[0]["path"] in str(refused.value)


def test_a_catalog_with_two_spoiled_entries_names_both(tmp_path: Path):
    path = spoiled_catalog(tmp_path, "kokoro:82m", license="GPL-3.0")
    raw = json.loads(path.read_text(encoding="utf-8"))
    next(m for m in raw["models"] if m["name"] == "voxcpm2")["license"] = "GPL-2.0"
    path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValueError) as refused:
        load_manifest(path)

    assert "kokoro:82m" in str(refused.value)
    assert "voxcpm2:2b" in str(refused.value)


def listing_digest(model: object) -> str:
    canonical = json.dumps(
        model, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def test_the_reader_sees_every_model_voice_dial_and_licence_as_before(tmp_path: Path):
    """`GET /models` on an empty store, pinned from the code before the Catalog
    file was reshaped: one digest of each entry's whole answer, so a changed
    voice, dial, size or licence text names the entry it changed."""
    app = create_app(
        narrations=idle_narrations(),
        token=TOKEN,
        store=ModelStore(tmp_path),
        backends=frozenset({"onnxruntime", "mlx-audio"}),
    )
    response = TestClient(app).get("/models", headers=AUTH)
    pinned = json.loads(LISTING.read_text(encoding="utf-8"))
    payload = response.json()

    assert response.status_code == 200
    assert payload["defaultModelId"] == pinned["defaultModelId"]
    assert payload["defaultFastModelId"] == pinned["defaultFastModelId"]
    assert {m["id"]: listing_digest(m) for m in payload["models"]} == pinned["models"]
