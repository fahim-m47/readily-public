import type { DiskUsage, Settings } from "../engine/wire";

// The disk as the retention view shows it: nothing while a measure is on its
// way, then what the last measuring request found or why it could not.
export type Disk =
  | { state: "unmeasured" }
  | { state: "measured"; usage: DiskUsage }
  | { state: "failed"; failure: string };

// What `useSettings` holds, and the request numbers that decide which
// answers it keeps. Every read that answers into this state takes the next
// number when it goes out.
export interface SettingsState {
  // What the Engine last said is stored, or `null` before it has answered
  // and after the read on connect failed.
  settings: Settings | null;
  // Why the read on connect failed, as a sentence.
  failure: string | null;
  disk: Disk;
  // The number of the newest read sent.
  sent: number;
  // A read numbered below this may hold settings older than those held: a
  // write was applied after it went out, a read sent after it was kept, or
  // it was sent to an Engine that has since been replaced.
  fresh: number;
  // The newest read whose answer was kept, or the next to go out once a
  // write was applied: a failure below it leaves settings newer than it read.
  kept: number;
  // The newest read on connect: only its failure says the settings are gone.
  connect: number;
  // The read whose figures the disk waits for, or `null` once a write that
  // measured the disk has answered for it.
  measure: number | null;
}

// What happened. `connected`, `measuring` and `rereading` send a read that
// takes the number `sent` holds after them; `answered` and `failed` carry it.
export type SettingsEvent =
  // The Engine became ready, and the read on connect went out. It measures
  // the disk too when the disk is still waiting for figures or has none.
  | { type: "connected" }
  // A reader opened the disk figures, and a measuring read went out.
  | { type: "measuring" }
  // A write failed, and a read went out to find what it left: the Engine may
  // have stored the change and lost the answer, or run the clean-up before a
  // refusal. Like the read on connect, its failure takes the settings away,
  // and it measures the disk when the write did.
  | { type: "rereading"; measure: boolean }
  | { type: "answered"; id: number; reply: Settings }
  | { type: "failed"; id: number; failure: string }
  // A write was applied. A write that measured the disk answers with it.
  | { type: "applied"; reply: Settings };

export const UNREAD: SettingsState = {
  settings: null,
  failure: null,
  disk: { state: "unmeasured" },
  sent: 0,
  fresh: 0,
  kept: 0,
  connect: 0,
  measure: null,
};

const measured = (usage: DiskUsage): Disk => ({ state: "measured", usage });

const answered = (state: SettingsState, id: number, reply: Settings): SettingsState => {
  const disk = id === state.measure && reply.diskUsage ? measured(reply.diskUsage) : state.disk;
  if (id < state.fresh) return { ...state, disk };
  return { ...state, disk, settings: reply, failure: null, fresh: id, kept: id };
};

const failed = (state: SettingsState, id: number, failure: string): SettingsState => {
  const disk: Disk = id === state.measure ? { state: "failed", failure } : state.disk;
  if (id !== state.connect || id < state.kept) return { ...state, disk };
  return { ...state, disk, settings: null, failure };
};

// Every read sent before a write was applied may hold what it replaced.
const applied = (state: SettingsState, reply: Settings): SettingsState => {
  const settled = { ...state, settings: reply, failure: null, fresh: state.sent + 1, kept: state.sent + 1 };
  return reply.diskUsage ? { ...settled, disk: measured(reply.diskUsage), measure: null } : settled;
};

// Folds one event into the settings binding. A request's number decides
// what its answer may replace: an answer never undoes a newer one, a
// failure takes the settings away only for the newest read on connect with
// nothing newer kept, and the disk takes only the newest measure's outcome.
export const transition = (state: SettingsState, event: SettingsEvent): SettingsState => {
  const next = state.sent + 1;
  switch (event.type) {
    case "connected":
      // A disk still waiting for figures, or left without them, is measured
      // by the read on connect: its measure may have gone to the Engine that
      // was replaced.
      return state.measure === null || state.disk.state === "measured"
        ? { ...state, sent: next, fresh: next, connect: next }
        : { ...state, sent: next, fresh: next, connect: next, measure: next, disk: { state: "unmeasured" } };
    case "measuring":
      return { ...state, sent: next, measure: next, disk: { state: "unmeasured" } };
    case "rereading":
      return { ...state, sent: next, fresh: next, connect: next, measure: event.measure ? next : state.measure };
    case "answered":
      return answered(state, event.id, event.reply);
    case "failed":
      return failed(state, event.id, event.failure);
    case "applied":
      return applied(state, event.reply);
  }
};
