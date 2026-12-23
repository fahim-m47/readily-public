"""Print where the chunker puts a mid-sentence join in the check text and in the
head of the mock thesis, for every Catalog entry's budgets.

    uv run --project engine python engine/tools/chunk_joins.py

A mid-sentence join is a Block whose boundary is `Boundary.MID_SENTENCE`: the
first Block cut at `first_block_chars`, a sentence cut by the waterfall, or a
window seam after an abbreviation. The refactor's Block files treat that join
differently from a sentence join, so the plan asks which inputs contain one.
"""

from pathlib import Path

from readily_engine.catalog import load_manifest
from readily_engine.chunking import Boundary, chunk

FIXTURES = Path(__file__).parents[1] / "tests" / "fixtures" / "narration"
HEAD_CHARS = 6000


def main() -> None:
    inputs = {
        "check text": (FIXTURES / "check-text.txt").read_text(encoding="utf-8"),
        f"first {HEAD_CHARS} characters of the thesis": (
            FIXTURES / "thesis-source.txt"
        ).read_text(encoding="utf-8")[:HEAD_CHARS],
    }
    for label, text in inputs.items():
        print(f"{label} ({len(text)} characters)")
        for entry in load_manifest().models:
            chunked = chunk(text, entry.tunables)
            joins = [
                (number, block)
                for number, block in enumerate(chunked.blocks)
                if block.boundary is Boundary.MID_SENTENCE
            ]
            budgets = (
                f"budget {entry.tunables.chunk_budget_chars}, "
                f"first block {entry.tunables.first_block_chars}"
            )
            print(
                f"  {entry.id:24} {budgets}: {len(chunked.blocks)} Blocks, "
                f"{len(joins)} mid-sentence"
            )
            for number, block in joins:
                lead = chunked.source[max(block.start, block.end - 40) : block.end]
                follow = chunked.source[block.end : block.end + 30]
                print(f"      Block {number} ends at {block.end}:")
                print(f"        ...{lead!r} | {follow!r}...")


if __name__ == "__main__":
    main()
