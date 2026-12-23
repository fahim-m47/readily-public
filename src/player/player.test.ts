import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Cursor } from "../engine/wire";
import {
  endOf,
  evenWords,
  harness,
  made,
  must,
  pending,
  type BlockSpec,
  type Harness,
} from "./harness.testing";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

/** Tick one second at a time until `done` holds; returns the seconds it took. */
async function secondsUntil(
  h: Harness,
  done: () => boolean,
  limit: number,
): Promise<number> {
  let elapsed = 0;
  while (!done() && elapsed < limit) {
    await h.tick(1);
    elapsed += 1;
  }
  return elapsed;
}

function kinds(h: Harness): string[] {
  return h.states.map((state) => state.kind);
}

function offsetOf(h: Harness): number {
  const state = h.state();
  if (state.kind !== "paused") {
    throw new Error("expected paused, saw " + state.kind);
  }
  return state.offsetSeconds;
}

function manyPending(count: number, chars = 310): BlockSpec[] {
  return Array.from({ length: count }, () => pending(chars, 20));
}

interface StartCase {
  name: string;
  specs: BlockSpec[];
  speed?: number;
  cursor?: Cursor;
  expect: "playing" | "preparing";
}

const startCases: StartCase[] = [
  {
    name: "starts at once when every Block is already made",
    specs: [made(310, 20, 1.5), made(310, 20, 1.5)],
    expect: "playing",
  },
  {
    name: "waits while every Block is pending and none has a measured pace",
    specs: [pending(310, 20), pending(310, 20)],
    expect: "preparing",
  },
  {
    name: "starts on a model at 1.5x real time at 1x, since it gains on playback",
    specs: [made(310, 20, 1.5), ...manyPending(49)],
    expect: "playing",
  },
  {
    name: "waits when 2x playback outruns a model at 1.5x real time",
    specs: [made(310, 20, 1.5), ...manyPending(50)],
    speed: 2,
    expect: "preparing",
  },
  {
    name: "starts on a slow model with 112 seconds ready and 2 Blocks left",
    specs: [
      ...Array.from({ length: 5 }, () => made(349, 22.5, 0.5)),
      ...manyPending(2, 349),
    ],
    expect: "playing",
  },
  {
    name: "waits on a slow model with 112 seconds ready and 3 Blocks left",
    specs: [
      ...Array.from({ length: 5 }, () => made(349, 22.5, 0.5)),
      ...manyPending(3, 349),
    ],
    expect: "preparing",
  },
  {
    // The 5 s left of Block 0 from 15 s do not cover the 16.7 s that Block 1
    // takes at 1.5x real time, though the whole 20 s of Block 0 would.
    name: "counts the first Block only from the position's offset",
    specs: [made(310, 20, 1.5), pending(310, 20)],
    cursor: { block: 0, offsetSec: 15 },
    expect: "preparing",
  },
  {
    name: "counts the whole first Block when the position is its start",
    specs: [made(310, 20, 1.5), pending(310, 20)],
    expect: "playing",
  },
  {
    // Block 0 holds 6 s of speech and a 12 s pause and took 12 s to make, so
    // it is 18 s of audio at 1.5x. Counting its speech alone, the pace is 0.5
    // and its length 6 s, and neither could cover the two Blocks left.
    name: "counts a Block's pause as audio, in the pace and in its length",
    specs: [made(300, 6, 1.5, 12), pending(300), pending(300)],
    expect: "playing",
  },
  {
    // Block 0 is 300 s of audio, 100 s of speech and 200 s of pause, made at
    // 1.25x, so the rule counts on 1 s of audio per second of making. The 15 s
    // left of it cover a pending 300-character Block only when its length is
    // read from the speech alone (12.7 s). With the pause counted in the rate,
    // as the plan says, it is 18.7 s, and they do not.
    name: "counts a Block's pause as audio in the rate that projects a pending Block",
    specs: [made(5000, 100, 1.25, 200), pending(300)],
    cursor: { block: 0, offsetSec: 285 },
    expect: "preparing",
  },
  {
    // A 2 s title read slowly says little about the next Block, so its length
    // comes from the prior (19.8 s). Taken from the title alone it is 30.6 s,
    // and 2 s ahead could not cover it.
    name: "projects a Block from the prior after only a short title is measured",
    specs: [made(20, 2, 15), pending(306, 19.8)],
    expect: "playing",
  },
  {
    // 50 Blocks read at 10 characters a second put a pending 300-character
    // Block near 27 s, not the prior's 19 s, so 260 of them outrun 1500 s ahead.
    name: "projects a Block from the measured rate once enough text is measured",
    specs: [
      ...Array.from({ length: 50 }, () => made(300, 30, 1)),
      ...manyPending(260, 300),
    ],
    expect: "preparing",
  },
];

for (const scenario of startCases) {
  it(scenario.name, async () => {
    const h = harness(scenario.specs, scenario.speed);
    h.open(scenario.cursor);
    h.player.play();
    await h.tick(0.1);
    expect(h.state().kind).toBe(scenario.expect);
  });
}

it("leaves a failed Block out of what the rule projects", async () => {
  // The same Narration as "starts on a slow model with 112 seconds ready and
  // 2 Blocks left", with a third pending Block that failed.
  const h = harness([
    ...Array.from({ length: 5 }, () => made(349, 22.5, 0.5)),
    ...manyPending(3, 349),
  ]);
  h.open();
  h.failed(5, "the model fell over");
  h.player.play();
  await h.tick(0.1);
  expect(h.state().kind).toBe("playing");
});

it("plays a fast model before its last Block is made", async () => {
  const h = harness(Array.from({ length: 10 }, () => pending(306, 20)));
  h.open();
  h.player.play();
  h.produce(1);
  const started = await secondsUntil(
    h,
    () => h.state().kind === "playing",
    300,
  );
  // The rule first passes when 3 of the 10 Blocks of 20 s are made, at 60 s.
  expect(started).toBeGreaterThanOrEqual(58);
  expect(started).toBeLessThanOrEqual(62);
  await secondsUntil(h, () => h.state().kind === "ended", 400);
  expect(h.state().kind).toBe("ended");
});

it("holds a slow model in preparing until it can no longer be caught", async () => {
  const h = harness(Array.from({ length: 8 }, () => pending(310, 20)));
  h.open();
  h.player.play();
  h.produce(0.5);
  const started = await secondsUntil(
    h,
    () => h.state().kind === "playing",
    300,
  );
  // Each Block takes 40 s. Once 5 are made, at 200 s, the sixth is credited
  // the 10 s of its making that pass, and the 3 Blocks left stop outrunning
  // the 100 s ahead, so the rule first passes at 211 s.
  expect(started).toBeGreaterThanOrEqual(209);
  expect(started).toBeLessThanOrEqual(213);
});

it("starts while the first long Block is still being made, from the credit for the time already spent", async () => {
  const h = harness([
    pending(150, 10),
    ...manyPending(8, 450).map((s) => ({ ...s, sec: 29 })),
  ]);
  h.open();
  h.player.play();
  h.produce(1.5);
  const started = await secondsUntil(
    h,
    () => h.state().kind === "playing",
    100,
  );
  // Block 1 begins to be made at 6.7 s and would be ready at 26 s. The 10 s
  // ahead cover it once about 5 s of its making are credited, at 21 s.
  expect(started).toBeGreaterThanOrEqual(19);
  expect(started).toBeLessThanOrEqual(23);
  await secondsUntil(h, () => h.state().kind === "ended", 400);
  expect(kinds(h)).not.toContain("buffering");
  expect(h.state().kind).toBe("ended");
});

it("starts the audio context inside the click that called play", () => {
  const h = harness([made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  expect(h.output.resumes).toBe(1);
  return Promise.resolve();
});

it("buffers only where a Block ends and plays on when the next one is ready", async () => {
  const h = harness([
    made(310, 20, 1.5),
    made(310, 20, 1.5),
    ...manyPending(3),
  ]);
  h.open();
  h.player.play();
  await h.tick(20.5);
  expect(h.state()).toMatchObject({ kind: "playing", block: 1 });
  await h.tick(19);
  expect(h.state()).toMatchObject({ kind: "playing", block: 1 });
  await h.tick(1);
  expect(h.state()).toMatchObject({ kind: "buffering", block: 2 });
  h.making(2);
  h.ready(2, 13.3);
  await h.tick(0.1);
  expect(h.state()).toMatchObject({ kind: "playing", block: 2 });
});

it("Play now starts a Narration the rule would hold and keeps that for the session", async () => {
  const h = harness([made(310, 20, 0.5), ...manyPending(3)]);
  h.open();
  h.player.play();
  await h.tick(0.1);
  expect(h.state().kind).toBe("preparing");
  h.player.playNow();
  await h.tick(0.1);
  expect(h.state()).toMatchObject({ kind: "playing", block: 0 });
  // The Block starts a START_LEAD after the clock, so it ends a little after 20 s.
  await h.tick(20.1);
  expect(h.state()).toMatchObject({ kind: "buffering", block: 1 });
  h.making(1);
  h.ready(1, 13.3);
  await h.tick(0.1);
  expect(h.state()).toMatchObject({ kind: "playing", block: 1 });
});

it("pauses while playing, holds the position and resumes from it", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(5);
  h.player.pause();
  expect(h.state()).toMatchObject({ kind: "paused", block: 0 });
  expect(offsetOf(h)).toBeCloseTo(5, 0);
  await h.tick(10);
  expect(offsetOf(h)).toBeCloseTo(5, 0);
  h.player.play();
  await h.tick(2);
  h.player.pause();
  expect(offsetOf(h)).toBeCloseTo(7, 0);
});

it("pauses while preparing and resumes into preparing", async () => {
  const h = harness([made(310, 20, 0.5), ...manyPending(3)]);
  h.open();
  h.player.play();
  await h.tick(0.1);
  h.player.pause();
  expect(h.state()).toMatchObject({
    kind: "paused",
    block: 0,
    offsetSeconds: 0,
  });
  h.player.play();
  await h.tick(0.1);
  expect(h.state().kind).toBe("preparing");
});

it("runs the start rule again when play follows a pause", async () => {
  // At 1x the 15 s left of Block 0 cover the 9.7 s a pending 150-character
  // Block takes at 0.8 of the pace, and at 2x the 6.5 s left do not.
  const h = harness([made(310, 20, 1.5), pending(150, 10)]);
  h.open();
  h.player.play();
  await h.tick(5);
  expect(h.state()).toMatchObject({ kind: "playing", block: 0 });
  h.player.setSpeed(2);
  await h.tick(1);
  h.player.pause();
  expect(h.state().kind).toBe("paused");
  h.player.play();
  await h.tick(0.1);
  expect(h.state()).toMatchObject({ kind: "preparing", block: 0 });
  expect(h.output.live()).toHaveLength(0);
});

it("pauses while buffering and stays paused when the Block arrives", async () => {
  const h = harness([made(310, 20, 1.5), ...manyPending(3)]);
  h.open();
  h.player.play();
  await h.tick(21);
  expect(h.state().kind).toBe("buffering");
  h.player.pause();
  expect(h.state()).toMatchObject({ kind: "paused", block: 1 });
  h.ready(1, 13.3);
  await h.tick(1);
  expect(h.state().kind).toBe("paused");
  h.player.play();
  await h.tick(0.1);
  expect(h.state()).toMatchObject({ kind: "playing", block: 1 });
});

it("seeks into a made Block, sounds only the new position and sends the cursor", async () => {
  const h = harness([
    made(310, 20, 1.5),
    made(300, 18, 1.5),
    made(280, 16, 1.5),
    made(260, 14, 1.5),
  ]);
  h.open();
  h.player.play();
  await h.tick(5);
  const before = h.output.live();
  h.player.seek({ block: 2, offsetSec: 3 });
  await h.tick(0.1);
  expect(h.state()).toMatchObject({ kind: "playing", block: 2 });
  // Nothing scheduled before the seek is left to sound, and what sounds
  // first runs on from 3 s into Block 2, which is 13 s from the seek.
  expect(before.length).toBeGreaterThan(0);
  expect(before.filter((playing) => !playing.stopped)).toEqual([]);
  expect(endOf(must(h.output.live()[0]))).toBeCloseTo(5 + 13, 0);
  expect(must(h.api.cursors.at(-1))).toEqual({ block: 2, offsetSec: 3 });
  await h.tick(2);
  h.player.pause();
  expect(offsetOf(h)).toBeCloseTo(5, 0);
});

it("seeks into a pending Block, lands at its start and shows preparing", async () => {
  const h = harness([
    made(310, 20, 1.5),
    made(310, 20, 1.5),
    ...manyPending(40),
  ]);
  h.open();
  h.player.play();
  await h.tick(1);
  h.player.seek({ block: 5, offsetSec: 7 });
  await h.tick(0.1);
  expect(h.state()).toMatchObject({ kind: "preparing", block: 5 });
  expect(must(h.api.cursors.at(-1))).toEqual({ block: 5, offsetSec: 0 });
  expect(h.output.live()).toHaveLength(0);
});

it("sends the cursor on a Block change, a pause and a close", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(20.5);
  expect(must(h.api.cursors.at(-1)).block).toBe(1);
  await h.tick(3);
  h.player.pause();
  expect(must(h.api.cursors.at(-1)).offsetSec).toBeCloseTo(3.5, 0);
  const sent = h.api.cursors.length;
  h.player.close();
  expect(h.api.cursors.length).toBeGreaterThan(sent);
});

it("sends the cursor about once a second while playing, and not while paused or unmoved", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(5.5);
  const playing = h.api.cursors.filter((cursor) => cursor.offsetSec > 0);
  expect(playing.length).toBeGreaterThanOrEqual(4);
  expect(must(h.api.cursors.at(-1)).offsetSec).toBeCloseTo(5, 0);
  for (const [i, cursor] of h.api.cursors.entries()) {
    expect(cursor).not.toEqual(h.api.cursors[i - 1]);
  }
  h.player.pause();
  const paused = h.api.cursors.length;
  await h.tick(5);
  expect(h.api.cursors).toHaveLength(paused);
});

it("does not resend the cursor while the playhead waits at the end of audio for a Block still being fetched", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(0.1);
  h.api.holding = true;
  await h.tick(41);
  expect(h.state().kind).toBe("playing");
  const sent = h.api.cursors.length;
  await h.tick(3);
  expect(h.api.cursors).toHaveLength(sent);
});

it("keeps the saved place when a Block is so slow that the finished audio has been dropped", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(0.1);
  h.api.holding = true;
  await h.tick(50);
  expect(h.state().kind).toBe("playing");
  expect(must(h.api.cursors.at(-1))).toEqual({ block: 1, offsetSec: 20 });
  h.player.pause();
  expect(must(h.api.cursors.at(-1))).toEqual({ block: 1, offsetSec: 20 });
});

it("changes speed by refetching the current Block and keeping the 1x position", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(5);
  h.player.setSpeed(2);
  await h.tick(2);
  h.player.pause();
  expect(h.api.fetches).toContainEqual({ block: 0, speed: 2 });
  expect(offsetOf(h)).toBeCloseTo(9, 0);
});

it("ends after the last Block", async () => {
  const h = harness([made(60, 4, 1.5), made(60, 4, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(9);
  expect(h.state().kind).toBe("ended");
});

it("skips a failed Block without stalling", async () => {
  const h = harness([made(60, 4, 1.5), pending(60, 4), made(60, 4, 1.5)]);
  h.open();
  h.failed(1, "the model fell over");
  h.player.play();
  await h.tick(9);
  expect(kinds(h)).not.toContain("buffering");
  expect(h.state().kind).toBe("ended");
});

it("fails with the Engine's message when no Block could be made", async () => {
  const h = harness([pending(60, 4), pending(60, 4)]);
  h.open();
  h.player.play();
  h.failed(0, "the model fell over");
  h.failed(1, "the model fell over");
  h.done();
  await h.tick(0.1);
  expect(h.state()).toEqual({
    kind: "failed",
    message: "the model fell over",
  });
});

it("moves the highlighted word forward one word at a time", async () => {
  const words = evenWords(10, 5);
  const spec = { ...made(310, 10, 1.5), words };
  const h = harness([spec, spec]);
  h.open();
  h.player.play();
  const seen: number[] = [];
  for (let i = 0; i < 80; i += 1) {
    await h.tick(0.25);
    const highlight = h.player.highlight();
    if (highlight !== null) {
      seen.push(highlight.block * 5 + highlight.word);
    }
  }
  expect(seen.length).toBeGreaterThan(0);
  for (let i = 1; i < seen.length; i += 1) {
    const step = must(seen[i]) - must(seen[i - 1]);
    expect(step === 0 || step === 1).toBe(true);
  }
  expect(seen.at(-1)).toBe(9);
});

it("lands the highlight on the right word after a seek", async () => {
  const spec = { ...made(310, 10, 1.5), words: evenWords(10, 5) };
  const h = harness([spec, spec]);
  h.open();
  h.player.play();
  await h.tick(1);
  h.player.seek({ block: 1, offsetSec: 7 });
  await h.tick(0.1);
  expect(h.player.highlight()).toMatchObject({ block: 1, word: 3 });
});

it("starts a Block it was seeked into once that Block is made and the rule passes", async () => {
  const h = harness([
    made(310, 20, 1.5),
    made(310, 20, 1.5),
    ...manyPending(6),
  ]);
  h.open();
  h.player.play();
  await h.tick(1);
  h.player.seek({ block: 5, offsetSec: 7 });
  h.produce(3);
  await h.tick(5);
  expect(h.state()).toMatchObject({ kind: "preparing", block: 5 });
  expect(h.output.live()).toHaveLength(0);
  // Block 5 is the first one made, since the Engine goes on from the cursor.
  // It lands 6.7 s after the seek, and Blocks 6 and 7 then stay ahead of it.
  await h.tick(3);
  expect(h.state()).toMatchObject({ kind: "playing", block: 5 });
  h.player.pause();
  expect(offsetOf(h)).toBeCloseTo(1.3, 0);
});

it("carries a speed change on to the Blocks after the current one", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.open();
  h.player.play();
  await h.tick(5);
  h.player.setSpeed(2);
  await h.tick(17);
  expect(h.state()).toMatchObject({ kind: "playing", block: 1 });
  await h.tick(1);
  expect(h.state().kind).toBe("ended");
  expect(h.api.fetches).toContainEqual({ block: 1, speed: 2 });
});

/** Two Blocks of 10 s of speech in 5 words, the first with a 4 s pause. */
function spokenBlocks(): BlockSpec[] {
  const words = evenWords(10, 5);
  return [
    { ...made(310, 10, 1.5, 4), words },
    { ...made(310, 10, 1.5), words },
  ];
}

it("shows the word being heard at 2x", async () => {
  const h = harness(spokenBlocks(), 2);
  h.open();
  h.player.play();
  await h.tick(3.5);
  // 3.5 s of the audio is 7 s of the Block, which is in its fourth word.
  expect(h.player.highlight()).toMatchObject({ block: 0, word: 3 });
});

it("keeps the last word through a pause and moves on after it", async () => {
  const h = harness(spokenBlocks());
  h.open();
  h.player.play();
  await h.tick(12);
  expect(h.player.highlight()).toMatchObject({ block: 0, word: 4 });
  await h.tick(1);
  expect(h.player.highlight()).toMatchObject({ block: 0, word: 4 });
  // Block 1 starts at 14 s, after the 4 s pause, and is 1 s into its audio.
  await h.tick(2);
  expect(h.player.highlight()).toMatchObject({ block: 1, word: 0 });
});

it("shows the word that was heard, a whole output delay behind the audio clock", async () => {
  const h = harness(spokenBlocks());
  h.output.outputLatency = 0.5;
  h.open();
  h.player.play();
  await h.tick(2.25);
  // The clock reads 2.25 s, but 0.5 s of that has not reached the speaker.
  expect(h.player.highlight()).toMatchObject({ block: 0, word: 0 });
  await h.tick(0.5);
  expect(h.player.highlight()).toMatchObject({ block: 0, word: 1 });
});

it("fetches and schedules nothing once closed, even for a fetch already in flight", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10), made(30, 2, 10)]);
  h.api.holding = true;
  h.open();
  h.player.play();
  await h.tick(0.1);
  expect(h.api.fetches).toHaveLength(1);
  h.player.close();
  h.api.release();
  await h.tick(0.1);
  h.api.release();
  await h.tick(2);
  expect(h.api.fetches).toHaveLength(1);
  expect(h.output.scheduled).toHaveLength(0);
  expect(h.state().kind).toBe("idle");
});

it("ends when a seek lands at the end of the last Block", async () => {
  const h = harness([made(30, 2, 10)]);
  h.open();
  h.player.play();
  await h.tick(0.5);
  h.player.seek({ block: 0, offsetSec: 2 });
  await h.tick(1);
  expect(h.state().kind).toBe("ended");
});

it("ends when a seek lands past the end of the last Block", async () => {
  const h = harness([made(30, 2, 10)]);
  h.open();
  h.player.play();
  await h.tick(0.5);
  h.player.seek({ block: 0, offsetSec: 2.5 });
  await h.tick(1);
  expect(h.state().kind).toBe("ended");
});

it("waits, not plays in silence, when a seek lands at the end of a Block and the next is not made", async () => {
  const h = harness([made(30, 2, 10), pending(30, 2)]);
  h.open();
  h.player.playNow();
  await h.tick(0.5);
  h.player.seek({ block: 0, offsetSec: 2 });
  await h.tick(1);
  expect(h.state()).toMatchObject({ kind: "preparing", block: 1 });
  expect(h.output.live()).toHaveLength(0);
  h.ready(1, 0.2);
  await h.tick(0.1);
  expect(h.state()).toEqual({ kind: "playing", block: 1 });
});

it("starts a fresh chain a little after the clock, and each later Block where the one before ends", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10), made(30, 2, 10)]);
  h.open();
  h.player.play();
  await h.tick(0.3);
  const first = must(h.output.scheduled[0]);
  const second = must(h.output.scheduled[1]);
  const third = must(h.output.scheduled[2]);
  const [firstLog] = h.records.flatMap((r) => (r.kind === "scheduled" ? [r] : []));
  expect(must(firstLog).at - must(firstLog).clock).toBeGreaterThan(0);
  expect(must(firstLog).at - must(firstLog).clock).toBeLessThanOrEqual(0.1);
  expect(second.at).toBeCloseTo(endOf(first), 9);
  expect(third.at).toBeCloseTo(endOf(second), 9);
});

it("gives a chain started by a seek the same lead", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.open();
  h.player.play();
  await h.tick(1);
  h.player.seek({ block: 1, offsetSec: 0 });
  await h.tick(0.1);
  const seeked = h.records.flatMap((r) => (r.kind === "scheduled" && r.block === 1 ? [r] : []));
  expect(must(seeked.at(-1)).at).toBeGreaterThan(must(seeked.at(-1)).clock);
});

it("never moves the highlight back across a pause and play", async () => {
  const h = harness([
    { ...made(30, 4, 10), words: evenWords(4, 40) },
    made(30, 4, 10),
  ]);
  h.output.outputLatency = 0.1;
  h.open();
  h.player.play();
  await h.tick(1);
  const playing = must(h.player.highlight() ?? undefined).word;
  h.player.pause();
  const paused = must(h.player.highlight() ?? undefined).word;
  h.player.play();
  const resumed = must(h.player.highlight() ?? undefined).word;
  expect([paused, resumed]).toEqual([playing, playing]);
});

it("fails with a message when a Block cannot be fetched, without retrying by itself", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.api.failing = true;
  h.open();
  h.player.play();
  await h.tick(5);
  expect(h.state()).toEqual({
    kind: "failed",
    message: "the Engine did not answer",
  });
  expect(h.api.fetches).toHaveLength(1);
});

it("plays again from a failed fetch when the reader presses play", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.api.failing = true;
  h.open();
  h.player.play();
  await h.tick(0.1);
  expect(h.state().kind).toBe("failed");
  h.api.failing = false;
  h.player.play();
  await h.tick(0.1);
  expect(h.state()).toEqual({ kind: "playing", block: 0 });
  expect(h.output.live().length).toBeGreaterThan(0);
});

it("plays again from where the reader seeks after a failed fetch", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.api.failing = true;
  h.open();
  h.player.play();
  await h.tick(0.1);
  expect(h.state().kind).toBe("failed");
  h.api.failing = false;
  h.player.seek({ block: 1, offsetSec: 1 });
  await h.tick(0.1);
  expect(h.state()).toEqual({ kind: "playing", block: 1 });
  expect(must(h.output.live()[0]).samples.samples).toHaveLength(100);
});

it("reports when the first sample is heard: the first Block's start plus the output latency, on the audio clock", async () => {
  const h = harness([made(310, 20, 1.5), made(310, 20, 1.5)]);
  h.output.outputLatency = 0.04;
  h.open();
  expect(h.player.firstSoundAt()).toBeNull();
  h.player.play();
  expect(h.player.firstSoundAt()).toBeNull();
  await h.tick(0.1);
  const first = must(h.output.scheduled[0]);
  expect(h.player.firstSoundAt()).toBeCloseTo(first.at + 0.04, 6);

  await h.tick(22);
  h.player.pause();
  h.player.play();
  await h.tick(1);
  expect(h.player.firstSoundAt()).toBeCloseTo(first.at + 0.04, 6);
});

it("shows the Block that sounds when a seek lands at the end of the one before it", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.open();
  h.player.play();
  await h.tick(0.5);
  h.player.seek({ block: 0, offsetSec: 2 });
  expect(h.state()).toEqual({ kind: "playing", block: 1 });
  expect(h.api.cursors.at(-1)).toEqual({ block: 1, offsetSec: 0 });
  await h.tick(0.1);
  expect(must(h.output.live().at(-1)).samples.samples).toHaveLength(200);
});

it("never turns failed after it was closed, whatever a fetch in flight answers", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.api.holding = true;
  h.open();
  h.player.play();
  await h.tick(0.1);
  h.player.close();
  h.api.failing = true;
  h.api.release();
  await h.tick(1);
  expect(kinds(h)).not.toContain("failed");
  expect(h.state().kind).toBe("idle");
});

it("keeps playing the Block that sounds when the next one cannot be fetched, and gets it on the next try", async () => {
  const h = harness([made(30, 4, 10), pending(30, 2)]);
  h.open();
  h.player.play();
  await h.tick(0.3);
  h.api.failing = true;
  h.ready(1, 0.2);
  await h.tick(1.2);
  expect(h.state()).toEqual({ kind: "playing", block: 0 });
  h.api.failing = false;
  await h.tick(1);
  await h.tick(3);
  expect(h.state()).toEqual({ kind: "playing", block: 1 });
  expect(kinds(h)).not.toContain("failed");
});

it("fails once the Block that sounds has played out and the next still cannot be fetched", async () => {
  const h = harness([made(30, 2, 10), pending(30, 2)]);
  h.open();
  h.player.play();
  await h.tick(0.3);
  h.api.failing = true;
  h.ready(1, 0.2);
  await h.tick(4);
  expect(h.state()).toEqual({ kind: "failed", message: "the Engine did not answer" });
});

it("asks for the next Block once when the one that sounds ends before the fetch answers", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.api.holding = true;
  h.open();
  h.player.play();
  await h.tick(0.1);
  h.api.release();
  await h.tick(0.1);
  await h.tick(2.5);
  h.api.release();
  await h.tick(0.1);
  expect(h.api.fetches.filter((f) => f.block === 1)).toHaveLength(1);
  expect(h.state()).toEqual({ kind: "playing", block: 1 });
});

it("gives a Block placed after the clock passed the end of the one before it the usual lead", async () => {
  const h = harness([made(30, 2, 10), made(30, 2, 10)]);
  h.api.holding = true;
  h.open();
  h.player.play();
  await h.tick(0.1);
  h.api.release();
  await h.tick(2.5);
  h.api.release();
  await h.tick(0.1);
  const late = h.records.flatMap((r) => (r.kind === "scheduled" && r.block === 1 ? [r] : []));
  expect(must(late.at(-1)).at - must(late.at(-1)).clock).toBeGreaterThan(0);
});

it("opens a stored Narration paused at its cursor, and Play starts it from there", async () => {
  vi.useFakeTimers();
  const h = harness([made(30, 2, 10), made(30, 2, 10)], 1, { startPaused: true });
  h.open({ block: 1, offsetSec: 0.5 });
  expect(h.state()).toEqual({ kind: "paused", block: 1, offsetSeconds: 0.5 });
  expect(h.output.scheduled).toHaveLength(0);
  h.player.play();
  await h.tick(0.2);
  expect(h.state()).toEqual({ kind: "playing", block: 1 });
  expect(must(h.output.live()[0]).samples.samples).toHaveLength(150);
});

it("tells the Engine the Narration is back at the top once it ends, so a replay starts there", async () => {
  const h = harness([made(30, 2, 10)]);
  h.open();
  h.player.play();
  await h.tick(3);
  expect(h.state().kind).toBe("ended");
  expect(h.api.cursors.at(-1)).toEqual({ block: 0, offsetSec: 0 });
});
