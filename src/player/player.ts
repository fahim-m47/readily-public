import type { Cursor, StreamMessage, Word } from "../engine/wire";
import { Session } from "./session";

/**
 * What the reader sees of the player. `readySeconds` is the audio already
 * made ahead of the playhead and `etaSeconds` the estimate until playback can
 * start, or null while nothing is measured. Positions are in 1x source time.
 */
export type PlayerState =
  | { kind: "idle" }
  | {
      kind: "preparing";
      block: number;
      readySeconds: number;
      etaSeconds: number | null;
    }
  | { kind: "playing"; block: number }
  | {
      kind: "buffering";
      block: number;
      readySeconds: number;
      etaSeconds: number | null;
    }
  | { kind: "paused"; block: number; offsetSeconds: number }
  | { kind: "ended" }
  | { kind: "failed"; message: string };

/** One Block's samples, mono, as the output plays them. */
export interface BlockSamples {
  samples: Float32Array;
  sampleRate: number;
}

/** A moment on the audio clock, paired with the wall clock. */
export interface OutputTimestamp {
  contextTime: number;
  performanceTime: number;
}

/** A Block scheduled on the audio clock; `stop` silences it. */
export interface Scheduled {
  stop(): void;
}

/**
 * The audio clock and the scheduling call, the only part of the player that
 * touches Web Audio. The browser build wraps an AudioContext; the player's
 * test drives a fake whose clock only moves when told to. `level` is the
 * output's current loudness from 0 to 1, read from an AnalyserNode on what the
 * player plays, and is how the Orb gets its level.
 */
export interface AudioOutput {
  readonly currentTime: number;
  readonly outputLatency: number;
  /** An audio-clock time and the `performance.now()` at which it reaches the speaker. */
  outputTimestamp(): OutputTimestamp;
  level(): number;
  schedule(block: BlockSamples, at: number, onEnded: () => void): Scheduled;
  suspend(): Promise<void>;
  resume(): Promise<void>;
  /** Releases the audio device. One output serves one Narration, then closes. */
  close(): void;
}

/** A Block fetched at a speed, with the seconds of speech before its pause. */
export interface FetchedBlock extends BlockSamples {
  speechSeconds: number;
}

/** The two Engine calls the player makes; nothing else leaves the module. */
export interface NarrationApi {
  fetchBlock(block: number, speed: number): Promise<FetchedBlock>;
  moveCursor(cursor: Cursor): Promise<void>;
}

/**
 * The schedule as it happened, for a debug readout. Every time is on the audio
 * clock in seconds. `scheduled` is a Block handed to the output at `at` while
 * the clock read `clock`; `ended` is a Block's end, due at `expected`, seen when
 * the clock read `clock`; `late` is a Block the output was asked to start at a
 * time already past; `context` is a change of the audio context's state;
 * `output` is the context's output timestamp pair (context seconds and
 * performance.now milliseconds) read as the Block due at `at` was started.
 */
export type PlayerLog =
  | {
      kind: "scheduled";
      block: number;
      speed: number;
      at: number;
      clock: number;
      seconds: number;
    }
  | { kind: "ended"; block: number; expected: number; clock: number }
  | { kind: "late"; at: number; clock: number }
  | { kind: "context"; state: string; clock: number }
  | { kind: "output"; at: number; contextTime: number; performanceTime: number };

export interface PlayerDeps {
  output: AudioOutput;
  api: NarrationApi;
  speed: number;
  /** Opens a stored Narration paused at its cursor, so Play is what makes sound. */
  startPaused?: boolean;
  /** Receives every PlayerLog record; the output may be given the same one. */
  log?: (record: PlayerLog) => void;
}

/** The word under the playhead, or null before the first one. */
export interface Highlight {
  block: number;
  word: number;
  span: Word;
}

/**
 * The one player for one Narration. Feed it every stream message with
 * `receive`; read `state` to render. `play` and `playNow` must be called
 * inside the reader's click so the audio context may start.
 */
export interface Player {
  state(): PlayerState;
  subscribe(listener: (state: PlayerState) => void): () => void;
  receive(message: StreamMessage): void;
  play(): void;
  playNow(): void;
  pause(): void;
  seek(position: Cursor): void;
  setSpeed(speed: number): void;
  highlight(): Highlight | null;
  /**
   * The audio-clock time, in seconds, at which the first sample of the first
   * Block placed reaches the speaker: its scheduled start plus the output
   * latency. Null until a Block is placed; it does not move afterwards.
   */
  firstSoundAt(): number | null;
  close(): void;
}

export function createPlayer(deps: PlayerDeps): Player {
  return new Session(deps);
}
