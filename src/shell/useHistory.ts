import { useCallback, useEffect, useState } from "react";
import type { NarrationClient } from "../engine/narration/client";
import type { NarrationSummary } from "../engine/wire";

// The shell's live view of History on the narration routes.
export interface HistoryBinding {
  // Newest first, as the Engine ordered them.
  entries: NarrationSummary[];
  // One sentence about the last thing History did that the reader is owed a
  // word about: a request the Engine refused. A delete that worked says nothing.
  notice: string | null;
  tell: (sentence: string) => void;
  remove: (narrationId: string) => Promise<boolean>;
}

const sentence = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;

// Binds History to the narration client. History has no stream of its own, so
// every reason it might have changed is a dependency of the one effect that
// reads it: the Engine came up, the Narration on screen changed or came to its
// end (its row's progress and made-ness move with it), or the reader deleted
// something.
export const useHistory = (
  narrations: NarrationClient,
  connected: boolean,
  // What the list is re-read on: the open Narration's id, and whether its
  // stream is done.
  watching: string,
): HistoryBinding => {
  const [entries, setEntries] = useState<NarrationSummary[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!connected) return;
    // A reply whose read has been superseded publishes nothing: it would put
    // a stale History back on screen.
    let current = true;
    narrations.list().then(
      (listing) => {
        if (!current) return;
        setEntries(listing);
        setNotice(null);
      },
      (error: unknown) => {
        if (current) setNotice(sentence(error, "History could not be read."));
      },
    );
    return () => {
      current = false;
    };
  }, [narrations, connected, watching, revision]);

  const remove = useCallback(
    async (narrationId: string) => {
      try {
        await narrations.remove(narrationId);
        setNotice(null);
        setRevision((previous) => previous + 1);
        return true;
      } catch (error) {
        setNotice(sentence(error, "That Narration could not be deleted."));
        return false;
      }
    },
    [narrations],
  );

  return { entries, notice, tell: setNotice, remove };
};
