# ADR 0019: One WAV per Block, served over HTTP, played by one webview player

Status: accepted (2026-12-21) · Supersedes the playback half of [ADR 0002](0002-chunking-playback-pipeline.md), [ADR 0004](0004-engine-owned-sqlite-flac-storage.md), the Segment half of [ADR 0015](0015-segment-and-export-encoding-off-darwin.md) and one sentence of [ADR 0010](0010-audiostretchy-for-playback-speed.md)

The first design had the Engine own the audio device: a worker made Segments, a feeder assembled them into a ring, a PortAudio callback played them, and a stream of snapshots told the webview where the playhead was. Two paths to narrate grew out of it, and the Engine carried a device, a resampler, FLAC, a Segment cache and a worker with retries. Playback could not be tested without a sound card.

## The decisions

1. **The Engine writes one WAV per Block** (`narrations/<id>/<n>.wav`, 24-bit mono at the model's rate, speech then authored pause) and records the Narration in `narrations.db`. A Block is made once; a Block the model cannot make is `failed` and left out, and the producer never tries it twice.
2. **The Engine serves the file; the webview plays it.** `GET /narrations/{id}/blocks/{n}?speed=` returns the file, stretched by the Engine for that speed when it is not 1. One player in the webview owns the playhead and the cursor; the Engine saves the cursor it is sent and owns no audio device.
3. **Progress is a stream per open Narration** (`snapshot`, `block`, `done`), not a global one. The Engine makes Blocks while a stream is open, for the newest open Narration.
4. **Export joins the Block files.** WAV everywhere; AAC/M4A where `afconvert` ships. FLAC, the Segment cache, the resampler for the device, `sounddevice`, `miniaudio` and `scipy` leave the Engine (`sounddevice` and `miniaudio` stay in the lockfile only through the mlx-audio metadata override, [ADR 0007](0007-license-policy-exceptions-engine-tree.md)).
5. **Retention applies to Block files.** A dropped Narration stays in History and makes its audio again when opened.
6. **An older `readily.db` and `segments/` folder are left on disk.** Nothing converts or deletes them, and History does not carry over. The one thing read from `readily.db` is its settings row (Voice Model, Voice, speed, each Voice's saved dials, clean-up policy), copied once when `narrations.db` is first made; a value the new build refuses falls back to its default alone.

## Cost

On Linux the webview player leaves short gaps between Blocks (10 to 730 ms measured in the test VM). The owner chose this over a native player; see "Known issue accepted with PR 2" in the refactor baseline (`git show b76c589:docs/refactor-baseline.md`; the file has since been retired).
