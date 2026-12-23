import { describe, expect, it } from "vitest";
import type { BlockState } from "../engine/wire";
import { audioAt, oneXAt, wordAt, type Scale } from "./timeline";

const ready: BlockState = {
  kind: "ready",
  speechSec: 2,
  pauseSec: 0.5,
  madeInSec: 1,
  words: [
    { start: 0, end: 3, startSec: 0.5, endSec: 1, measured: true },
    { start: 4, end: 8, startSec: 1, endSec: 2, measured: true },
  ],
};

describe("wordAt", () => {
  it("names no word before the first one begins", () => {
    expect(wordAt([{ state: ready }], { block: 0, offsetSec: 0.1 })).toBeNull();
  });

  it("names the last word that has begun", () => {
    expect(wordAt([{ state: ready }], { block: 0, offsetSec: 1.2 })?.word).toBe(
      1,
    );
  });
});

describe("a Block with no speech in its file", () => {
  const scale: Scale = {
    speech1x: 2,
    pause1x: 0.5,
    speechAudio: 0,
    pauseAudio: 0.5,
  };

  it("maps to finite times that stay inside the Block", () => {
    expect(Number.isFinite(oneXAt(scale, 0.25))).toBe(true);
    expect(oneXAt(scale, 10)).toBeLessThanOrEqual(2.5);
    expect(Number.isFinite(audioAt(scale, 1))).toBe(true);
  });
});
