import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import Dials from "./Dials";
import type { ControlSettings } from "./useControls";
import { isObject } from "../engine/replies";
import type { Control, ControlValue } from "../engine/wire";
import { settingsEngine } from "../engine/client.testing";
import type { EngineClient } from "../engine/types";
import { useControls } from "./useControls";
import { useSettings } from "./useSettings";

afterEach(cleanup);

const parameters: Record<string, Control> = {
  steps: { label: "Steps", kind: "integer", unit: "steps", description: "Generation steps", hardRange: { min: 1, max: 30, minExclusive: false }, recommendedRange: { min: 4, max: 12, minExclusive: false }, nullable: false },
  seed: { label: "Seed", kind: "integer", unit: "seed", description: "Generation seed", hardRange: { min: 0, max: null, minExclusive: false }, recommendedRange: null, nullable: true },
  trim_silence: { label: "Trim silence", kind: "boolean", unit: "on/off", description: "Cut silence at the ends" },
  decode_mode: { label: "Decode mode", kind: "choice", unit: "mode", description: "How audio is decoded", choices: ["streaming", "non-streaming"] },
};

const PRESETS = { steps: 8, seed: null, trim_silence: false, decode_mode: "streaming" };
const settingsWith = (overrides: Record<string, ControlValue>): ControlSettings => ({
  overrides,
  presets: PRESETS,
  effectiveValues: { ...PRESETS, ...overrides },
});
const SETTINGS = settingsWith({});

const mount = (settings: ControlSettings | null = SETTINGS, failure: string | null = null) => {
  const save = vi.fn<(key: string, value: ControlValue | undefined) => Promise<void>>(async () => {});
  const panel = (shown: ControlSettings | null) => (
    <Dials name="Supertonic · M1" parameters={parameters} settings={shown} failure={failure} save={save} />
  );
  const { rerender } = render(panel(settings));
  return { save, show: (shown: ControlSettings) => rerender(panel(shown)) };
};

test("every declared Control gets a field named and bounded by the schema", () => {
  mount();
  expect(screen.getByRole("spinbutton", { name: "Steps" })).toBeTruthy();
  expect(screen.getByRole("checkbox", { name: "Trim silence" })).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Decode mode" })).toBeTruthy();
  // The band worth exploring is the only range spelled out; the hard range
  // lives on the field itself.
  expect(screen.getByText("Generation steps Try 4 to 12.")).toBeTruthy();
  expect(screen.queryByText(/Hard range/)).toBeNull();
  const steps = screen.getByRole("spinbutton", { name: "Steps" });
  expect(steps).toHaveProperty("min", "1");
  expect(steps).toHaveProperty("max", "30");
  expect(steps).toHaveProperty("step", "1");
  expect(steps).toHaveProperty("required", true);
  expect(screen.getByRole("option", { name: "Non-streaming" })).toBeTruthy();
  expect(screen.getByText("Generation seed")).toBeTruthy();
});

test("a nullable Control with no value offers Automatic rather than a number", () => {
  mount();
  const seed = screen.getByRole("spinbutton", { name: "Seed" });
  expect(seed).toHaveProperty("value", "");
  expect(seed).toHaveProperty("placeholder", "Automatic");
});

test("a checkbox and a menu save the moment they move", async () => {
  const { save } = mount();
  fireEvent.click(screen.getByRole("checkbox", { name: "Trim silence" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith("trim_silence", true));
  fireEvent.change(screen.getByRole("combobox", { name: "Decode mode" }), {
    target: { value: "non-streaming" },
  });
  await waitFor(() => expect(save).toHaveBeenCalledWith("decode_mode", "non-streaming"));
});

test("a number is saved when the reader leaves it, and not for a value it already has", async () => {
  const { save } = mount();
  const steps = screen.getByRole("spinbutton", { name: "Steps" });
  fireEvent.blur(steps);
  expect(save).not.toHaveBeenCalled();
  fireEvent.change(steps, { target: { value: "20" } });
  expect(save).not.toHaveBeenCalled();
  fireEvent.blur(steps);
  await waitFor(() => expect(save).toHaveBeenCalledWith("steps", 20));
});

test("emptying a nullable number puts it back on Automatic, and emptying a required one saves nothing", async () => {
  const { save } = mount(settingsWith({ seed: 7, steps: 20 }));
  fireEvent.change(screen.getByRole("spinbutton", { name: "Steps" }), { target: { value: "" } });
  fireEvent.blur(screen.getByRole("spinbutton", { name: "Steps" }));
  expect(save).not.toHaveBeenCalled();
  expect(screen.getByRole("spinbutton", { name: "Steps" })).toHaveProperty("value", "20");
  fireEvent.change(screen.getByRole("spinbutton", { name: "Seed" }), { target: { value: "" } });
  fireEvent.blur(screen.getByRole("spinbutton", { name: "Seed" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith("seed", null));
});

test("only a dial on the reader's own value offers a way back, and says what the preset is", async () => {
  const { save } = mount(settingsWith({ steps: 20, seed: 7 }));
  expect(screen.getAllByRole("button", { name: /: back to preset$/ })).toHaveLength(2);
  expect(screen.getByText("Your setting. The preset is 8.")).toBeTruthy();
  expect(screen.getByText("Your setting. The preset is automatic.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Steps: back to preset" }));
  await waitFor(() => expect(save).toHaveBeenCalledWith("steps", undefined));
  expect(await screen.findByText("Back on the preset for new Narrations with this Voice.")).toBeTruthy();
});

test("a save that answers after the reader typed on keeps what they typed", async () => {
  let answer = () => {};
  const save = vi.fn<(key: string, value: ControlValue | undefined) => Promise<void>>(
    () => new Promise((resolve) => { answer = resolve; }),
  );
  const panel = (shown: ControlSettings) => (
    <Dials name="Supertonic · M1" parameters={parameters} settings={shown} failure={null} save={save} />
  );
  const { rerender } = render(panel(SETTINGS));
  const steps = screen.getByRole("spinbutton", { name: "Steps" });
  fireEvent.change(steps, { target: { value: "20" } });
  fireEvent.keyDown(steps, { key: "Enter" });
  fireEvent.change(steps, { target: { value: "25" } });

  rerender(panel(settingsWith({ steps: 20 })));
  await act(async () => { answer(); });

  expect(steps).toHaveProperty("value", "25");
  expect(save).toHaveBeenCalledOnce();
});

test("a refused change is reported and the field shows its old value again", async () => {
  const save = vi.fn<(key: string, value: ControlValue | undefined) => Promise<void>>(async () => {
    throw new Error("Steps must be a whole number.");
  });
  render(<Dials name="Supertonic · M1" parameters={parameters} settings={SETTINGS} failure={null} save={save} />);
  const steps = screen.getByRole("spinbutton", { name: "Steps" });
  fireEvent.change(steps, { target: { value: "20" } });
  fireEvent.blur(steps);
  expect(await screen.findByText("Steps must be a whole number.")).toBeTruthy();
  expect(steps).toHaveProperty("value", "8");
});

test("a refused value is explained at the dial that was refused, in the Engine's words", async () => {
  const save = vi.fn<(key: string, value: ControlValue | undefined) => Promise<void>>(async (key) => {
    throw new Error(key === "steps" ? "Steps must be between 1 and 30." : "Seed must be 0 or more.");
  });
  render(<Dials name="Supertonic · M1" parameters={parameters} settings={SETTINGS} failure={null} save={save} />);
  const steps = screen.getByRole("spinbutton", { name: "Steps" });
  fireEvent.change(steps, { target: { value: "99" } });
  fireEvent.blur(steps);
  const message = await screen.findByRole("alert");
  expect(message.textContent).toBe("Steps must be between 1 and 30.");
  expect(steps.closest(".control")?.contains(message)).toBe(true);
  expect(steps.getAttribute("aria-describedby")).toContain(message.id);

  const seed = screen.getByRole("spinbutton", { name: "Seed" });
  fireEvent.change(seed, { target: { value: "-3" } });
  fireEvent.blur(seed);
  await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(2));
  expect(seed.closest(".control")?.textContent).toContain("Seed must be 0 or more.");
});

test("the refusal goes away when the reader tries again", async () => {
  const save = vi
    .fn<(key: string, value: ControlValue | undefined) => Promise<void>>()
    .mockRejectedValueOnce(new Error("no"))
    .mockResolvedValue(undefined);
  render(<Dials name="Supertonic · M1" parameters={parameters} settings={SETTINGS} failure={null} save={save} />);
  const steps = screen.getByRole("spinbutton", { name: "Steps" });
  fireEvent.change(steps, { target: { value: "99" } });
  fireEvent.blur(steps);
  await screen.findByRole("alert");
  fireEvent.change(steps, { target: { value: "12" } });
  fireEvent.blur(steps);
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
});

test("after Back to preset the focus is on that dial's field, not lost with the button", async () => {
  mount(settingsWith({ steps: 20 }));
  const button = screen.getByRole("button", { name: "Steps: back to preset" });
  button.focus();
  fireEvent.click(button);
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("spinbutton", { name: "Steps" })));
});

test("dials that could not be read say so instead of showing an empty form", () => {
  mount(null, "Controls could not be read. Select a different Voice and come back to try again.");
  expect(screen.queryByRole("spinbutton")).toBeNull();
  expect(
    screen.getByText("Controls could not be read. Select a different Voice and come back to try again."),
  ).toBeTruthy();
});

test("the Engine's answer is what the field shows afterwards, even when it clamped the value", () => {
  const { show } = mount();
  show(settingsWith({ steps: 12 }));
  expect(screen.getByRole("spinbutton", { name: "Steps" })).toHaveProperty("value", "12");
});

test("a field mid-edit keeps its text when another dial's answer arrives", () => {
  const { show } = mount();
  fireEvent.change(screen.getByRole("spinbutton", { name: "Steps" }), { target: { value: "20" } });
  show(settingsWith({ seed: 7 }));
  expect(screen.getByRole("spinbutton", { name: "Seed" })).toHaveProperty("value", "7");
  expect(screen.getByRole("spinbutton", { name: "Steps" })).toHaveProperty("value", "20");
});

// The two budgets as Kokoro presets them, and the Engine's own check of the
// pair, in the sentence `PATCH /settings` answers with.
const BUDGETS: Record<string, Control> = {
  chunk_budget_chars: { label: "Characters per Block", kind: "integer", unit: "characters", description: "Text narrated in one pass.", hardRange: { min: 1, max: 4096, minExclusive: false }, recommendedRange: null, nullable: false },
  first_block_chars: { label: "First Block characters", kind: "integer", unit: "characters", description: "A shorter first Block starts playback sooner.", hardRange: { min: 1, max: 4096, minExclusive: false }, recommendedRange: null, nullable: false },
};
const BUDGET_PRESETS = { chunk_budget_chars: 450, first_block_chars: 150 };
const KOKORO = { modelId: "kokoro:82m", voiceId: "af_heart" };
const pairRefused = (patch: Record<string, unknown>) => {
  const byModel = patch["overrides"];
  const byVoice = isObject(byModel) ? byModel[KOKORO.modelId] : undefined;
  const record = isObject(byVoice) ? byVoice[KOKORO.voiceId] : undefined;
  const { chunk_budget_chars: budget, first_block_chars: first } = { ...BUDGET_PRESETS, ...(isObject(record) ? record : {}) };
  return first > budget
    ? `First Block characters (${String(first)}) cannot be more than Characters per Block (${String(budget)}).`
    : null;
};

// The dials as the Settings sheet holds them, over the one settings record.
function BudgetDials({ client }: { client: EngineClient }) {
  const controls = useControls(useSettings(client, true), KOKORO, BUDGET_PRESETS);
  return <Dials name="Kokoro · Heart" parameters={BUDGETS} settings={controls.settings} failure={controls.failure} save={controls.save} />;
}

const typeInto = async (name: string, value: string) => {
  const field = await screen.findByRole("spinbutton", { name });
  fireEvent.change(field, { target: { value } });
  fireEvent.blur(field);
  return field;
};

test("the two budgets reach any pair the Engine takes, and an out-of-order move says why", async () => {
  const engine = settingsEngine(
    { ...KOKORO, speed: 1, audioBudgetBytes: 1, keepAudioDays: null, overrides: {} },
    pairRefused,
  );
  await engine.ready;
  render(<BudgetDials client={engine.client} />);

  const budget = await typeInto("Characters per Block", "100");
  expect((await screen.findByRole("alert")).textContent).toBe(
    "First Block characters (150) cannot be more than Characters per Block (100).",
  );
  expect(budget).toHaveProperty("value", "450");

  const first = await typeInto("First Block characters", "80");
  await waitFor(() => expect(engine.record.patches).toHaveLength(2));
  await typeInto("Characters per Block", "100");
  await waitFor(() => expect(budget).toHaveProperty("value", "100"));
  expect(screen.queryByRole("alert")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "First Block characters: back to preset" }));
  expect((await screen.findByRole("alert")).textContent).toBe(
    "First Block characters (150) cannot be more than Characters per Block (100).",
  );
  fireEvent.click(screen.getByRole("button", { name: "Characters per Block: back to preset" }));
  await waitFor(() => expect(budget).toHaveProperty("value", "450"));
  fireEvent.click(screen.getByRole("button", { name: "First Block characters: back to preset" }));
  await waitFor(() => expect(first).toHaveProperty("value", "150"));
  expect(engine.record.patches.at(-1)).toEqual({ overrides: { [KOKORO.modelId]: { [KOKORO.voiceId]: {} } } });
});
