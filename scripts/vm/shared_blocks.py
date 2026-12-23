"""Shows that the drive's two inputs share no Block, so the second Narration cannot start on audio the first stored.

The Engine stores speech once per Block (content-addressed), so a second Narration with a Block in
common with the first would play that Block from storage. This cuts both inputs into Blocks the way the
Engine does, under every chunker budget the Catalog sets, and fails if any Block text appears in both.

    PYTHONPATH=ENGINE_SRC ENGINE_PYTHON shared_blocks.py CHECK_TEXT THESIS_HEAD CATALOG_MANIFEST

In the VM, with a build prepared: ENGINE_SRC is ~/rd/builds/NAME/usr/lib/Readily/engine/src, ENGINE_PYTHON is
~/rd/data/NAME/Readily/engine/bin/python (made by the app's first launch) and the manifest is
~/rd/builds/NAME/usr/lib/Readily/catalog/manifest.json.
"""
import json
import sys
from pathlib import Path

from readily_engine.catalog import Tunables
from readily_engine.chunking import chunk


def tunables(node):
    """Every distinct chunker setting in the Catalog manifest."""
    if isinstance(node, dict):
        if "chunk_budget_chars" in node:
            yield node
        for v in node.values():
            yield from tunables(v)
    elif isinstance(node, list):
        for v in node:
            yield from tunables(v)


def main(first: str, second: str, manifest: str) -> int:
    texts = [Path(first).read_text(), Path(second).read_text()]
    settings = {json.dumps(t, sort_keys=True): t for t in tunables(json.loads(Path(manifest).read_text()))}
    failed = 0
    for t in settings.values():
        blocks = [{b.text for b in chunk(text, Tunables(**t)).blocks} for text in texts]
        shared = blocks[0] & blocks[1]
        failed += bool(shared)
        print(f"budget {t['chunk_budget_chars']}, first {t['first_block_chars']}: {len(blocks[0])} and {len(blocks[1])} Blocks, {len(shared)} shared")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
