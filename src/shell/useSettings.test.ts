import { act, renderHook } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import type { Settings, SettingsApplied, SettingsChange } from "../engine/wire";
import { useSettings } from "./useSettings";

const STORED: Settings = {
  version: 1,
  revision: "r1",
  modelId: "qwen3-tts:0.6b",
  voiceId: "Chelsie",
  speed: 1,
  audioBudgetBytes: 1024,
  keepAudioDays: null,
  diskUsage: null,
  overrides: {},
};
const DISK = { modelsBytes: 10, audioBytes: 20 };

type Reads = { measure: boolean; answer: (reply: Settings) => void; refuse: (error: Error) => void }[];

// A client whose every request waits for the test to answer it, in any order.
const engine = () => {
  const reads: Reads = [];
  const writes: {
    change: SettingsChange;
    revision: string;
    answer: (reply: Settings) => void;
    stale: () => void;
    refuse: (error: Error) => void;
  }[] = [];
  const client = {
    settings: vi.fn(
      (measure?: boolean) =>
        new Promise<Settings>((answer, refuse) => {
          reads.push({ measure: measure ?? false, answer, refuse });
        }),
    ),
    changeSettings: vi.fn(
      (change: SettingsChange, revision: string) =>
        new Promise<SettingsApplied | "stale">((resolve, refuse) => {
          writes.push({
            change,
            revision,
            answer: (reply) => { resolve({ ...reply, evictedBytes: 0 }); },
            stale: () => { resolve("stale"); },
            refuse,
          });
        }),
    ),
  };
  return { client, reads, writes };
};

// Lets queued requests go out, answers one, and lets the answer land.
const settle = () => new Promise((resolve) => { setTimeout(resolve, 0); });
const answered = (action: () => void) => act(async () => { await settle(); action(); await settle(); });

test("the settings are read once when the Engine is ready, and again after it restarts", async () => {
  const { client, reads } = engine();
  const { result, rerender } = renderHook(({ connected }) => useSettings(client, connected), {
    initialProps: { connected: true },
  });
  await answered(() => reads[0]?.answer(STORED));
  expect(result.current.settings).toEqual(STORED);
  expect(client.settings).toHaveBeenCalledOnce();

  rerender({ connected: false });
  rerender({ connected: true });
  expect(client.settings).toHaveBeenCalledTimes(2);
});

test.each([
  ["fails", (read: Reads[number]) => { read.refuse(new Error("Load failed")); }],
  ["answers", (read: Reads[number]) => { read.answer({ ...STORED, voiceId: "Ethan" }); }],
])("a read from before the Engine restarted that %s late does not undo the newer settings", async (_, reply) => {
  const { client, reads } = engine();
  const { result, rerender } = renderHook(({ connected }) => useSettings(client, connected), {
    initialProps: { connected: true },
  });
  rerender({ connected: false });
  rerender({ connected: true });
  await answered(() => reads[1]?.answer(STORED));
  await answered(() => { if (reads[0]) reply(reads[0]); });

  expect({ settings: result.current.settings, failure: result.current.failure }).toEqual({ settings: STORED, failure: null });
});

test("a read a write overlapped does not undo the write, whatever it answers", async () => {
  const { client, reads, writes } = engine();
  const { result } = renderHook(() => useSettings(client, true));

  // Before the settings are read, a write reads the ones it builds on.
  act(() => { void result.current.change({ voiceId: "Ethan" }); });
  await answered(() => reads[1]?.answer(STORED));
  await answered(() => writes[0]?.answer({ ...STORED, voiceId: "Ethan" }));
  await answered(() => reads[0]?.answer(STORED));
  expect(result.current.settings?.voiceId).toBe("Ethan");

  act(() => { result.current.measure(); });
  act(() => { void result.current.change({ voiceId: "Aiden" }); });
  await answered(() => writes[1]?.answer({ ...STORED, voiceId: "Aiden" }));
  await answered(() => reads[2]?.refuse(new Error("The voice settings table is missing.")));
  expect(result.current.settings?.voiceId).toBe("Aiden");
  expect(result.current.failure).toBe(null);
});

test("a change built on what is stored builds on the reply to the write before it", async () => {
  const { client, reads, writes } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));

  act(() => {
    void result.current.change({ speed: 2 });
    void result.current.change((stored) => ({ speed: stored.speed + 1 }));
  });
  await answered(() => writes[0]?.answer({ ...STORED, speed: 2 }));
  expect(writes[1]?.change).toEqual({ speed: 3 });
});

test("a change built on settings the Engine has replaced is built again on a fresh read, once", async () => {
  const { client, reads, writes } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));

  let saved: Promise<unknown> = Promise.resolve();
  act(() => { saved = result.current.change((stored) => ({ speed: stored.speed + 1 })); });
  await answered(() => writes[0]?.stale());
  await answered(() => reads[1]?.answer({ ...STORED, revision: "r2", speed: 2 }));
  expect(writes[1]).toMatchObject({ change: { speed: 3 }, revision: "r2" });

  await answered(() => writes[1]?.stale());
  await expect(saved).rejects.toThrow("Your settings changed while this change was being saved.");
  expect(reads).toHaveLength(3);
});

test("a refused write rejects with the Engine's sentence and reads what is enforced", async () => {
  const { client, reads, writes } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));

  let refused: Promise<unknown> = Promise.resolve();
  act(() => { refused = result.current.change({ audioBudgetBytes: 1 }, true); });
  await answered(() => writes[0]?.refuse(new Error("No.")));
  await expect(refused).rejects.toThrow("No.");
  expect(reads[1]?.measure).toBe(true);

  await answered(() => reads[1]?.answer({ ...STORED, audioBudgetBytes: 512, diskUsage: DISK }));
  expect(result.current.settings?.audioBudgetBytes).toBe(512);
  expect(result.current.disk).toEqual({ state: "measured", usage: DISK });
});

test.each([
  ["the settings", (read: Reads[number]) => { read.answer(STORED); }, { settings: STORED, failure: null }],
  ["why they are missing", (read: Reads[number]) => { read.refuse(new Error("unreadable")); }, { settings: null, failure: "unreadable" }],
])("a write that fails before the first read answers still leaves %s", async (_, reply, left) => {
  const { client, reads, writes } = engine();
  const { result } = renderHook(() => useSettings(client, true));

  act(() => { void result.current.change({ speed: 2 }).catch(() => undefined); });
  await answered(() => reads[1]?.answer(STORED));
  await answered(() => writes[0]?.refuse(new Error("Engine hiccup.")));
  for (const read of reads) await answered(() => { reply(read); });

  expect({ settings: result.current.settings, failure: result.current.failure }).toEqual(left);
});

test("a write that fails reads the settings again, and says why when that read fails too", async () => {
  const { client, reads, writes } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));

  act(() => { void result.current.change({ voiceId: "Ethan" }).catch(() => undefined); });
  await answered(() => writes[0]?.refuse(new Error("The Engine did not answer.")));
  expect(reads).toHaveLength(2);
  await answered(() => reads[1]?.refuse(new Error("unreadable")));

  expect(result.current.settings).toBe(null);
  expect(result.current.failure).toBe("unreadable");
});

test("a measured disk stands through writes that do not measure it", async () => {
  const { client, reads, writes } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));

  act(() => { result.current.measure(); });
  act(() => { void result.current.change({ speed: 2 }); });
  await answered(() => writes[0]?.answer({ ...STORED, speed: 2 }));
  await answered(() => reads[1]?.answer({ ...STORED, diskUsage: DISK }));

  expect(result.current.disk).toEqual({ state: "measured", usage: DISK });
  expect(result.current.settings?.speed).toBe(2);
});

test("a measure that fails says so for the disk alone, and the settings stand", async () => {
  const { client, reads } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));

  act(() => { result.current.measure(); });
  await answered(() => reads[1]?.refuse(new Error("The audio folder could not be measured.")));

  expect(result.current.settings).toEqual(STORED);
  expect(result.current.failure).toBe(null);
  expect(result.current.disk).toEqual({ state: "failed", failure: "The audio folder could not be measured." });
});

test.each([
  ["answers", (read: Reads[number]) => { read.answer({ ...STORED, diskUsage: DISK }); }],
  ["fails", (read: Reads[number]) => { read.refuse(new Error("The audio folder could not be measured.")); }],
])("a measure from before Settings was reopened that %s late does not replace the newer figures", async (_, reply) => {
  const { client, reads } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));

  act(() => { result.current.measure(); });
  act(() => { result.current.measure(); });
  const later = { modelsBytes: 10, audioBytes: 5 };
  await answered(() => reads[2]?.answer({ ...STORED, diskUsage: later }));
  await answered(() => { if (reads[1]) reply(reads[1]); });

  expect(result.current.disk).toEqual({ state: "measured", usage: later });
});

test("measuring again shows no figures until the new ones answer", async () => {
  const { client, reads } = engine();
  const { result } = renderHook(() => useSettings(client, true));
  await answered(() => reads[0]?.answer(STORED));
  act(() => { result.current.measure(); });
  await answered(() => reads[1]?.answer({ ...STORED, diskUsage: DISK }));

  act(() => { result.current.measure(); });
  expect(result.current.disk).toEqual({ state: "unmeasured" });

  const later = { modelsBytes: 10, audioBytes: 5 };
  await answered(() => reads[2]?.answer({ ...STORED, diskUsage: later }));
  expect(result.current.disk).toEqual({ state: "measured", usage: later });
});
