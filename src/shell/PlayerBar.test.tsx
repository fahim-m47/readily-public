import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { orbIdentity } from "./orb/identity";
import PlayerBar, { type Transport } from "./PlayerBar";

afterEach(cleanup);

const waiting = (playNow: () => void): Transport => ({
  phase: "preparing",
  positionSec: 0,
  level: 0,
  behind: "Nothing ready yet.",
  announce: "Getting the words ready.",
  playNow,
  playable: true,
});

const bar = (transport: Transport) => (
  <PlayerBar
    transport={transport}
    totalSec={0}
    notice={null}
    problem={null}
    voice="Kokoro · Heart"
    orb={orbIdentity(null, { modelId: "kokoro:82m", voiceId: "af_heart" })}
    onPause={() => {}}
    onPlay={() => {}}
    onSeekTime={null}
    speed={1}
    onSpeed={() => {}}
    onCancel={null}
  />
);

test("Play now says it was taken, once, while the first part is still being made", () => {
  const playNow = vi.fn();
  render(bar(waiting(playNow)));

  fireEvent.click(screen.getByRole("button", { name: "Play now" }));
  fireEvent.click(screen.getByRole("button", { name: "Starting…" }));

  expect(playNow).toHaveBeenCalledOnce();
});

test("a failed Narration with nothing made cannot be played again", () => {
  render(bar({ ...waiting(() => {}), phase: "failed", playNow: null, playable: false }));

  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Play" }).disabled).toBe(true);
});

test("the fastest speed offered is 3x, the fastest the Engine plays speech", () => {
  render(bar(waiting(() => {})));

  const options = screen.getAllByRole<HTMLOptionElement>("option").map((option) => option.textContent);
  expect(options.at(-1)).toBe("3×");
});
