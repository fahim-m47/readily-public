"""Check spoken coordinates on both pinned exports over the 20-Block passage.

Run with `uv run --project engine python engine/tools/word_timings.py MODEL_ROOT`.
Uses already installed, hash-verified models; downloads nothing.
"""

import argparse
from pathlib import Path

from readily_engine.catalog import load_manifest
from readily_engine.generation import controls_for
from readily_engine.loading.styletts2 import StyleTTS2Synthesizer, kitten, kokoro
from readily_engine.narration.assembly import trim_range
from readily_engine.store import file_sha256
from readily_engine.timings import place_timings, word_spans

# The 20-Block passage the check narrates.
BLOCKS = (
    "The town of Harrow sat where the river slowed and widened, and for most "
    "of the year nothing much happened there. Boats came and went. The bakery "
    "opened at six. The clock on the church tower ran four minutes fast, and "
    "everyone had long since stopped correcting for it.",
    "Mara had lived on the hill road her whole life, in the same grey house "
    "with the same crooked gate. She knew the sound of every neighbour's "
    "door and could tell the time by which chimney was smoking. It was a "
    "small life, and she had never thought to want a larger one.",
    "That changed on a Tuesday in late October, when a letter arrived with no "
    "return address. The paper was thick and cream coloured, and the "
    "handwriting leaned hard to the right, as if the writer had been in a "
    "hurry or a temper. It was addressed to her by her full name.",
    "She read it standing in the hallway with her coat still on. Then she "
    "read it again, sitting down. The letter said that her aunt Iris, whom "
    "she had not seen in twenty years, had died, and had left her a house on "
    "the coast and everything in it.",
    "Mara did not remember much about Iris. A tall woman with silver rings on "
    "every finger, who laughed too loudly at dinner and once let her stay up "
    "past midnight to watch a meteor shower from the roof. After that summer "
    "there had been a falling out, and the visits stopped.",
    "The house was called Saltmarsh, and the solicitor's note gave directions "
    "that involved two trains, a bus, and a walk of about a mile along an "
    "unmarked track. Mara packed a single bag. She told the bakery she would "
    "be gone a week, and she locked the crooked gate behind her.",
    "The journey took most of a day. The second train was nearly empty, and "
    "she spent it watching fields give way to marsh and marsh give way to a "
    "flat silver line she slowly understood was the sea. She had not seen it "
    "since she was a child. It was bigger than she remembered.",
    "The bus driver knew the house. Everyone out there did, he said, though "
    "nobody went near it now. He dropped her at a bend in the road where the "
    "track began, wished her luck in a tone she could not quite read, and "
    "drove off before she could ask what he meant.",
    "Saltmarsh stood alone at the end of the track, three storeys of "
    "weathered stone with a slate roof and tall windows that caught the last "
    "of the light. The garden had gone wild. A rowing boat lay upside down "
    "in the long grass, its paint flaking to nothing.",
    "The key turned easily, which surprised her. Inside, the air was cold and "
    "smelled of salt and old paper. Dust sheets covered the furniture in the "
    "front room, and someone, not long ago, had left a single cup on the "
    "kitchen table, washed and turned upside down to dry.",
    "She found the study on the first floor. Books lined three walls, floor "
    "to ceiling, and a fourth wall was given over to maps, hand drawn and "
    "pinned in overlapping layers. Every one of them showed the same stretch "
    "of coast, and every one was different.",
    "On the desk lay a notebook, open, with a pen resting in the fold. The "
    "last entry was dated the week before Iris died. It read, in the same "
    "leaning hand as the letter: the tide will be right on the fourth. If "
    "she comes, she will know what to do.",
    "Mara sat down heavily in the desk chair. She did not know what to do. "
    "She did not know what the tide had to do with anything, or why her "
    "aunt, who had not written in two decades, had been so certain she would "
    "come. Outside, the light was going, and the wind was picking up.",
    "She slept badly, in a bed that was too soft, listening to the house "
    "settle and the sea work at the shingle below the garden. Twice she "
    "thought she heard footsteps on the stairs. Both times, when she made "
    "herself get up and look, there was no one there.",
    "Morning brought a clear sky and a low tide, and with them a kind of "
    "courage. She made tea in the cold kitchen, found a pair of boots by the "
    "back door that fit her almost exactly, and went out to see what the "
    "maps had been trying to say.",
    "The path down to the beach was steep and half washed away. At the "
    "bottom, the sand stretched out farther than seemed possible, wet and "
    "shining, and far out at the edge of it something dark stood up against "
    "the sky. A post, she thought at first. Then a mast.",
    "It was a boat, or what was left of one, sunk to its gunwales in the "
    "sand. The timbers were black with age. Someone had lashed a rope to the "
    "stump of the mast and run it back toward the shore, and the rope, "
    "unlike the boat, was new.",
    "She followed the rope. It led to a stake driven into the sand just above "
    "the tide line, and tied to the stake was a tin box, sealed with wax. "
    "Inside, wrapped in oilcloth, was a second notebook, and a photograph of "
    "two girls on a roof, squinting up at the night sky.",
    "Mara knew the photograph. She was the smaller of the two girls. The "
    "other was not Iris but a cousin she had somehow forgotten, a thin, "
    "serious child called Wren, who had been there that summer and then, "
    "after it, had never been mentioned again.",
    "She stood on the wet sand with the tide beginning to turn behind her and "
    "understood, slowly, that she had not been left a house. She had been "
    "left a question. And whatever the answer was, it had been waiting out "
    "here, at the edge of the map, for twenty years.",
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model_root", type=Path)
    args = parser.parse_args()
    manifest = load_manifest()
    for model_id, spec in (
        ("kokoro:82m", kokoro.SPEC),
        ("kitten-tts:15m", kitten.SPEC),
    ):
        entry = manifest.resolve(model_id)
        if entry is None:
            raise ValueError(f"{model_id} is not in the Catalog")
        root = args.model_root / entry.name / entry.tag
        for file in entry.files:
            if file_sha256(root / file.path) != file.sha256:
                raise ValueError(f"{model_id}: {file.path} does not match the Catalog")
        synth = StyleTTS2Synthesizer(root, spec)
        total = 0
        for ordinal, text in enumerate(BLOCKS):
            voice = entry.default_voice
            result = synth.synthesize(text, voice, controls_for(entry, voice, text))
            spans = [(t.start_char, t.end_char) for t in result.timings]
            if spans != word_spans(text):
                raise ValueError(f"{model_id} Block {ordinal}: incomplete raw timings")
            margin = entry.tunables.trim_margin_ms
            start, end = trim_range(
                result.pcm,
                result.sample_rate,
                lead_margin_ms=margin,
                tail_margin_ms=margin,
            )
            words = place_timings(
                result.timings,
                text=text,
                source_start=0,
                trim_start_sec=start / result.sample_rate,
                duration_sec=(end - start) / result.sample_rate,
                timeline_start_sec=0,
            )
            if any(w.provenance != "spoken" for w in words):
                raise ValueError(f"{model_id} Block {ordinal}: an estimated word")
            total += len(words)
            print(f"{model_id} Block {ordinal}: {len(words)} spoken words", flush=True)
        print(
            f"{model_id}: {len(BLOCKS)} Blocks, {total} spoken words, no estimates",
            flush=True,
        )


if __name__ == "__main__":
    main()
