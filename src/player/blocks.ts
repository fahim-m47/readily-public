import type { BlockInfo, BlockState, Cursor, StreamMessage } from "../engine/wire";
import type { Lengths } from "./chain";
import { assess, type BlockRecord } from "./readiness";

function recordOf(info: BlockInfo, now: number): BlockRecord {
  return {
    chars: info.end - info.start,
    state: info.state,
    makingAt: info.state.kind === "making" ? now : null,
  };
}

/** The made state of a Block, the part of it the player schedules from. */
export type ReadyState = Extract<BlockState, { kind: "ready" }>;

/** What the Engine has said about each Block of the Narration, from its stream. */
export class Blocks {
  readonly records: BlockRecord[] = [];

  /** Takes in a snapshot or a Block's change; `now` times a Block's making. */
  apply(message: StreamMessage, now: number): void {
    switch (message.event) {
      case "snapshot":
        this.records.splice(
          0,
          this.records.length,
          ...message.data.blocks.map((info) => recordOf(info, now)),
        );
        break;
      case "block": {
        const record = this.records.at(message.data.n);
        if (record !== undefined) {
          record.state = message.data.state;
          record.makingAt = message.data.state.kind === "making" ? now : null;
        }
        break;
      }
      case "done":
        break;
    }
  }

  /** The start rule's reading of the Narration from `position` at `speed`, now. */
  assess(position: Cursor, speed: number): ReturnType<typeof assess> {
    return assess(this.records, position, speed, Date.now());
  }

  /** The first Block from `from` on that has not failed, or null past the last. */
  firstPlayable(from: number): number | null {
    let block = from;
    while (this.records.at(block)?.state.kind === "failed") {
      block += 1;
    }
    return block < this.records.length ? block : null;
  }

  /** `from` moved off a failed Block to the next one, or null when none is left to play. */
  landing(from: Cursor): Cursor | null {
    const block = this.firstPlayable(from.block);
    if (block === null) {
      return null;
    }
    return block === from.block ? from : { block, offsetSec: 0 };
  }

  /**
   * Where a seek lands: a Block that is not made has no audio to land inside,
   * so it lands at its start, and an offset at or past a made Block's end is
   * the start of the Block after it, which is the one that sounds.
   */
  seekLanding(target: Cursor): Cursor {
    const made = this.readyState(target.block);
    if (made === null) {
      return { block: target.block, offsetSec: 0 };
    }
    return target.offsetSec >= made.speechSec + made.pauseSec
      ? { block: target.block + 1, offsetSec: 0 }
      : target;
  }

  readyState(block: number): ReadyState | null {
    const state = this.records.at(block)?.state;
    return state?.kind === "ready" ? state : null;
  }

  /** The first Block from `from` on that has not failed, if it is made: what the chain needs to place it. */
  nextReady(from: number): (Lengths & { block: number }) | null {
    const block = this.firstPlayable(from);
    const state = block === null ? null : this.readyState(block);
    return block === null || state === null
      ? null
      : { block, speechSec: state.speechSec, pauseSec: state.pauseSec };
  }

  /** The Engine's message when every Block failed, so there is nothing to play. */
  failure(): string | null {
    const first = this.records.at(0)?.state;
    const every = this.records.every((block) => block.state.kind === "failed");
    return every && first?.kind === "failed" ? first.message : null;
  }
}
