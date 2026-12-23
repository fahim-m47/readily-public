import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { readyClient, settingsEngine } from "../engine/client.testing";
import { isObject } from "../engine/replies";
import type { EngineClient } from "../engine/types";
import SettingsSheet from "./SettingsSheet";
import { useSettings } from "./useSettings";

afterEach(cleanup);

const STORED = {
  modelId: "supertonic:66m",
  voiceId: "M1",
  speed: 1,
  audioBudgetBytes: 5 * 1024 ** 3,
  keepAudioDays: null,
  overrides: {},
};

// The sheet as `App` holds it: over the one settings binding.
function Shell({ client }: { client: EngineClient }) {
  const settings = useSettings(client, true);
  return (
    <SettingsSheet
      client={client}
      settings={settings}
      voice={{ selection: null, readFailed: false, notice: null, select: () => undefined }}
      dials={null}
      controls={{ settings: null, failure: null, save: async () => undefined }}
      readout={null}
      speed={1}
      onClose={() => undefined}
    />
  );
}

const openSheet = async () => {
  const engine = settingsEngine(STORED);
  await engine.ready;
  render(<Shell client={engine.client} />);
  return engine;
};

test("the retention view asks the Engine to measure the disk, and shows what it measured", async () => {
  await openSheet();
  expect(await screen.findByText(/of models and audio/)).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Audio to keep" })).toHaveProperty("value", String(5 * 1024 ** 3));
});

test("a knob is saved alone, and the measured disk stays on screen", async () => {
  const engine = await openSheet();
  await screen.findByText(/of models and audio/);
  fireEvent.change(screen.getByRole("combobox", { name: "Remove audio after" }), { target: { value: "30" } });
  await waitFor(() => { expect(engine.record.patches).toEqual([{ keepAudioDays: 30 }]); });
  expect(await screen.findByRole("combobox", { name: "Remove audio after" })).toHaveProperty("value", "30");
  expect(screen.getByText(/of models and audio/)).toBeTruthy();
});

test("a save the Engine never answers says so, and the next save still goes out", async () => {
  const patches: unknown[] = [];
  const { client, ready } = readyClient(async (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input);
    const measured = url.searchParams.get("diskUsage") === "true";
    const reply = { version: 1, revision: "r1", ...STORED, diskUsage: measured ? { modelsBytes: 1, audioBytes: 2 } : null };
    if (init?.method !== "PATCH") return Response.json(reply);
    const change: unknown = JSON.parse(typeof init.body === "string" ? init.body : "");
    patches.push(change);
    if (patches.length > 1) return Response.json({ ...reply, ...(isObject(change) ? change : {}), evictedBytes: 0 });
    return await new Promise<never>((_, reject) => {
      init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
    });
  });
  await ready;
  render(<Shell client={client} />);
  await screen.findByText(/of models and audio/);

  vi.useFakeTimers();
  try {
    fireEvent.change(screen.getByRole("combobox", { name: "Remove audio after" }), { target: { value: "30" } });
    await act(() => vi.advanceTimersByTimeAsync(10_000));
  } finally {
    vi.useRealTimers();
  }
  expect(await screen.findByText("The Engine did not answer.")).toBeTruthy();

  fireEvent.change(await screen.findByRole("combobox", { name: "Remove audio after" }), { target: { value: "7" } });
  await waitFor(() => { expect(patches).toEqual([{ keepAudioDays: 30, revision: "r1" }, { keepAudioDays: 7, revision: "r1" }]); });
  expect(await screen.findByRole("combobox", { name: "Remove audio after" })).toHaveProperty("value", "7");
});
