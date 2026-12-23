import type { PlayerLog } from "../player/player";

declare global {
  interface Window {
    __rd?: { log: unknown[] };
  }
}

// Hands the player's schedule records to a script that drives the app in the
// test VM. That script installs `window.__rd` (scripts/vm/ui.py) and drains
// its log, which already carries the highlight changes; without it this does
// nothing. Each record is stamped with the wall clock in ms, as the others
// there are, and keeps its own audio-clock fields for lining the schedule up
// with a recording.
export const logToObserver = (record: PlayerLog) => {
  window.__rd?.log.push({
    k: "player",
    t: performance.timeOrigin + performance.now(),
    ...record,
  });
};
