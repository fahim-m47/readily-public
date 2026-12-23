import { expect, test } from "vitest";
import type { NarrationSummary } from "../engine/wire";
import { describeRow } from "./history";

const ENTRY: NarrationSummary = {
  id: "n-1",
  sourcePreview: "Read locally.",
  model: "kokoro:82m",
  voice: "af_heart",
  createdAt: "2026-08-26T09:00:00+00:00",
  playedAt: null,
  cursor: { block: 0, offsetSec: 0 },
  blockCount: 4,
  readyCount: 4,
  failedCount: 0,
  durationSec: 252,
};

// Dates are built in local time so the expectations hold in any timezone the
// suite runs in — the Engine sends UTC, the row shows the reader's own day.
const at = (
  year: number,
  month: number,
  day: number,
  hour = 9,
): string => new Date(year, month - 1, day, hour).toISOString();

const now = new Date(2026, 7, 26, 14, 0);

test("a row is the Source's first line, when it was made, and how long it runs", () => {
  const row = describeRow({ ...ENTRY, createdAt: at(2026, 8, 26) }, null, now);

  expect(row.title).toBe("Read locally.");
  expect(row.meta).toBe("Today · 4:12");
  expect(row.markers).toEqual([]);
});

test("a Source with no text of its own still gets a title", () => {
  expect(describeRow({ ...ENTRY, sourcePreview: "   \n  " }, null, now).title).toBe(
    "Untitled Narration",
  );
});

test("a multi-line Source preview collapses to one line", () => {
  expect(
    describeRow({ ...ENTRY, sourcePreview: "  The Sea\nand the sky  " }, null, now).title,
  ).toBe("The Sea and the sky");
});

test("older Narrations are dated, and last year's carry the year", () => {
  expect(describeRow({ ...ENTRY, createdAt: at(2026, 8, 2) }, null, now).meta).toBe(
    "Aug 2 · 4:12",
  );
  expect(describeRow({ ...ENTRY, createdAt: at(2025, 12, 30) }, null, now).meta).toBe(
    "Dec 30, 2025 · 4:12",
  );
});

test("a row says where the reader is, which Voice made it, and how much is made", () => {
  const read = describeRow(
    { ...ENTRY, createdAt: at(2026, 8, 26), cursor: { block: 2, offsetSec: 3 } },
    "Kokoro · Heart",
    now,
  );
  expect(read.meta).toBe("Today · 4:12 · Part 3 of 4 · Kokoro · Heart");

  const pending = describeRow(
    { ...ENTRY, createdAt: at(2026, 8, 26), readyCount: 1, durationSec: 0 },
    null,
    now,
  );
  expect(pending.meta).toBe("Today · 1 of 4 parts made");
});

test("skipped Blocks are the one marker a row can carry", () => {
  const row = describeRow({ ...ENTRY, failedCount: 1 }, null, now);

  expect(row.markers.map((marker) => marker.kind)).toEqual(["gaps"]);
  expect(row.markers[0]?.label).toMatch(/skipped/);
});
