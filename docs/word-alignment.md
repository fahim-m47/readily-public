# Word times

Each Block carries the time of every word it speaks. The player highlights
from these times and the Engine takes them from two sources, in this order.

1. **Spoken.** Kokoro and Kitten report the duration of every token they
   synthesize. A mapper walks those tokens against the Block text and
   produces word spans. ADR 0011 describes the mapping.
2. **Estimated.** Qwen, Chatterbox, Supertonic and any Block whose native
   mapping fails are given positions interpolated across the Block's
   speech, in proportion to word length.

Each word records which of the two produced it, so a client can tell a
measured time from a guess.

A forced aligner (wav2vec2) that gave a third, `matched` source was removed.
No setting chooses a timing source and no model is downloaded for timings.
An old data folder that still holds an aligner choice is unaffected: the
saved choice is ignored. Its downloaded model (about 378 MB) and any
partial download are deleted when the Engine starts.
