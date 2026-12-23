"""Kokoro's Block files, joined, are main's WAV Export of the check text.

Opt-in with the other real-model checks (`-m real_models`): it runs the real
weights. `READILY_REAL_MODELS_DIR` is a Readily data folder holding the
installed model (copied to a scratch folder first, never run against), and
`READILY_REFERENCE_EXPORTS` is the folder of Exports made on main by
`tools/reference_exports.py`. Either one missing skips the test.

Where a Block ends mid-sentence its file trims nothing at that seam, while
main trims 15 ms there. The two differ only inside that window. The join text
has two such seams; its test pins how far apart the two sides are there today,
so a later repair changes `JOIN_PEAK_DIFFERENCE` and nothing else.
"""

import asyncio
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from reference_exports import copy_models

from readily_engine.catalog import load_manifest
from readily_engine.chunking import Boundary, chunk
from readily_engine.narration.blockfile import read_block_pcm
from readily_engine.narration.narrations import FILES_FOLDER, Narrations
from readily_engine.server.narration_wire import NarrateRequest, SnapshotMessage
from readily_engine.server.serve import lazy_synthesizers
from readily_engine.store import ModelStore

pytestmark = pytest.mark.real_models

FIXTURES = Path(__file__).parent / "fixtures" / "narration"
MODEL = "kokoro:82m"
MODELS_FROM = os.environ.get("READILY_REAL_MODELS_DIR")
REFERENCES = os.environ.get("READILY_REFERENCE_EXPORTS")
# One step of a 24-bit sample, as a share of full scale.
ONE_STEP = 1 / (1 << 23)
# Main trims 15 ms at a mid-sentence seam; the Block files trim none.
SEAM_WINDOW_SEC = 0.015
JOIN_TEXT = "join-text.txt"
# The most the two sides may differ inside a mid-sentence seam, as a share of
# full scale. Measured on Kokoro: 0.234 and 0.281; today this is the size of
# main's 15 ms crossfade against the Block files' 3 ms fades with no overlap.
JOIN_PEAK_DIFFERENCE = 0.35


def joined_block_files(
    models_from: Path, data: Path, fixture: str = "check-text.txt"
) -> tuple[np.ndarray, int, list[int]]:
    """The fixture text narrated on the new path, its Block files joined, the
    sample rate, and the frame where each Block starts."""
    catalog = load_manifest()
    entry = catalog.find(MODEL)
    assert entry is not None
    copy_models(models_from, data, entry)
    narrations = Narrations(
        home=data,
        catalog=catalog,
        synthesizers=lazy_synthesizers(ModelStore(data)),
        export_folder=data / "exports",
        clock=lambda: datetime.now(UTC),
    )
    text = (FIXTURES / fixture).read_text(encoding="utf-8")

    async def run() -> tuple[str, int]:
        narration_id = await narrations.create(
            NarrateRequest(source=text, model=MODEL, voice=entry.default_voice)
        )
        count = 0
        async for message in await narrations.open_events(narration_id):
            if isinstance(message, SnapshotMessage):
                count = len(message.data.blocks)
            if message.event == "done":
                break
        return narration_id, count

    narration_id, count = asyncio.run(run())
    pieces: list[np.ndarray] = []
    rate = 0
    starts: list[int] = []
    frames = 0
    for n in range(count):
        path = data / FILES_FOLDER / narration_id / f"{n}.wav"
        pcm, rate = read_block_pcm(path.read_bytes())
        starts.append(frames)
        frames += len(pcm)
        pieces.append(pcm)
    return np.concatenate(pieces), rate, starts


@pytest.mark.skipif(
    not MODELS_FROM or not REFERENCES,
    reason="needs READILY_REAL_MODELS_DIR and READILY_REFERENCE_EXPORTS",
)
def test_kokoro_block_files_joined_match_the_export_on_main() -> None:
    reference_path = Path(REFERENCES or "") / "kokoro-82m.wav"
    if (
        not (Path(MODELS_FROM or "") / "models").is_dir()
        or not reference_path.is_file()
    ):
        pytest.skip("no installed model or no reference Export")
    with tempfile.TemporaryDirectory(prefix="readily-parity-") as scratch:
        joined, rate, starts = joined_block_files(
            Path(MODELS_FROM or ""), Path(scratch)
        )
    reference, reference_rate = read_block_pcm(reference_path.read_bytes())
    assert rate == reference_rate
    seam_frames = round(SEAM_WINDOW_SEC * rate)
    # The seams differ by up to 15 ms in length too, so compare Block by Block
    # from the start of the file until the lengths part, and report them.
    difference = np.abs(joined[: len(reference)] - reference[: len(joined)])
    outside = difference.copy()
    for start in starts[1:]:
        outside[max(0, start - seam_frames) : start + seam_frames] = 0
    print(
        f"frames joined={len(joined)} reference={len(reference)} "
        f"largest difference outside seams={outside.max() / ONE_STEP:.2f} steps, "
        f"overall={difference.max() / ONE_STEP:.2f} steps"
    )
    assert len(joined) == len(reference)
    assert outside.max() <= ONE_STEP


@pytest.mark.skipif(
    not MODELS_FROM or not REFERENCES,
    reason="needs READILY_REAL_MODELS_DIR and READILY_REFERENCE_EXPORTS",
)
def test_kokoro_joined_files_differ_from_the_export_only_at_joins() -> None:
    reference_path = Path(REFERENCES or "") / "kokoro-82m-join-text.wav"
    if (
        not (Path(MODELS_FROM or "") / "models").is_dir()
        or not reference_path.is_file()
    ):
        pytest.skip("no installed model or no reference Export of the join text")
    entry = load_manifest().find(MODEL)
    assert entry is not None
    text = (FIXTURES / JOIN_TEXT).read_text(encoding="utf-8")
    boundaries = [block.boundary for block in chunk(text, entry.tunables).blocks]
    with tempfile.TemporaryDirectory(prefix="readily-parity-") as scratch:
        joined, rate, starts = joined_block_files(
            Path(MODELS_FROM or ""), Path(scratch), JOIN_TEXT
        )
    reference, reference_rate = read_block_pcm(reference_path.read_bytes())
    assert rate == reference_rate
    overlap = round(SEAM_WINDOW_SEC * rate)
    # A Block's end is a mid-sentence join when main blends it into the next.
    joins = [
        start
        for start, boundary in zip(starts[1:], boundaries, strict=False)
        if boundary is Boundary.MID_SENTENCE
    ]
    assert len(joins) == 2
    # Each join makes main's audio shorter by the overlap it blends.
    assert len(joined) - len(reference) == overlap * len(joins)
    # Where main's frame i lies in the joined file, and where main blends.
    index = np.arange(len(reference))
    shifted = np.zeros(len(reference), dtype=int)
    blending = np.zeros(len(reference), dtype=bool)
    for number, join in enumerate(joins):
        blend_start = join - overlap * (number + 1)
        blending[blend_start : blend_start + overlap] = True
        shifted[blend_start + overlap :] = overlap * (number + 1)
        shifted[blend_start : blend_start + overlap] = overlap * number
    difference = np.abs(reference - joined[index + shifted])
    print(
        f"frames joined={len(joined)} reference={len(reference)} "
        f"outside joins={difference[~blending].max() / ONE_STEP:.2f} steps, "
        f"at joins={difference[blending].max():.3f} of full scale"
    )
    # float32 differences of two 24-bit values one step apart round a hair over.
    assert difference[~blending].max() <= ONE_STEP * 1.001
    assert difference[blending].max() <= JOIN_PEAK_DIFFERENCE
