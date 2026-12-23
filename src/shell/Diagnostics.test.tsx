import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test } from "vitest";
import Diagnostics from "./Diagnostics";

afterEach(cleanup);

test("the readout says there is nothing to measure before a Narration starts", () => {
  render(<Diagnostics readout={null} speed={1} />);

  expect(screen.getByText("Start a Narration to see measurements.")).toBeTruthy();
});

test("the readout names each figure", () => {
  render(
    <Diagnostics
      speed={2}
      readout={{
        audioSecondsPerSecond: 3.333,
        readyAheadSec: 5,
        making: 2,
        blocks: 4,
        failed: 1,
        firstAudioSec: 0.81,
      }}
    />,
  );

  expect(screen.getByText("3.33 seconds audio / second")).toBeTruthy();
  expect(screen.getByText("5.0 seconds at 2×")).toBeTruthy();
  expect(screen.getByText("Block 3")).toBeTruthy();
  expect(screen.getByText("4 / 1 failed")).toBeTruthy();
  expect(screen.getByText("0.81 seconds")).toBeTruthy();
});
