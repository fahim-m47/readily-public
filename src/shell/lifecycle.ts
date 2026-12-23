// The Engine's lifecycle, in plain language.
//
// Wording here is deliberately plain rather than glossary-exact: CONTEXT.md's
// vocabulary (Block, Segment, Voice Model) is how this codebase talks to
// itself, and these lines talk to a listener instead.

import type { Connection } from "../engine/types";
import type { Phase } from "./narrationView";

// `tone` is what the shell colours the line by, not a second message.
export interface ShellStatus {
  tone: "working" | "ready" | "failed";
  message: string;
}

// The supervisor's boot beats, named.
//
// `provisioning` is the multi-minute first-run environment build (ADR 0001
// §6) and `restarting` is a crash the supervisor is recovering from, so
// collapsing them into one "starting" would hide the two waits a reader most
// needs explained.
//
// `ready` means `/health` answered, which is the moment Uvicorn is up. Boot
// prewarm is not behind that: the Engine queues it on the Producer and starts
// serving in the same breath (`serve.py`, `narration/producer.py`), so the
// default Voice Model is still loading for a while after this line clears.
// `describePlayback` is where that wait is reported.
export const describeConnection = (connection: Connection): ShellStatus => {
  if (connection.state === "failed") {
    return { tone: "failed", message: connection.message };
  }
  if (connection.state === "ready") {
    return { tone: "ready", message: "Engine ready" };
  }
  switch (connection.detail) {
    case "provisioning":
      return { tone: "working", message: "Setting up the Engine…" };
    case "restarting":
      return { tone: "working", message: "Restarting the Engine…" };
    case "launching":
      return { tone: "working", message: "Starting the Engine…" };
  }
};

// The line for a Narration the player is playing, from its phase and any
// failure sentence, or `null` before the player has a phase. A failure is
// shown whatever the phase: a stream the Engine dropped leaves the player
// waiting, and the reader needs the sentence more than "Getting the words
// ready…".
export const describePlayback = (
  phase: Phase | null,
  failure: string | null,
): ShellStatus | null => {
  if (failure !== null) return { tone: "failed", message: failure };
  switch (phase) {
    case "preparing":
      return { tone: "working", message: "Getting the words ready…" };
    case "playing":
      return { tone: "working", message: "Reading aloud…" };
    case "paused":
      return { tone: "ready", message: "Paused." };
    case "finished":
      return { tone: "ready", message: "Finished reading." };
    case "failed":
      return { tone: "failed", message: "The Narration failed." };
    case null:
      return null;
  }
};
