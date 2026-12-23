"""Make the reference WAV Export of the check text for each model.

    uv run --project engine python engine/tools/reference_exports.py \\
        --models-from DATA_DIR --out DIR [model ...]

Each model is narrated by a fresh Narrations service over a copy of the models
in DATA_DIR (which is never run against), and the whole Narration is taken as
one WAV through Export. With
no model named, every installed Catalog entry is made. Prints one
`sha256  file` line per Export, in `sha256sum` format.
"""

import argparse
import asyncio
import hashlib
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.narration.narrations import Narrations
from readily_engine.server.narration_wire import NarrateRequest
from readily_engine.server.serve import lazy_synthesizers
from readily_engine.store import ModelStore

FIXTURES = Path(__file__).parents[1] / "tests" / "fixtures" / "narration"


def copy_models(source: Path, target: Path, entry: CatalogEntry) -> None:
    """Copy one entry's installed model from a data folder into `target`, so an
    Engine can run over it without ever touching the folder it came from. Only
    that entry's folder is copied: copying every model would pull them all into
    the page cache and hide the cold load from the first figure."""
    relative = Path("models") / entry.name / entry.tag
    if (source / relative).is_dir():
        shutil.copytree(source / relative, target / relative, dirs_exist_ok=True)


def export_check_text(
    models_from: Path, model_id: str, target: Path, fixture: str = "check-text.txt"
) -> bool:
    """Narrate the fixture text (the check text unless named) with a fresh
    Narrations service and Export it as one WAV at `target`; False if the model
    is not installed."""
    text = (FIXTURES / fixture).read_text(encoding="utf-8")
    catalog = load_manifest()
    entry = catalog.find(model_id)
    if entry is None:
        return False
    with tempfile.TemporaryDirectory(prefix="readily-reference-") as scratch:
        data = Path(scratch)
        copy_models(models_from, data, entry)
        if not (data / "models" / entry.name / entry.tag).is_dir():
            return False
        narrations = Narrations(
            home=data,
            catalog=catalog,
            synthesizers=lazy_synthesizers(ModelStore(data)),
            export_folder=data / "exports",
            clock=lambda: datetime.now(UTC),
        )

        async def run() -> Path:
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
            return await narrations.export(narration_id, "wav")

        shutil.copyfile(asyncio.run(run()), target)
        return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models-from", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--text",
        default="check-text.txt",
        help="a file of tests/fixtures/narration; its Exports are named MODEL-STEM.wav",
    )
    parser.add_argument("models", nargs="*")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    models = args.models or [entry.id for entry in load_manifest().models]
    for model_id in models:
        stem = "" if args.text == "check-text.txt" else f"-{Path(args.text).stem}"
        target = args.out / f"{model_id.replace(':', '-')}{stem}.wav"
        if export_check_text(args.models_from, model_id, target, args.text):
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            print(f"{digest}  {target.name}", flush=True)


if __name__ == "__main__":
    main()
