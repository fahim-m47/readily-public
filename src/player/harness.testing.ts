import { vi } from "vitest";
import type { BlockInfo, Cursor, StreamMessage, Word } from "../engine/wire";
import {
  createPlayer,
  type AudioOutput,
  type BlockSamples,
  type FetchedBlock,
  type NarrationApi,
  type OutputTimestamp,
  type Player,
  type PlayerLog,
  type PlayerState,
  type Scheduled,
} from "./player";

/** Samples per second of the fake audio; low so a long Narration stays small. */
const RATE = 100;

/** The Engine's length prior: seconds of speech per character before any is measured. */
const CHARS_PER_SECOND = 15.5;

/**
 * What the test knows of one Block: its text length, the 1x seconds of speech
 * and of authored pause it holds once made, and whether it is made yet.
 */
export interface BlockSpec {
  chars: number;
  sec: number;
  pauseSec?: number;
  ready: boolean;
  madeInSec?: number;
  words?: Word[];
}

export function must<T>(value: T | undefined): T {
  if (value === undefined) {
    throw new Error("expected a value");
  }
  return value;
}

/** `count` equal words across `sec` seconds, the first at 0. */
export function evenWords(sec: number, count: number): Word[] {
  const each = sec / count;
  return Array.from({ length: count }, (_, i) => ({
    start: i * 5,
    end: i * 5 + 4,
    startSec: i * each,
    endSec: (i + 1) * each,
    measured: true,
  }));
}

/** A made Block whose speech and pause took (sec + pauseSec) / pace to make. */
export function made(
  chars: number,
  sec: number,
  pace: number,
  pauseSec = 0,
): BlockSpec {
  return {
    chars,
    sec,
    pauseSec,
    ready: true,
    madeInSec: (sec + pauseSec) / pace,
  };
}

export function pending(
  chars: number,
  sec = chars / CHARS_PER_SECOND,
  pauseSec = 0,
): BlockSpec {
  return { chars, sec, pauseSec, ready: false };
}

/** The seconds of audio a Block holds at 1x, speech and pause. */
function totalSec(spec: BlockSpec): number {
  return spec.sec + (spec.pauseSec ?? 0);
}

function blockInfo(spec: BlockSpec, n: number, start: number): BlockInfo {
  const end = start + spec.chars;
  if (!spec.ready) {
    return { n, start, end, boundary: "sentence", state: { kind: "pending" } };
  }
  return {
    n,
    start,
    end,
    boundary: "sentence",
    state: {
      kind: "ready",
      speechSec: spec.sec,
      pauseSec: spec.pauseSec ?? 0,
      madeInSec: spec.madeInSec ?? 0,
      words: spec.words ?? [],
    },
  };
}

function snapshotOf(specs: BlockSpec[], cursor: Cursor): StreamMessage {
  let start = 0;
  const blocks = specs.map((spec, n) => {
    const info = blockInfo(spec, n, start);
    start = info.end;
    return info;
  });
  return {
    event: "snapshot",
    data: {
      narration: {
        id: "n1",
        source: "x".repeat(start),
        model: "kokoro:82m",
        voice: "af_heart",
        controls: {},
        createdAt: "2030-01-01T00:00:00Z",
        cursor,
      },
      blocks,
    },
  };
}

export interface Playing {
  samples: BlockSamples;
  at: number;
  onEnded: () => void;
  stopped: boolean;
}

/** When a scheduled Block's last sample sounds, on the output's clock. */
export function endOf(playing: Playing): number {
  return (
    playing.at + playing.samples.samples.length / playing.samples.sampleRate
  );
}

/**
 * An audio output whose clock moves only through `advance`, which ends every
 * scheduled Block whose time has come, in order. The clock counts whole
 * milliseconds so a long run does not drift. `outputLatency` is what the
 * browser reports as the delay between the clock and the speaker.
 */
export class FakeOutput implements AudioOutput {
  outputLatency = 0;
  resumes = 0;
  suspended = false;
  closed = false;
  readonly scheduled: Playing[] = [];
  private milliseconds = 0;

  get currentTime(): number {
    return this.milliseconds / 1000;
  }

  schedule(samples: BlockSamples, at: number, onEnded: () => void): Scheduled {
    const playing: Playing = { samples, at, onEnded, stopped: false };
    this.scheduled.push(playing);
    return {
      stop: () => {
        playing.stopped = true;
      },
    };
  }

  outputTimestamp(): OutputTimestamp {
    return { contextTime: this.currentTime, performanceTime: performance.now() };
  }

  level(): number {
    return 0;
  }

  close(): void {
    this.closed = true;
  }

  suspend(): Promise<void> {
    this.suspended = true;
    return Promise.resolve();
  }

  resume(): Promise<void> {
    this.resumes += 1;
    this.suspended = false;
    return Promise.resolve();
  }

  /** The Blocks that are still going to sound. */
  live(): Playing[] {
    return this.scheduled.filter((p) => !p.stopped);
  }

  advance(milliseconds: number): void {
    if (this.suspended) {
      return;
    }
    this.milliseconds += milliseconds;
    for (const playing of this.live()) {
      if (endOf(playing) <= this.currentTime + 1e-9) {
        playing.stopped = true;
        playing.onEnded();
      }
    }
  }
}

/**
 * The Engine's side of a Block fetch: the speech and the authored pause are
 * both divided by the speed, and the response carries the stretched speech
 * length.
 */
function stretched(spec: BlockSpec, speed: number): FetchedBlock {
  const speech = spec.sec / speed;
  const pause = (spec.pauseSec ?? 0) / speed;
  return {
    samples: new Float32Array(Math.round((speech + pause) * RATE)),
    sampleRate: RATE,
    speechSeconds: speech,
  };
}

/**
 * The Engine calls, recorded; a fetch is answered from the Block's spec. While
 * `holding`, a fetch waits for `release`; while `failing`, it is refused.
 */
class FakeApi implements NarrationApi {
  readonly fetches: { block: number; speed: number }[] = [];
  readonly cursors: Cursor[] = [];
  holding = false;
  failing = false;
  private readonly waiting: (() => void)[] = [];

  constructor(private readonly specs: BlockSpec[]) {}

  async fetchBlock(block: number, speed: number): Promise<FetchedBlock> {
    this.fetches.push({ block, speed });
    if (this.holding) {
      await new Promise<void>((resolve) => this.waiting.push(resolve));
    }
    if (this.failing) {
      throw new Error("the Engine did not answer");
    }
    return stretched(must(this.specs[block]), speed);
  }

  /** Answers every fetch that is waiting. */
  release(): void {
    for (const resolve of this.waiting.splice(0)) {
      resolve();
    }
  }

  moveCursor(cursor: Cursor): Promise<void> {
    this.cursors.push(cursor);
    return Promise.resolve();
  }
}

export interface Harness {
  player: Player;
  output: FakeOutput;
  api: FakeApi;
  /** Every state the player published, in order. */
  states: PlayerState[];
  /** Every record the player logged, in order. */
  records: PlayerLog[];
  specs: BlockSpec[];
  /** Deliver the snapshot, as the stream's first message. */
  open(cursor?: Cursor): void;
  making(n: number): void;
  ready(n: number, madeInSec: number, words?: Word[]): void;
  failed(n: number, message: string): void;
  done(): void;
  /** Move the audio clock and the wall clock together, in whole milliseconds. */
  tick(seconds: number): Promise<void>;
  /** The Engine making every pending Block in turn at `pace` times real time. */
  produce(pace: number): void;
  state(): PlayerState;
}

type Sender = Pick<Harness, "making" | "ready" | "failed" | "done">;

function sender(
  player: Player,
  specs: BlockSpec[],
  finished: Set<number>,
): Sender {
  return {
    making: (n) => {
      player.receive({
        event: "block",
        data: { n, state: { kind: "making" } },
      });
    },
    ready: (n, madeInSec, words) => {
      const spec = must(specs[n]);
      finished.add(n);
      player.receive({
        event: "block",
        data: {
          n,
          state: {
            kind: "ready",
            speechSec: spec.sec,
            pauseSec: spec.pauseSec ?? 0,
            madeInSec,
            words: words ?? spec.words ?? [],
          },
        },
      });
    },
    failed: (n, message) => {
      finished.add(n);
      player.receive({
        event: "block",
        data: { n, state: { kind: "failed", message } },
      });
    },
    done: () => {
      player.receive({ event: "done", data: {} });
    },
  };
}

/**
 * The Engine's order: the first Block not finished at or after the cursor,
 * else the first one before it.
 */
function nextToMake(
  count: number,
  finished: Set<number>,
  cursor: Cursor,
): number | undefined {
  const order = Array.from({ length: count }, (_, n) => n);
  const after = order.filter((n) => n >= cursor.block);
  const before = order.filter((n) => n < cursor.block);
  return [...after, ...before].find((n) => !finished.has(n));
}

/** Make Blocks in the Engine's order, each taking its length over `pace`. */
function produceAt(
  pace: number,
  specs: BlockSpec[],
  send: Sender,
  pick: () => number | undefined,
): void {
  const next = (): void => {
    const n = pick();
    if (n === undefined) {
      send.done();
      return;
    }
    send.making(n);
    const took = totalSec(must(specs[n])) / pace;
    setTimeout(() => {
      send.ready(n, took);
      next();
    }, took * 1000);
  };
  next();
}

/** A player over fakes, on fake timers. Call `vi.useFakeTimers()` first. */
export function harness(
  specs: BlockSpec[],
  speed = 1,
  options: { startPaused?: boolean } = {},
): Harness {
  const output = new FakeOutput();
  const api = new FakeApi(specs);
  const records: PlayerLog[] = [];
  const player = createPlayer({
    output,
    api,
    speed,
    ...options,
    log: (record) => records.push(record),
  });
  const states: PlayerState[] = [];
  player.subscribe((state) => states.push(state));
  const finished = new Set(specs.flatMap((s, n) => (s.ready ? [n] : [])));
  const send = sender(player, specs, finished);
  let opened: Cursor = { block: 0, offsetSec: 0 };

  return {
    player,
    output,
    api,
    states,
    records,
    specs,
    ...send,
    open: (cursor = { block: 0, offsetSec: 0 }) => {
      opened = cursor;
      player.receive(snapshotOf(specs, cursor));
    },
    tick: async (seconds) => {
      let left = Math.round(seconds * 1000);
      while (left > 0) {
        const step = Math.min(100, left);
        output.advance(step);
        await vi.advanceTimersByTimeAsync(step);
        left -= step;
      }
    },
    produce: (pace) => {
      produceAt(pace, specs, send, () =>
        nextToMake(specs.length, finished, api.cursors.at(-1) ?? opened),
      );
    },
    state: () => player.state(),
  };
}
