import { useCallback, useEffect, useRef, useState } from "react";
import type { EngineClient } from "../engine/types";
import type { Settings, SettingsApplied, SettingsChange } from "../engine/wire";
import { type Disk, type SettingsEvent, transition, UNREAD } from "./settingsState";

// `/settings` as the whole shell sees it, held once in `App`: the Voice, the
// Playback Speed, the per-Voice dials and retention are slices of this one
// record, read once when the Engine becomes ready and kept from every reply.
export interface SettingsBinding {
  // What the Engine last said is stored, or `null` before it has answered
  // and after the read on connect failed.
  settings: Settings | null;
  // Why the read on connect failed, as a sentence. Cleared by the next answer.
  failure: string | null;
  // The disk, measured only when asked. A measure that fails says so here
  // and leaves `settings` alone, so a reader who opened Settings can still
  // narrate.
  disk: Disk;
  // Read again with the disk measured, for the view that shows the figures.
  // The figures from the last time are dropped until this one answers.
  measure: () => void;
  // Write a change after every change asked for before it. A function is
  // given the stored settings when its turn comes, so a change built on
  // what is stored never builds on a reply that a write still in flight is
  // about to replace. When the Engine has replaced those settings since, the
  // change is built again on a fresh read and sent once more. Resolves with
  // the Engine's reply. Rejects with its refusal or a lost answer, and reads
  // the settings again, measuring the disk when the write did: neither says
  // whether the change was stored. The next change waits for that read.
  change: (
    change: SettingsChange | ((stored: Settings) => SettingsChange),
    measure?: boolean,
  ) => Promise<SettingsApplied>;
}

const sentence = (error: unknown) =>
  error instanceof Error ? error.message : "Your settings could not be read.";

export const useSettings = (
  client: Pick<EngineClient, "settings" | "changeSettings">,
  connected: boolean,
): SettingsBinding => {
  // The state lives in a ref as well, so a change whose turn has come builds
  // on the newest stored settings, not on the last render's.
  const state = useRef(UNREAD);
  const [view, setView] = useState(UNREAD);
  // Writes in the order asked for, and the read again after each that failed,
  // so the next write builds on what the Engine holds. A write built on
  // settings the Engine has replaced anyway, as when a failed write is stored
  // after that read, is refused and built again. Other reads stay off it, so
  // a write the Engine never answers cannot keep the Settings sheet from
  // reading.
  const queue = useRef<Promise<unknown>>(Promise.resolve());

  const step = useCallback((event: SettingsEvent) => {
    state.current = transition(state.current, event);
    setView(state.current);
  }, []);

  // Sends the read an event says went out, under the number it was given.
  // Settles once its answer or failure has been folded in.
  const read = useCallback(
    (event: Extract<SettingsEvent, { type: "connected" | "measuring" | "rereading" }>) => {
      step(event);
      const { sent: id, measure } = state.current;
      return client.settings(id === measure).then(
        (reply) => { step({ type: "answered", id, reply }); },
        (error: unknown) => { step({ type: "failed", id, failure: sentence(error) }); },
      );
    },
    [client, step],
  );

  useEffect(() => { if (connected) void read({ type: "connected" }); }, [connected, read]);

  const measure = useCallback(() => { void read({ type: "measuring" }); }, [read]);

  const change = useCallback<SettingsBinding["change"]>(
    (next, measure = false) => {
      const write = queue.current.then(async () => {
        const send = (stored: Settings) =>
          client.changeSettings(typeof next === "function" ? next(stored) : next, stored.revision, measure);
        let reply = await send(state.current.settings ?? (await client.settings()));
        if (reply === "stale") reply = await send(await client.settings());
        if (reply === "stale") throw new Error("Your settings changed while this change was being saved. Try again.");
        step({ type: "applied", reply });
        return reply;
      });
      queue.current = write.catch(() => read({ type: "rereading", measure }));
      return write;
    },
    [client, read, step],
  );

  const { settings, failure, disk } = view;
  return { settings, failure, disk, measure, change };
};
