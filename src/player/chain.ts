import type { Cursor } from "../engine/wire";
import type { AudioOutput, FetchedBlock, PlayerLog } from "./player";
import { audioAt, endOfSlot, locate, type Scale, type Slot } from "./timeline";

/** Seconds of finished Blocks kept so the highlight can look back a delay. */
const KEEP_BEHIND = 5;

/**
 * Seconds after the clock that a fresh chain starts. A source started at
 * exactly the current time starts late by however long the audio thread takes,
 * and would then overlap the next Block. A first guess; the VM measurement
 * sets it.
 */
const START_LEAD = 0.05;

/** What a Block's file needs to be placed on the clock: its 1x lengths. */
export interface Lengths {
  speechSec: number;
  pauseSec: number;
}

/**
 * The Blocks scheduled on the audio clock, in play order. Each Block starts
 * where the one before ends, in samples, so a joined pair has no gap or
 * overlap whatever the timers do. The position is read back through the slots.
 */
export class Chain {
  private slots: Slot[] = [];
  private count = 0;
  private firstAt: number | null = null;

  constructor(
    private readonly output: AudioOutput,
    private readonly log: ((record: PlayerLog) => void) | undefined,
  ) {}

  /**
   * When the first sample of the first Block ever placed reaches the speaker
   * (its start plus the output latency), kept through clears; null before one is.
   */
  firstSound(): number | null {
    return this.firstAt === null ? null : this.firstAt + this.output.outputLatency;
  }

  /** Seconds of audio scheduled beyond the clock. */
  aheadSeconds(): number {
    const last = this.slots.at(-1);
    return last === undefined ? 0 : endOfSlot(last) - this.output.currentTime;
  }

  /** True when nothing is left to sound: no Block is scheduled, or every one has played out. */
  drained(): boolean {
    return this.aheadSeconds() <= 0;
  }

  /** The Block and 1x time the audio clock (less `delay`) is at, or null when nothing is scheduled. */
  at(delay = 0): Cursor | null {
    return locate(this.slots, this.output.currentTime - delay);
  }

  /** The Block after the one that has slot `id`, if it is scheduled. */
  after(id: number): number | null {
    const index = this.slots.findIndex((slot) => slot.id === id);
    return this.slots[index + 1]?.block ?? null;
  }

  /** Block `id` ended on the clock: its Block number, or null if it is not scheduled. */
  ended(id: number): Slot | null {
    const slot = this.slots.find((candidate) => candidate.id === id);
    if (slot === undefined) {
      return null;
    }
    this.log?.({
      kind: "ended",
      block: slot.block,
      expected: endOfSlot(slot),
      clock: this.output.currentTime,
    });
    return slot;
  }

  /**
   * Schedules a fetched Block from 1x time `offsetSec` on, after the last one.
   * A fresh chain, or one whose last Block has already ended on the clock, starts a START_LEAD after it. Returns false when nothing was left to play.
   */
  place(
    block: number,
    speed: number,
    fetched: FetchedBlock,
    lengths: Lengths,
    offsetSec: number,
    onEnded: (id: number) => void,
  ): boolean {
    const rate = fetched.sampleRate;
    const total = fetched.samples.length / rate;
    const scale: Scale = {
      speech1x: lengths.speechSec,
      pause1x: lengths.pauseSec,
      speechAudio: Math.min(fetched.speechSeconds, total),
      pauseAudio: Math.max(0, total - fetched.speechSeconds),
    };
    const first = Math.min(
      fetched.samples.length,
      Math.round(audioAt(scale, offsetSec) * rate),
    );
    const samples = fetched.samples.subarray(first);
    if (samples.length === 0) {
      return false;
    }
    const last = this.slots.at(-1);
    const clock = this.output.currentTime;
    const at =
      last !== undefined && endOfSlot(last) > clock
        ? endOfSlot(last)
        : clock + START_LEAD;
    this.firstAt ??= at;
    this.count += 1;
    const id = this.count;
    const handle = this.output.schedule(
      { samples, sampleRate: rate },
      at,
      () => {
        onEnded(id);
      },
    );
    const length = samples.length / rate;
    this.slots.push({
      id,
      block,
      at,
      length,
      from: first / rate,
      scale,
      handle,
    });
    this.log?.({ kind: "scheduled", block, speed, at, clock, seconds: length });
    return true;
  }

  /** Silences every scheduled Block. */
  clear(): void {
    for (const slot of this.slots) {
      slot.handle.stop();
    }
    this.slots = [];
  }

  /** Forgets Blocks that ended more than the look-back ago. */
  prune(): void {
    const horizon = this.output.currentTime - KEEP_BEHIND;
    this.slots = this.slots.filter((slot) => endOfSlot(slot) >= horizon);
  }
}
