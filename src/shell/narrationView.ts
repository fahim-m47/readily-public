// What the shell derives from one Narration's event stream. The player owns
// the playback state; the stream view below is the Engine's own data, kept so
// the words, their times and the failed Blocks can be drawn, because the
// player's records of them are private. Everything else here is computed from
// the two and nothing is stored twice.

import type { Highlight, PlayerState } from "../player/player";
import type { BlockInfo, Cursor, StreamMessage } from "../engine/wire";

export interface Stream {
  source: string;
  blocks: readonly BlockInfo[];
  done: boolean;
}

// Folds one stream message into the view. A block message replaces the state
// of the Block of the same number; one that arrives before the snapshot is dropped, since
// the Engine always sends the snapshot first.
export const applyMessage = (
  stream: Stream | null,
  message: StreamMessage,
): Stream | null => {
  if (message.event === "snapshot") {
    return {
      source: message.data.narration.source,
      blocks: message.data.blocks,
      done: false,
    };
  }
  if (stream === null) return null;
  if (message.event === "done") return { ...stream, done: true };
  return {
    ...stream,
    blocks: stream.blocks.map((block) =>
      block.n === message.data.n ? { ...block, state: message.data.state } : block,
    ),
  };
};

// Characters of speech a second stands in for a Block not yet made, until
// some Block has been: the Engine's own prior (`player/readiness.ts`).
const PRIOR_CHARACTERS_PER_SECOND = 15.5;

// A Block's length at 1x: its speech and the pause after it. A Block not yet
// made is projected at the pace the made ones came out at, so the track runs
// the Narration's whole length; a failed one is nothing, which the player skips.
const lengthOf = (block: BlockInfo, secPerChar: number) => {
  switch (block.state.kind) {
    case "ready":
      return block.state.speechSec + block.state.pauseSec;
    case "failed":
      return 0;
    case "pending":
    case "making":
      return (block.end - block.start) * secPerChar;
  }
};

// Seconds of audio a character came to in the Blocks made so far.
const secPerCharOf = (stream: Stream) => {
  let seconds = 0;
  let characters = 0;
  for (const { state, start, end } of stream.blocks) {
    if (state.kind === "ready") {
      seconds += state.speechSec + state.pauseSec;
      characters += end - start;
    }
  }
  return characters > 0 ? seconds / characters : 1 / PRIOR_CHARACTERS_PER_SECOND;
};

// The Narration's length at 1x, projected over the Blocks not made yet.
export const totalSec = (stream: Stream) => {
  const secPerChar = secPerCharOf(stream);
  return stream.blocks.reduce((total, block) => total + lengthOf(block, secPerChar), 0);
};

// Where the player is on the Narration's 1x timeline: at the highlighted word
// once one is lit. Before that, at the place a paused player holds (a reopened
// Narration lights no word until it plays), or else at the start of the Block
// it is in, or 0 when it is in none.
export const positionSec = (
  stream: Stream,
  highlight: Highlight | null,
  state: PlayerState,
) => {
  const at =
    highlight !== null
      ? { block: highlight.block, offsetSec: highlight.span.startSec }
      : state.kind === "paused"
        ? { block: state.block, offsetSec: state.offsetSeconds }
        : "block" in state
          ? { block: state.block, offsetSec: 0 }
          : null;
  if (at === null) return 0;
  const secPerChar = secPerCharOf(stream);
  let before = 0;
  for (const block of stream.blocks) {
    if (block.n >= at.block) break;
    before += lengthOf(block, secPerChar);
  }
  return before + at.offsetSec;
};

// The Cursor a position on the 1x timeline falls at, or `null` for a Narration
// with no Block. A position inside a Block not made yet lands at that Block's
// start, where the Engine makes it next; one past the end lands at the end of
// the last Block that did not fail.
export const cursorAt = (stream: Stream, sec: number): Cursor | null => {
  const secPerChar = secPerCharOf(stream);
  let before = 0;
  let last: BlockInfo | null = null;
  for (const block of stream.blocks) {
    const length = lengthOf(block, secPerChar);
    if (length === 0) continue;
    if (sec < before + length) {
      return block.state.kind === "ready"
        ? { block: block.n, offsetSec: Math.max(0, sec - before) }
        : { block: block.n, offsetSec: 0 };
    }
    before += length;
    last = block;
  }
  if (last === null) return null;
  return last.state.kind === "ready"
    ? { block: last.n, offsetSec: last.state.speechSec }
    : { block: last.n, offsetSec: 0 };
};

// Seconds of audio made past the playhead before the first Block that is not
// ready, in listening time at `speed`.
const readyAheadSec = (
  stream: Stream,
  highlight: Highlight | null,
  speed: number,
) => {
  const from = highlight?.block ?? stream.blocks.at(0)?.n ?? 0;
  let ahead = 0;
  for (const block of stream.blocks) {
    if (block.n < from) continue;
    if (block.state.kind !== "ready") break;
    ahead += lengthOf(block, 0);
  }
  return Math.max(0, ahead - (highlight?.span.startSec ?? 0)) / speed;
};

// The measurements readout. `firstAudioSec` is the session's, from the click
// to the first sample reaching the speaker, and `null` until then.
export interface Readout {
  audioSecondsPerSecond: number | null;
  readyAheadSec: number;
  making: number | null;
  blocks: number;
  failed: number;
  firstAudioSec: number | null;
}

// The throughput counts each made Block's pause as audio, as the start rule's
// pace does, so the figure explains why playback started when it did.
export const readoutOf = (
  stream: Stream,
  highlight: Highlight | null,
  speed: number,
  firstAudioSec: number | null,
): Readout => {
  let audio = 0;
  let made = 0;
  for (const { state } of stream.blocks) {
    if (state.kind === "ready" && state.madeInSec > 0) {
      audio += state.speechSec + state.pauseSec;
      made += state.madeInSec;
    }
  }
  return {
    audioSecondsPerSecond: made > 0 ? audio / made : null,
    readyAheadSec: readyAheadSec(stream, highlight, speed),
    making: stream.blocks.find((block) => block.state.kind === "making")?.n ?? null,
    blocks: stream.blocks.length,
    failed: stream.blocks.filter((block) => block.state.kind === "failed").length,
    firstAudioSec,
  };
};

// Whole seconds up to two minutes, whole minutes after: "about 340 seconds"
// is a sum to do, "about 6 minutes" is a wait.
const seconds = (count: number) => {
  if (count >= 120) return `${String(Math.round(count / 60))} minutes`;
  return count === 1 ? "1 second" : `${String(count)} seconds`;
};

// The wait before playback starts or picks up, in the player's own figures:
// the audio ready ahead and the estimate until the start rule passes, which
// is null while no Block has been timed. The Play now button beside it
// starts without waiting for the rule.
export const waitLine = (
  state: Extract<PlayerState, { kind: "preparing" | "buffering" }>,
) => {
  const ready = Math.round(state.readySeconds);
  const have = ready > 0 ? `${seconds(ready)} ready` : "Nothing ready yet";
  const eta = state.etaSeconds === null ? null : seconds(Math.max(1, Math.round(state.etaSeconds)));
  if (state.kind === "preparing") {
    return eta === null ? `${have}.` : `${have}, about ${eta} until it starts.`;
  }
  const lead = "Waiting for the next part to be made.";
  return eta === null
    ? `${lead} It will pick up on its own.`
    : `${lead} ${have}, about ${eta} until it picks up on its own.`;
};

// What a screen reader is told of the wait, which is only which wait it is:
// the figures in `waitLine` change every second and are for the eye.
export const waitAnnouncement = (
  state: Extract<PlayerState, { kind: "preparing" | "buffering" }>,
) =>
  state.kind === "preparing"
    ? "Getting the words ready."
    : "Waiting for the next part to be made.";

// What the transport shows, from the player's state alone. A Narration whose
// Blocks all played is `finished`; one the Engine could not make is `failed`.
export type Phase = "preparing" | "playing" | "paused" | "finished" | "failed";

export const phaseOf = (state: PlayerState): Phase | null => {
  switch (state.kind) {
    case "idle":
      return null;
    case "preparing":
    case "buffering":
      return "preparing";
    case "playing":
      return "playing";
    case "paused":
      return "paused";
    case "ended":
      return "finished";
    case "failed":
      return "failed";
  }
};
