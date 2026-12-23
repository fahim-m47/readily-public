"""Pin what each installed model makes for the check text, Block by Block.

    uv run --project engine python engine/tools/block_pins.py \\
        --models-from DATA_DIR --out FILE [--wavs DIR] [model ...]

Each model is narrated by a fresh Narrations service over a copy of the models
in DATA_DIR (which is never run against). The JSON written to FILE holds, per
model, every Block's WAV sha256 as the player would fetch it at 1x and the
Block's word times, so a rewrite behind the Synthesizer protocol can show that
the reader hears and sees the same. With no model named, every installed
Catalog entry is made. With --wavs, each Block's WAV is also kept in DIR so two
runs can be compared sample by sample where the bytes differ.
"""

import argparse
import asyncio
import hashlib
import json
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import TypedDict

from reference_exports import FIXTURES, copy_models

from readily_engine.catalog import load_manifest
from readily_engine.narration.narrations import Narrations
from readily_engine.server.narration_wire import NarrateRequest
from readily_engine.server.serve import lazy_synthesizers
from readily_engine.store import ModelStore


class BlockPin(TypedDict):
    """One Block's audio digest and the Words placed over it."""

    n: int
    state: str
    wav_sha256: str
    words: list[list[int | float | bool]]


class ModelPins(TypedDict):
    """The Blocks of the check text narrated with one Voice."""

    voice: str
    blocks: list[BlockPin]


def pin_model(models_from: Path, model_id: str, wavs: Path | None) -> ModelPins | None:
    """The Blocks of the check text narrated with `model_id`'s default Voice, or
    None if the model is not installed."""
    catalog = load_manifest()
    entry = catalog.find(model_id)
    if entry is None:
        return None
    text = (FIXTURES / "check-text.txt").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="readily-pins-") as scratch:
        data = Path(scratch)
        copy_models(models_from, data, entry)
        if not (data / "models" / entry.name / entry.tag).is_dir():
            return None
        narrations = Narrations(
            home=data,
            catalog=catalog,
            synthesizers=lazy_synthesizers(ModelStore(data)),
            export_folder=data / "exports",
            clock=lambda: datetime.now(UTC),
        )

        async def run() -> ModelPins:
            narration_id = await narrations.create(
                NarrateRequest(
                    source=text,
                    model=model_id,
                    voice=entry.default_voice,
                )
            )
            async for message in await narrations.open_events(narration_id):
                if message.event == "done":
                    break
            blocks: list[BlockPin] = []
            for block in narrations.store.blocks(narration_id):
                wav = (await narrations.block_audio(narration_id, block.n, 1.0)).wav
                if wavs is not None:
                    wavs.mkdir(parents=True, exist_ok=True)
                    stem = model_id.replace(":", "-")
                    (wavs / f"{stem}-{block.n}.wav").write_bytes(wav)
                stored = narrations.store.block(narration_id, block.n)
                if stored is None:
                    raise ValueError(f"Block {block.n} vanished from the store")
                words = stored.words
                blocks.append(
                    {
                        "n": block.n,
                        "state": block.state,
                        "wav_sha256": hashlib.sha256(wav).hexdigest(),
                        "words": [
                            [w.start, w.end, w.start_sec, w.end_sec, w.measured]
                            for w in words
                        ],
                    }
                )
            return {"voice": entry.default_voice, "blocks": blocks}

        pinned = asyncio.run(run())
        shutil.rmtree(data / "files", ignore_errors=True)
        return pinned


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models-from", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--wavs", type=Path)
    parser.add_argument("models", nargs="*")
    args = parser.parse_args()
    models = args.models or [entry.id for entry in load_manifest().models]
    pins: dict[str, ModelPins] = {}
    for model_id in models:
        if (pinned := pin_model(args.models_from, model_id, args.wavs)) is not None:
            pins[model_id] = pinned
            print(f"{model_id}: {len(pinned['blocks'])} Blocks", flush=True)
    args.out.write_text(json.dumps(pins, indent=1, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
