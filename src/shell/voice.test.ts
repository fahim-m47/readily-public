import { expect, test } from "vitest";
import type { CatalogEntry } from "../engine/wire";
import {
  describeSelection,
  usableEntries,
  isSelected,
} from "./voice";

const KOKORO: CatalogEntry = {
  id: "kokoro:82m",
  name: "Kokoro",
  tier: "instant",
  licenseTerms: {
      id: "Apache-2.0",
      name: "Apache 2.0",
      bindsReader: false,
      credit: null,
      attribution: null,
      text: "Apache License\nVersion 2.0, January 2004",
  },
  ramClassGb: 0.5,
  sampleRate: 24000,
  voices: [
    { id: "af_heart", name: "Heart", language: "en-US", preview: null },
    { id: "af_bella", name: "Bella", language: "en-US", preview: null },
  ],
  defaultVoiceId: "af_heart",
  state: { kind: "available", bytes: 1024 * 1024 * 337 },
  parameters: {},
  presets: {},
  referenceLicenses: [],
  runsHere: true,
};

const QWEN: CatalogEntry = {
  id: "qwen3-tts:0.6b",
  name: "Qwen3 TTS",
  tier: "expressive",
  licenseTerms: {
      id: "Apache-2.0",
      name: "Apache 2.0",
      bindsReader: false,
      credit: null,
      attribution: null,
      text: "Apache License\nVersion 2.0, January 2004",
  },
  ramClassGb: 3,
  sampleRate: 24000,
  voices: [{ id: "Chelsie", name: "Chelsie", language: "en-US", preview: null }],
  defaultVoiceId: "Chelsie",
  state: { kind: "available", bytes: 1024 * 1024 * 1700 },
  parameters: {},
  presets: {},
  referenceLicenses: [],
  runsHere: true,
};

// The entries as the store would list them, those named `true` on disk.
const onDisk = (entries: CatalogEntry[], installed: Record<string, boolean>) =>
  entries.map((entry): CatalogEntry => ({
    ...entry,
    state: installed[entry.id]
      ? { kind: "installed", diskBytes: 1 }
      : { kind: "available", bytes: 1 },
  }));

test("the popover lists what is on disk, in the Catalog's order", () => {
  const listed = usableEntries(
    onDisk([KOKORO, QWEN], { "kokoro:82m": true, "qwen3-tts:0.6b": true }),
  );

  expect(listed.map((item) => item.entry.name)).toEqual(["Kokoro", "Qwen3 TTS"]);
  expect(listed[0]?.voices.map((voice) => voice.name)).toEqual(["Heart", "Bella"]);
});

test("a Voice Model not on disk is not offered, nor is a Catalog not yet read", () => {
  expect(usableEntries(onDisk([KOKORO, QWEN], {}))).toEqual([]);
  expect(usableEntries(null)).toEqual([]);
});

test("a Voice Model on disk that this machine cannot run is not offered", () => {
  // The Apple-silicon build can fill a data directory the Intel build then
  // opens; what it left there is not a Voice this machine can narrate with.
  const listed = usableEntries(
    onDisk([KOKORO, { ...QWEN, runsHere: false }], { "kokoro:82m": true, "qwen3-tts:0.6b": true }),
  );

  expect(listed.map((item) => item.entry.name)).toEqual(["Kokoro"]);
});

test("the pill names the Voice Model and the Voice, as the Catalog names them", () => {
  expect(
    describeSelection([KOKORO, QWEN], {
      modelId: "kokoro:82m",
      voiceId: "af_bella",
    }),
  ).toBe("Kokoro · Bella");
});

test("the pill says nothing until it can name something", () => {
  const chosen = { modelId: "kokoro:82m", voiceId: "af_heart" };

  expect(describeSelection(null, chosen)).toBe(null);
  expect(describeSelection([KOKORO], null)).toBe(null);
  expect(describeSelection([QWEN], chosen)).toBe(null);
  expect(
    describeSelection([KOKORO], { modelId: "kokoro:82m", voiceId: "af_gone" }),
  ).toBe(null);
});

test("the chosen Voice is a pair, not a Voice Model", () => {
  const chosen = { modelId: "kokoro:82m", voiceId: "af_heart" };

  expect(isSelected(chosen, "kokoro:82m", "af_heart")).toBe(true);
  expect(isSelected(chosen, "kokoro:82m", "af_bella")).toBe(false);
  expect(isSelected(null, "kokoro:82m", "af_heart")).toBe(false);
});
