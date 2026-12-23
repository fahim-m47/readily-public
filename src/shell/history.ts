// What a History row says, in plain language.
//
// A row carries one marker: Blocks the Engine could not read (ADR 0002 §8).

import type { NarrationSummary } from "../engine/wire";
import { formatDuration } from "./estimate";

// `kind` selects the presentation; `label` carries the accessible meaning.
interface RowMarker {
  kind: "gaps";
  label: string;
}

export interface HistoryRow {
  title: string;
  // When it was made, and how long it runs once that is known.
  meta: string;
  markers: RowMarker[];
}

const DAY_MS = 24 * 60 * 60 * 1000;

const startOfDay = (date: Date) =>
  new Date(date.getFullYear(), date.getMonth(), date.getDate());

// The reader's own calendar, not the Engine's: the wire sends UTC, and a
// Narration made at 11pm belongs to the day the reader made it. Counted in
// whole days so a 23- or 25-hour daylight-saving night still reads as
// "Yesterday".
const formatWhen = (iso: string, now: Date) => {
  const made = new Date(iso);
  if (Number.isNaN(made.getTime())) return "";

  const days = Math.round(
    (startOfDay(now).getTime() - startOfDay(made).getTime()) / DAY_MS,
  );
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";

  return made.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    ...(made.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
};

// A row marks the one thing that changes what selecting it does: text the
// Engine could not read and skipped (ADR 0002 §8).
const markersFor = (entry: NarrationSummary): RowMarker[] =>
  entry.failedCount > 0
    ? [{ kind: "gaps", label: "Some text could not be read and was skipped." }]
    : [];

// The Source's first words as a title, with its line breaks folded away.
// A Source of nothing but whitespace gets a name rather than a blank.
const titleOf = (entry: Pick<NarrationSummary, "sourcePreview">) =>
  entry.sourcePreview.replace(/\s+/g, " ").trim() || "Untitled Narration";

// How far the reader got, or how much is made: whichever the reader needs to
// know to open the row. A Narration still being made says how much is ready;
// one the reader is part-way through says which part they are in.
const progressOf = (entry: NarrationSummary) => {
  const settled = entry.readyCount + entry.failedCount;
  if (settled < entry.blockCount) return `${String(entry.readyCount)} of ${String(entry.blockCount)} parts made`;
  return entry.cursor.block > 0 ? `Part ${String(entry.cursor.block + 1)} of ${String(entry.blockCount)}` : "";
};

// Turns one History summary into the three things its row shows. `voice` is
// the Voice Model and Voice names from the Catalog, when it has been read.
export const describeRow = (
  entry: NarrationSummary,
  voice: string | null = null,
  now: Date = new Date(),
): HistoryRow => {
  const duration = entry.durationSec > 0 ? formatDuration(entry.durationSec) : "";

  return {
    title: titleOf(entry),
    meta: [formatWhen(entry.createdAt, now), duration, progressOf(entry), voice]
      .filter((part): part is string => part !== null && part !== "")
      .join(" · "),
    markers: markersFor(entry),
  };
};
