"""The Engine downloads exactly the files the manifest names, at the pinned
revision (threat model B1) — never "the whole repo".

huggingface_hub is faked through `sys.modules`, so these tests exercise the
call the Engine would make without importing the real client or touching
the network.
"""

import os
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from conftest import FILES, make_entry

from readily_engine.download.environment import configure_hf_environment
from readily_engine.download.fetch import DownloadCancelled, fetch_entry
from readily_engine.loading import qwen3
from readily_engine.loading.mlx_lane import MlxSynthesizer


@pytest.fixture
def snapshot_calls(monkeypatch):
    calls: list[dict] = []
    fake_hub = types.ModuleType("huggingface_hub")

    def snapshot_download(**kwargs):
        calls.append(kwargs)

    fake_hub.snapshot_download = snapshot_download  # pyright: ignore[reportAttributeAccessIssue] -- the fake module grows what is imported from it
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)
    return calls


def test_fetch_asks_for_exactly_the_manifest_files(snapshot_calls, tmp_path: Path):
    entry = make_entry(FILES)

    fetch_entry(entry, tmp_path / "staging", Event())

    (call,) = snapshot_calls
    assert call["allow_patterns"] == ["model.onnx", "voices/pack.bin"]


def test_fetch_pins_the_immutable_revision(snapshot_calls, tmp_path: Path):
    entry = make_entry(FILES)

    fetch_entry(entry, tmp_path / "staging", Event())

    (call,) = snapshot_calls
    assert call["repo_id"] == "acme/voices"
    assert call["revision"] == "0" * 40


def test_fetch_lands_in_the_given_staging_directory(snapshot_calls, tmp_path: Path):
    entry = make_entry(FILES)

    fetch_entry(entry, tmp_path / "staging", Event())

    (call,) = snapshot_calls
    assert call["token"] is False
    assert call["local_dir"] == str(tmp_path / "staging")


def test_fetch_does_not_inherit_offline_mode_or_wait_for_a_model_load(
    monkeypatch, tmp_path: Path
):
    constants = SimpleNamespace(HF_HUB_OFFLINE=False)
    constants.is_offline_mode = lambda: constants.HF_HUB_OFFLINE
    fake_hub = types.ModuleType("huggingface_hub")
    fake_hub.constants = constants  # pyright: ignore[reportAttributeAccessIssue] -- the fake module grows what is imported from it
    load_entered = Event()
    release_load = Event()
    download_started = Event()
    fetch_entered = Event()
    offline_values: list[bool] = []

    def snapshot_download(**_kwargs):
        offline_values.append(constants.is_offline_mode())
        fetch_entered.set()

    fake_hub.snapshot_download = snapshot_download  # pyright: ignore[reportAttributeAccessIssue] -- the fake module grows what is imported from it
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}")

    def load(_path):
        load_entered.set()
        assert release_load.wait(timeout=1)
        return object()

    entry = make_entry(FILES)

    def download():
        download_started.set()
        fetch_entry(entry, tmp_path / "staging", Event())

    with ThreadPoolExecutor(max_workers=2) as pool:
        loading = pool.submit(
            MlxSynthesizer,
            model_dir,
            generate=qwen3.generate,
            runaway_seconds=qwen3.runaway_seconds,
            model_factory=load,  # pyright: ignore[reportArgumentType] -- a model stand-in
        )
        assert load_entered.wait(timeout=1)
        downloading = pool.submit(download)
        assert download_started.wait(timeout=1)
        fetch_finished_while_loading = fetch_entered.wait(timeout=0.2)
        release_load.set()
        loading.result(timeout=1)
        downloading.result(timeout=1)

    assert fetch_finished_while_loading is True
    assert offline_values == [False]


def test_a_download_in_flight_stops_once_cancelled(monkeypatch, tmp_path: Path):
    """`snapshot_download` reports each received chunk to the bar it is given;
    that is where a cancel reaches it."""
    fake_hub = types.ModuleType("huggingface_hub")

    def snapshot_download(**kwargs):
        bar = kwargs["tqdm_class"](total=100, disable=True)
        bar.update(10)
        cancel.set()
        bar.update(10)

    fake_hub.snapshot_download = snapshot_download  # pyright: ignore[reportAttributeAccessIssue] -- the fake module grows what is imported from it
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)
    cancel = Event()

    with pytest.raises(DownloadCancelled):
        fetch_entry(make_entry(FILES), tmp_path / "staging", cancel)


def test_cancel_stops_a_download_whose_backend_would_swallow_the_stop(
    monkeypatch, tmp_path: Path
):
    """With Xet on, the Hub reports progress from Rust, which logs and drops
    the exception the bar raises, so the file keeps downloading. The fake
    reports the way the real client does for each setting; the Engine's
    environment must pick the one where the stop reaches the download."""
    # configure_hf_environment writes os.environ; set each variable first so
    # monkeypatch restores it.
    for var in (
        "HF_HUB_DISABLE_XET",
        "HF_HOME",
        "HF_HUB_DISABLE_TELEMETRY",
        "HF_HUB_DISABLE_PROGRESS_BARS",
    ):
        monkeypatch.setenv(var, "")
    configure_hf_environment(tmp_path)
    fake_hub = types.ModuleType("huggingface_hub")

    def snapshot_download(**kwargs):
        bar = kwargs["tqdm_class"](total=100, disable=True)

        def report():
            # Rust's caller: the exception is logged, never re-raised.
            with suppress(DownloadCancelled):
                bar.update(10)

        if os.environ.get("HF_HUB_DISABLE_XET") == "1":
            bar.update(10)
        else:
            reporter = Thread(target=report)
            reporter.start()
            reporter.join()

    fake_hub.snapshot_download = snapshot_download  # pyright: ignore[reportAttributeAccessIssue] -- the fake module grows what is imported from it
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)
    cancel = Event()
    cancel.set()

    with pytest.raises(DownloadCancelled):
        fetch_entry(make_entry(FILES), tmp_path / "staging", cancel)
