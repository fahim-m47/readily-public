import { act, renderHook, waitFor } from "@testing-library/react";
import { expect, test } from "vitest";
import type { Overrides } from "../engine/wire";
import { settingsEngine } from "../engine/client.testing";
import type { EngineClient, VoiceSelection } from "../engine/types";
import { useControls } from "./useControls";
import { useSettings } from "./useSettings";

const MODEL = "supertonic:66m";
const PRESETS: Overrides = { steps: 8, decode_mode: "streaming" };
const VOICE: VoiceSelection = { modelId: MODEL, voiceId: "M1" };

const engineWith = (saved: Record<string, Overrides>, refuse?: (patch: Record<string, unknown>) => string | null) =>
  settingsEngine(
    { modelId: MODEL, voiceId: "M1", speed: 1, audioBudgetBytes: 1, keepAudioDays: null, overrides: { [MODEL]: saved } },
    refuse,
  );

// The dials as `App` holds them: a slice of the one settings binding.
const mount = async (client: EngineClient, voiceId = "M1") => {
  const hook = renderHook(
    ({ voice }: { voice: VoiceSelection }) => useControls(useSettings(client, true), voice, PRESETS),
    { initialProps: { voice: { modelId: MODEL, voiceId } } },
  );
  await waitFor(() => { expect(hook.result.current.settings).not.toBe(null); });
  return hook;
};

test("one Voice's controls are never shown under another Voice's name", async () => {
  const engine = engineWith({ M1: { decode_mode: "M1" }, M2: { decode_mode: "M2" } });
  await engine.ready;
  const { result, rerender } = await mount(engine.client);
  expect(result.current.settings?.overrides["decode_mode"]).toBe("M1");

  rerender({ voice: { modelId: MODEL, voiceId: "M2" } });
  expect(result.current.settings?.overrides["decode_mode"]).toBe("M2");
});

test("a read that fails leaves a sentence about the Voice and no settings", async () => {
  const engine = engineWith({});
  await engine.ready;
  const client = { ...engine.client, settings: () => Promise.reject(new Error("offline")) };
  const { result } = renderHook(() => useControls(useSettings(client, true), { modelId: MODEL, voiceId: "M1" }, PRESETS));

  await waitFor(() => {
    expect(result.current.failure).toBe(
      "Controls could not be read. Select a different Voice and come back to try again.",
    );
  });
  expect(result.current.settings).toBe(null);
});

test("changing one dial sends it on top of what is saved and keeps the Engine's answer", async () => {
  const engine = engineWith({ M1: { decode_mode: "M1" } });
  await engine.ready;
  const { result } = await mount(engine.client);

  await act(async () => { await result.current.save("steps", 20); });
  expect(engine.record.patches).toEqual([{ overrides: { [MODEL]: { M1: { decode_mode: "M1", steps: 20 } } } }]);
  expect(result.current.settings?.effectiveValues["steps"]).toBe(20);
  expect(result.current.settings?.presets).toEqual(PRESETS);
});

test("back to preset drops that one dial and leaves the rest", async () => {
  const engine = engineWith({ M1: { steps: 20, decode_mode: "M1" } });
  await engine.ready;
  const { result } = await mount(engine.client);

  await act(async () => { await result.current.save("steps", undefined); });
  expect(engine.record.patches).toEqual([{ overrides: { [MODEL]: { M1: { decode_mode: "M1" } } } }]);
  expect(result.current.settings?.effectiveValues["steps"]).toBe(8);
});

// The Engine refuses a `null` for any field but `keepAudioDays`, and the fake does too.
test("back to preset on the last dial sends the Voice's empty record, never a null", async () => {
  const engine = engineWith({ M1: { steps: 20 } });
  await engine.ready;
  const { result } = await mount(engine.client);

  await act(async () => { await result.current.save("steps", undefined); });
  expect(engine.record.patches).toEqual([{ overrides: { [MODEL]: { M1: {} } } }]);
  expect(result.current.settings?.overrides).toEqual({});
});

test("two quick changes are sent one after the other, the second on top of the first", async () => {
  const engine = engineWith({});
  await engine.ready;
  const { result } = await mount(engine.client);

  await act(async () => {
    await Promise.all([result.current.save("steps", 20), result.current.save("seed", 7)]);
  });
  expect(engine.record.patches).toEqual([
    { overrides: { [MODEL]: { M1: { steps: 20 } } } },
    { overrides: { [MODEL]: { M1: { steps: 20, seed: 7 } } } },
  ]);
});

test("a change the Engine stored but whose answer was lost is kept by the change queued behind it", async () => {
  const engine = engineWith({});
  await engine.ready;
  let lose = true;
  const client = {
    ...engine.client,
    changeSettings: async (...args: Parameters<EngineClient["changeSettings"]>) => {
      const reply = await engine.client.changeSettings(...args);
      if (lose) {
        lose = false;
        throw new Error("The Engine did not answer.");
      }
      return reply;
    },
  };
  const { result } = await mount(client);

  await act(async () => {
    await Promise.allSettled([result.current.save("steps", 20), result.current.save("seed", 7)]);
  });
  expect((await engine.client.settings()).overrides).toEqual({ [MODEL]: { M1: { steps: 20, seed: 7 } } });
  expect(result.current.settings?.overrides).toEqual({ steps: 20, seed: 7 });
});

test("a change the Engine stores only after the app gave up on it is kept by the change queued behind it", async () => {
  const engine = engineWith({});
  await engine.ready;
  let late: Parameters<EngineClient["changeSettings"]> | null = null;
  let given = false;
  const client = {
    ...engine.client,
    // The Engine holds the first change past the app's limit, and stores it
    // just after it answers the read that follows.
    settings: async (measure?: boolean) => {
      const reply = await engine.client.settings(measure);
      if (late !== null) {
        const held = late;
        late = null;
        await engine.client.changeSettings(...held);
      }
      return reply;
    },
    changeSettings: (...args: Parameters<EngineClient["changeSettings"]>) => {
      if (given) return engine.client.changeSettings(...args);
      given = true;
      late = args;
      return Promise.reject(new Error("The Engine did not answer."));
    },
  };
  const { result } = await mount(client);

  await act(async () => {
    await Promise.allSettled([result.current.save("steps", 20), result.current.save("seed", 7)]);
  });
  expect((await engine.client.settings()).overrides).toEqual({ [MODEL]: { M1: { steps: 20, seed: 7 } } });
  expect(result.current.settings?.overrides).toEqual({ steps: 20, seed: 7 });
});

test.each(["fails", "answers"])(
  "a change whose answer was lost is kept when the Engine is replaced while the read after it is out and that read %s",
  async (outcome) => {
    const engine = engineWith({});
    await engine.ready;
    let lose = true;
    // The read after the lost answer, then the read on connect: each waits
    // until the test lets it go.
    const held: { resolve: () => void; reject: (error: Error) => void }[] = [];
    const client = {
      ...engine.client,
      settings: async (measure?: boolean) => {
        if (!lose && held.length < 2) await new Promise<void>((resolve, reject) => held.push({ resolve, reject }));
        return engine.client.settings(measure);
      },
      changeSettings: async (...args: Parameters<EngineClient["changeSettings"]>) => {
        const reply = await engine.client.changeSettings(...args);
        if (lose) {
          lose = false;
          throw new Error("The Engine did not answer.");
        }
        return reply;
      },
    };
    const hook = renderHook(
      ({ connected }: { connected: boolean }) => useControls(useSettings(client, connected), VOICE, PRESETS),
      { initialProps: { connected: true } },
    );
    await waitFor(() => { expect(hook.result.current.settings).not.toBe(null); });

    const both = Promise.allSettled([hook.result.current.save("steps", 20), hook.result.current.save("seed", 7)]);
    await waitFor(() => { expect(held).toHaveLength(1); });
    hook.rerender({ connected: false });
    hook.rerender({ connected: true });
    await waitFor(() => { expect(held).toHaveLength(2); });
    await act(async () => {
      if (outcome === "fails") held[0]?.reject(new Error("The Engine did not answer."));
      else held[0]?.resolve();
      await new Promise((settle) => setTimeout(settle, 20));
    });
    await act(async () => {
      held[1]?.resolve();
      await both;
    });
    expect((await engine.client.settings()).overrides).toEqual({ [MODEL]: { M1: { steps: 20, seed: 7 } } });
    expect(hook.result.current.settings?.overrides).toEqual({ steps: 20, seed: 7 });
  },
);

test("a change the Engine refuses rejects and leaves the old value showing", async () => {
  const engine = engineWith({ M1: { steps: 12 } }, () => "Steps must be between 1 and 30.");
  await engine.ready;
  const { result } = await mount(engine.client);

  await act(async () => {
    await expect(result.current.save("steps", 99)).rejects.toThrow("Steps must be between 1 and 30.");
  });
  expect(result.current.settings?.effectiveValues["steps"]).toBe(12);
});

test("a Voice with nothing saved shows the entry's presets, and its Overrides on top", async () => {
  const engine = engineWith({ M1: { steps: 12 } });
  await engine.ready;
  const { result, rerender } = await mount(engine.client);
  expect(result.current.settings?.effectiveValues).toEqual({ steps: 12, decode_mode: "streaming" });

  rerender({ voice: { modelId: MODEL, voiceId: "M2" } });
  expect(result.current.settings?.overrides).toEqual({});
  expect(result.current.settings?.effectiveValues).toEqual(PRESETS);
});
