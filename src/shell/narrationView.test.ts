import { expect, test } from "vitest";
import type { BlockInfo, StreamMessage } from "../engine/wire";
import {
  applyMessage,
  cursorAt,
  positionSec,
  readoutOf,
  totalSec,
  waitLine,
  type Stream,
} from "./narrationView";

const ready = (n: number, speechSec: number, madeInSec: number): BlockInfo => ({
  n,
  start: n * 10,
  end: n * 10 + 10,
  boundary: "sentence",
  state: { kind: "ready", speechSec, pauseSec: 0.5, madeInSec, words: [] },
});

// What the Engine sent for a three-Block Narration: two made, one being made,
// then a fourth that failed.
const recorded = (): Stream => {
  const snapshot: StreamMessage = {
    event: "snapshot",
    data: {
      narration: {
        id: "n-1",
        source: "x".repeat(40),
        model: "kokoro:82m",
        voice: "af_heart",
        controls: {},
        createdAt: "2026-01-01T00:00:00Z",
        cursor: { block: 0, offsetSec: 0 },
      },
      blocks: [
        ready(0, 4, 1),
        { n: 1, start: 10, end: 20, boundary: "sentence", state: { kind: "making" } },
        { n: 2, start: 20, end: 30, boundary: "sentence", state: { kind: "pending" } },
        { n: 3, start: 30, end: 40, boundary: "sentence", state: { kind: "pending" } },
      ],
    },
  };
  const messages: StreamMessage[] = [
    snapshot,
    { event: "block", data: { n: 1, state: ready(1, 6, 2).state } },
    { event: "block", data: { n: 2, state: { kind: "making" } } },
    { event: "block", data: { n: 3, state: { kind: "failed", message: "no audio" } } },
  ];
  const stream = messages.reduce<Stream | null>(applyMessage, null);
  if (stream === null) throw new Error("the recording has no snapshot");
  return stream;
};

test("the readout reports throughput, the Block being made, the counts and the first audio", () => {
  const readout = readoutOf(recorded(), null, 1, 0.8);

  // 11 s of audio, the speech and the 0.5 s pause after each Block, made in 3 s
  // of synthesis: the figure the start rule's pace is made of.
  expect(readout.audioSecondsPerSecond).toBeCloseTo(11 / 3);
  expect(readout.making).toBe(2);
  expect(readout.blocks).toBe(4);
  expect(readout.failed).toBe(1);
  expect(readout.firstAudioSec).toBe(0.8);
});

test("seconds ready ahead count the made Blocks past the playhead, at the listening speed", () => {
  const stream = recorded();
  const word = { start: 0, end: 3, startSec: 1, endSec: 1.4, measured: true };

  // Block 0 and 1 hold 4.5 + 6.5 = 11 s at 1x; the playhead is 1 s in.
  expect(readoutOf(stream, { block: 0, word: 0, span: word }, 2, null).readyAheadSec).toBe(5);
});

test("the track runs the whole Narration, and a position in a Block not made lands at that Block's start", () => {
  const stream = recorded();

  // Blocks 0 and 1 made (4.5 s and 6.5 s over 10 characters each); block 2 is
  // being made, block 3 failed: block 2 is projected at the made pace.
  expect(totalSec(stream)).toBeCloseTo(11 + 10 * (11 / 20), 9);
  expect(cursorAt(stream, 5)).toEqual({ block: 1, offsetSec: 0.5 });
  expect(cursorAt(stream, 12)).toEqual({ block: 2, offsetSec: 0 });
  expect(cursorAt(stream, 99)).toEqual({ block: 2, offsetSec: 0 });
  expect(cursorAt({ ...stream, blocks: [] }, 3)).toBeNull();
  const word = { start: 0, end: 3, startSec: 1, endSec: 1.4, measured: true };
  expect(positionSec(stream, { block: 1, word: 0, span: word }, { kind: "playing", block: 1 })).toBe(5.5);
});

test("a reopened Narration reads the place it was left at, before any word is lit", () => {
  const stream = recorded();
  const paused = { kind: "paused", block: 1, offsetSeconds: 2 } as const;

  expect(positionSec(stream, null, paused)).toBe(4.5 + 2);
  expect(positionSec(stream, null, { kind: "idle" })).toBe(0);
});

test("the wait says the seconds ready and an estimate of the wait, and what it does on its own", () => {
  expect(waitLine({ kind: "preparing", block: 0, readySeconds: 0, etaSeconds: null })).toBe(
    "Nothing ready yet.",
  );
  expect(waitLine({ kind: "preparing", block: 0, readySeconds: 11.6, etaSeconds: 41.2 })).toBe(
    "12 seconds ready, about 41 seconds until it starts.",
  );
  expect(waitLine({ kind: "preparing", block: 0, readySeconds: 1, etaSeconds: 0.2 })).toBe(
    "1 second ready, about 1 second until it starts.",
  );
  expect(waitLine({ kind: "buffering", block: 3, readySeconds: 0, etaSeconds: 9 })).toBe(
    "Waiting for the next part to be made. Nothing ready yet, about 9 seconds until it picks up on its own.",
  );
  expect(waitLine({ kind: "buffering", block: 3, readySeconds: 0, etaSeconds: null })).toBe(
    "Waiting for the next part to be made. It will pick up on its own.",
  );
});
