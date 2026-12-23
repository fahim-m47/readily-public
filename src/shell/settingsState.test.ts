import { expect, test } from "vitest";
import type { Settings } from "../engine/wire";
import { type SettingsEvent, transition, UNREAD } from "./settingsState";

const STORED: Settings = {
  version: 1,
  revision: "r1",
  modelId: "kokoro:82m",
  voiceId: "af_heart",
  speed: 1,
  audioBudgetBytes: 1024,
  keepAudioDays: null,
  diskUsage: null,
  overrides: {},
};
const DISK = { modelsBytes: 10, audioBytes: 20 };

const fold = (events: SettingsEvent[]) => events.reduce(transition, UNREAD);

test("a read on connect that fails after a newer read was kept leaves the settings", () => {
  const state = fold([
    { type: "connected" },
    { type: "measuring" },
    { type: "answered", id: 2, reply: { ...STORED, diskUsage: DISK } },
    { type: "failed", id: 1, failure: "Load failed" },
  ]);

  expect(state).toMatchObject({ settings: { ...STORED, diskUsage: DISK }, failure: null });
});

test("a read on connect that fails while the only newer read also failed takes the settings away", () => {
  const state = fold([
    { type: "connected" },
    { type: "answered", id: 1, reply: STORED },
    { type: "connected" },
    { type: "rereading", measure: true },
    { type: "failed", id: 3, failure: "Load failed" },
    { type: "failed", id: 2, failure: "Load failed" },
  ]);

  expect(state).toMatchObject({ settings: null, failure: "Load failed" });
});

test("a read that answers after one sent later was kept does not replace it", () => {
  const state = fold([
    { type: "connected" },
    { type: "measuring" },
    { type: "answered", id: 2, reply: { ...STORED, speed: 2, diskUsage: DISK } },
    { type: "answered", id: 1, reply: STORED },
  ]);

  expect(state.settings?.speed).toBe(2);
});
