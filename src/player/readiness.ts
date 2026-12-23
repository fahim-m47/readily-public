import type { BlockState, Cursor } from "../engine/wire";

/** The share of the measured pace the start rule counts on. */
const PACE_MARGIN = 0.8;

// The length prior: this many characters at this many characters a second
// stand in for text not yet measured, so one short title does not skew the rate.
const PRIOR_CHARACTERS = 5000;
const CHARACTERS_PER_SECOND = 15.5;

/** What the player holds of one Block: its length in the Source and its state. */
export interface BlockRecord {
  chars: number;
  state: BlockState;
  /** Wall clock (ms) when the player saw the Block's making event. */
  makingAt: number | null;
}

/** One Block ahead of the playhead, in 1x seconds. */
interface Span {
  ready: boolean;
  sec: number;
}

/**
 * True when playback from the first span would never run out of ready audio,
 * with the pending spans made at PACE_MARGIN of `pace`. `spentSec` is the head
 * start of the one Block in hand. Failed Blocks are not in `spans`.
 */
function staysAhead(
  spans: readonly Span[],
  pace: number,
  speed: number,
  spentSec: number,
): boolean {
  let ahead = 0;
  let credit = spentSec;
  for (const span of spans) {
    if (!span.ready) {
      ahead -= Math.max(0, span.sec / (pace * PACE_MARGIN) - credit);
      credit = 0;
      if (ahead <= 0) {
        return false;
      }
    }
    ahead += span.sec / speed;
  }
  return true;
}

/** What the start rule and the waiting readout need to know of the position. */
export interface Assessment {
  /** The Block at the position is made. */
  positionReady: boolean;
  /** The start rule passes: playback from the position would stay ahead. */
  ahead: boolean;
  /** 1x seconds of made audio from the position to the first Block not made. */
  readySeconds: number;
  /** Seconds until the rule would pass at the measured pace, or null. */
  etaSeconds: number | null;
}

function audioSec(state: Extract<BlockState, { kind: "ready" }>): number {
  return state.speechSec + state.pauseSec;
}

interface Measured {
  /** Seconds of audio per character, leaning on the prior until text is measured. */
  rate: number;
  /** Seconds of audio made per second of making, or null when none is timed. */
  pace: number | null;
}

/** The rate over every made Block and the pace over those that were timed. */
function measure(blocks: readonly BlockRecord[]): Measured {
  let sec = 0;
  let chars = 0;
  let timedSec = 0;
  let timedMaking = 0;
  for (const block of blocks) {
    if (block.state.kind !== "ready") {
      continue;
    }
    sec += audioSec(block.state);
    chars += block.chars;
    if (block.state.madeInSec > 0) {
      timedSec += audioSec(block.state);
      timedMaking += block.state.madeInSec;
    }
  }
  return {
    rate:
      (sec + PRIOR_CHARACTERS / CHARACTERS_PER_SECOND) /
      (chars + PRIOR_CHARACTERS),
    pace: timedMaking > 0 ? timedSec / timedMaking : null,
  };
}

/** The Blocks from the position on in play order, failed ones left out. */
function spansFrom(
  blocks: readonly BlockRecord[],
  position: Cursor,
  rate: number,
): Span[] {
  const spans: Span[] = [];
  for (const [n, block] of blocks.entries()) {
    if (n < position.block || block.state.kind === "failed") {
      continue;
    }
    const skipped = n === position.block ? position.offsetSec : 0;
    spans.push(
      block.state.kind === "ready"
        ? { ready: true, sec: Math.max(0, audioSec(block.state) - skipped) }
        : { ready: false, sec: block.chars * rate },
    );
  }
  return spans;
}

/** Wall seconds spent on the Block in hand, when it is the first one not made. */
function spentOn(
  blocks: readonly BlockRecord[],
  position: Cursor,
  now: number,
): number {
  const inHand = blocks
    .slice(position.block)
    .find(
      (block) => block.state.kind !== "ready" && block.state.kind !== "failed",
    );
  return inHand?.makingAt == null
    ? 0
    : Math.max(0, (now - inHand.makingAt) / 1000);
}

/** The wait until the rule passes if the pending Blocks are made in order at `pace`. */
function etaOf(
  spans: readonly Span[],
  pace: number,
  speed: number,
  spent: number,
): number | null {
  const made = spans.map((span) => ({ ...span }));
  let waited = 0;
  let credit = spent;
  for (const span of made) {
    if (span.ready) {
      continue;
    }
    waited += Math.max(0, span.sec / pace - credit);
    credit = 0;
    span.ready = true;
    if (made[0]?.ready && staysAhead(made, pace, speed, 0)) {
      return waited;
    }
  }
  return null;
}

/**
 * Reads the start rule and the waiting readout off the Blocks. Without a timed
 * Block the rule holds only while nothing is pending, since there is no pace to
 * project from.
 */
export function assess(
  blocks: readonly BlockRecord[],
  position: Cursor,
  speed: number,
  now: number,
): Assessment {
  const { rate, pace } = measure(blocks);
  const spans = spansFrom(blocks, position, rate);
  const spent = spentOn(blocks, position, now);
  const firstPending = spans.findIndex((span) => !span.ready);
  const ready = firstPending === -1 ? spans : spans.slice(0, firstPending);
  const ahead =
    pace === null ? firstPending === -1 : staysAhead(spans, pace, speed, spent);
  return {
    positionReady: spans[0]?.ready ?? false,
    ahead,
    readySeconds: ready.reduce((sum, span) => sum + span.sec, 0),
    etaSeconds:
      pace === null || ahead ? null : etaOf(spans, pace, speed, spent),
  };
}
