import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { CatalogEntry } from "../engine/wire";
import CatalogEntryRow from "./CatalogEntryRow";

afterEach(cleanup);

const ENTRY: CatalogEntry = {
  id: "llama-tts:1b",
  name: "Llama TTS",
  tier: "expressive",
  licenseTerms: {
    id: "llama3.1",
    name: "Llama 3.1 Community License",
    bindsReader: true,
    credit: "Built with Llama",
    attribution: null,
    text: "LLAMA 3.1 COMMUNITY LICENSE AGREEMENT",
  },
  ramClassGb: 3,
  sampleRate: 24000,
  voices: [{ id: "voice", name: "Voice", language: "en-US", preview: null }],
  defaultVoiceId: "voice",
  state: { kind: "available", bytes: 1024 * 1024 * 1700 },
  parameters: {},
  presets: {},
  referenceLicenses: [],
  runsHere: true,
};

test("a reader-binding entry shows its credit and acceptance link", () => {
  render(
    <ul>
      <CatalogEntryRow
        entry={ENTRY}
        download={{ state: "idle" }}
        audition={{ playing: null, failed: null, toggle: vi.fn(), stop: vi.fn(), level: () => 0 }}
        onDownload={vi.fn()}
        onDelete={vi.fn()}
        onCancel={vi.fn()}
      />
    </ul>,
  );

  const row = screen.getByText("Llama TTS").closest<HTMLElement>(".model");
  if (row === null) throw new Error("the Catalog entry row did not render");
  expect(within(row).getByText("Built with Llama")).toBeTruthy();
  expect(
    within(row).getByRole("button", { name: "Llama 3.1 Community License" }),
  ).toBeTruthy();
});

test("an entry this machine cannot run says why instead of offering a download", () => {
  const onDownload = vi.fn();
  render(
    <ul>
      <CatalogEntryRow
        entry={{ ...ENTRY, runsHere: false }}
        download={{ state: "idle" }}
        audition={{ playing: null, failed: null, toggle: vi.fn(), stop: vi.fn(), level: () => 0 }}
        onDownload={onDownload}
        onDelete={vi.fn()}
        onCancel={vi.fn()}
      />
    </ul>,
  );

  const row = screen.getByText("Llama TTS").closest<HTMLElement>(".model");
  if (row === null) throw new Error("the Catalog entry row did not render");
  expect(row.classList).toContain("model--unrunnable");
  expect(within(row).getByText("Needs a Mac with Apple silicon")).toBeTruthy();
  expect(within(row).queryByRole("button", { name: /Download/ })).toBeNull();
  // Its Voices stay auditionable: the previews are app resources, not the model.
  expect(within(row).getByRole("button", { name: "Hear Voice" })).toBeTruthy();
});

test("an entry this machine cannot run stays unrunnable once on disk, but can be deleted", () => {
  render(
    <ul>
      <CatalogEntryRow
        entry={{ ...ENTRY, runsHere: false, state: { kind: "installed", diskBytes: 1 } }}
        download={{ state: "idle" }}
        audition={{ playing: null, failed: null, toggle: vi.fn(), stop: vi.fn(), level: () => 0 }}
        onDownload={vi.fn()}
        onDelete={vi.fn()}
        onCancel={vi.fn()}
      />
    </ul>,
  );

  const row = screen.getByText("Llama TTS").closest<HTMLElement>(".model");
  if (row === null) throw new Error("the Catalog entry row did not render");
  expect(row.classList).toContain("model--unrunnable");
  expect(within(row).getByRole("button", { name: /Delete/ })).toBeTruthy();
});
