// What a reader sees and can click in the opened Narration: words keep their
// place after an emoji, a click plays from its word, a Block that could not be
// made is marked, and the word being heard is highlighted.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { BlockInfo, Word } from "../engine/wire";
import { must } from "../player/harness.testing";
import NarrationText from "./NarrationText";

afterEach(cleanup);

// Code points, as the Engine counts: "😀 Hi there. " is 12, so "Bye" starts at 12.
const SOURCE = "😀 Hi there. Bye now.";
const word = (start: number, end: number, startSec: number): Word => ({
  start, end, startSec, endSec: startSec + 0.2, measured: true,
});
const ready = (n: number, start: number, end: number, words: Word[]): BlockInfo => ({
  n, start, end, boundary: "sentence",
  state: { kind: "ready", speechSec: 1, pauseSec: 0.3, madeInSec: 0.1, words },
});
const blocks: [BlockInfo, BlockInfo] = [
  ready(0, 0, 12, [word(2, 4, 0.1), word(5, 10, 0.4)]),
  ready(1, 12, 20, [word(12, 15, 0.0), word(16, 19, 0.5)]),
];

const failed = (n: number, start: number, end: number): BlockInfo => ({
  n, start, end, boundary: "sentence", state: { kind: "failed", message: "x" },
});

const view = (list: BlockInfo[], at: { block: number; word: number } | null = null) => {
  const onSeek = vi.fn();
  const state = at === null ? null : list[at.block]?.state;
  const span = state?.kind === "ready" && at !== null ? state.words[at.word] : undefined;
  render(
    <NarrationText
      stream={{ source: SOURCE, blocks: list, done: true }}
      source={SOURCE}
      highlight={at !== null && span !== undefined ? { ...at, span } : null}
      onSeek={onSeek}
    />,
  );
  return onSeek;
};

test("an emoji does not slide the words after it", () => {
  view(blocks);
  expect(screen.getByRole("button", { name: "Bye" })).toBeTruthy();
  expect(screen.getByLabelText("Opened Narration").textContent).toContain(SOURCE);
});

test("clicking a word plays from that word", () => {
  const onSeek = view(blocks);
  fireEvent.click(screen.getByRole("button", { name: "there" }));
  expect(onSeek).toHaveBeenCalledWith({ block: 0, offsetSec: 0.4 });
});

test("a failed Block is marked as skipped in the text", () => {
  view([blocks[0], failed(1, 12, 20)]);
  const marks = document.querySelectorAll("mark.opened__skipped");
  expect(marks.length).toBe(1);
  expect(marks[0]?.textContent).toContain("Bye now.");
});

test("the word being heard is the one highlighted", () => {
  view(blocks, { block: 1, word: 1 });
  expect(screen.getByRole("button", { name: "now" }).getAttribute("aria-current")).toBe("true");
});

test("a Block behind the highlight keeps its played tone", () => {
  view(blocks, { block: 1, word: 0 });
  const [first, second] = document.querySelectorAll(".opened__source > .opened__block");
  expect(must(first).classList.contains("opened__block--played")).toBe(true);
  expect(must(second).classList.contains("opened__block--played")).toBe(false);
});

test("a failed Block marks its text and the rest stays clickable", () => {
  const onSeek = view([failed(0, 0, 12), blocks[1]]);
  expect(screen.queryByRole("button", { name: "there" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Bye" }));
  expect(onSeek).toHaveBeenCalledWith({ block: 1, offsetSec: 0 });
  expect(screen.getByText(/One passage could not be read/)).toBeTruthy();
});

test("before the snapshot arrives the Source is shown once", () => {
  render(<NarrationText stream={null} source={SOURCE} highlight={null} onSeek={vi.fn()} />);
  expect(screen.getByLabelText("Opened Narration").textContent).toBe(SOURCE);
});
