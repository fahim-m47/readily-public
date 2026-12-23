import { expect, test } from "vitest";
import { describeConnection, describePlayback } from "./lifecycle";

test("the Engine's boot beats are named, not numbered", () => {
  expect(describeConnection({ state: "starting", detail: "provisioning", note: null })).toEqual({
    tone: "working",
    message: "Setting up the Engine…",
  });
  expect(describeConnection({ state: "starting", detail: "launching" })).toEqual({
    tone: "working",
    message: "Starting the Engine…",
  });
  expect(describeConnection({ state: "starting", detail: "restarting" })).toEqual({
    tone: "working",
    message: "Restarting the Engine…",
  });
  expect(describeConnection({ state: "ready" })).toEqual({
    tone: "ready",
    message: "Engine ready",
  });
});

test("a failed Engine says the supervisor's reason", () => {
  expect(
    describeConnection({ state: "failed", message: "The Engine would not start." }),
  ).toEqual({ tone: "failed", message: "The Engine would not start." });
});

test("a Narration the player has not started has no line to show", () => {
  expect(describePlayback(null, null)).toBe(null);
});

test("every phase the player reports reads as a plain sentence", () => {
  expect(describePlayback("preparing", null)).toEqual({
    tone: "working",
    message: "Getting the words ready…",
  });
  expect(describePlayback("playing", null)).toEqual({
    tone: "working",
    message: "Reading aloud…",
  });
  expect(describePlayback("paused", null)).toEqual({ tone: "ready", message: "Paused." });
  expect(describePlayback("finished", null)).toEqual({
    tone: "ready",
    message: "Finished reading.",
  });
});

test("a failure sentence wins over whatever phase the player is in", () => {
  expect(describePlayback("preparing", "The voice could not read this text.")).toEqual({
    tone: "failed",
    message: "The voice could not read this text.",
  });
  expect(describePlayback("failed", null)).toEqual({
    tone: "failed",
    message: "The Narration failed.",
  });
});
