"""Print the Engine's OpenAPI document as JSON, for scripts/api-types.sh.

The Engine serves no OpenAPI route, so the document is built here from the
app object alone. A scratch data folder keeps it away from the real one.
"""

import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from readily_engine.catalog import CatalogEntry, load_manifest
from readily_engine.generation import Synthesizer


def _never_narrates(_entry: CatalogEntry) -> Synthesizer:
    raise RuntimeError("the OpenAPI document is built without narrating")


def main() -> None:
    with tempfile.TemporaryDirectory() as scratch:
        os.environ["READILY_DATA_DIR"] = scratch
        # Imported here because the data folder above has to be set first.
        from readily_engine.narration.narrations import Narrations
        from readily_engine.server.app import create_app

        narrations = Narrations(
            home=Path(scratch),
            catalog=load_manifest(),
            synthesizers=_never_narrates,
            export_folder=Path(scratch),
            clock=lambda: datetime.now(UTC),
        )
        app = create_app(token="x" * 32, narrations=narrations)
        json.dump(app.openapi(), sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")


if __name__ == "__main__":
    main()
