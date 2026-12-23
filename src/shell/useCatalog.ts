import { useCallback, useEffect, useState } from "react";
import type { EngineClient } from "../engine/types";
import type { Catalog, CatalogEntry } from "../engine/wire";
import type { EngineBinding } from "../engine/useEngine";

// What Readily can run and what of it is on disk, as one live view: each
// entry carries its own `state`.
export interface CatalogBinding {
  // Every Catalog entry, or `null` before the first listing arrives. The
  // Manifest is baked in, so this fills with the network off.
  entries: CatalogEntry[] | null;
  // The entry the Engine narrates with when nobody has chosen — the
  // Manifest's own default, and so the Voice Model a first run lands.
  // `null` until the Catalog has been read.
  defaultModelId: string | null;
  // The entry the Manifest names as the escape from a wait on synthesis.
  // `null` until the Catalog has been read, and when it names none.
  defaultFastModelId: string | null;
  // Why there are no entries to show, when the read failed rather than
  // being slow. Kept apart from `notice` so a screen never says it is
  // still reading the Catalog and that the read failed at the same time.
  failure: string | null;
  // Whether the Voice Model a Narration would be made with is on disk, or
  // `null` before the store has answered. `null` is not "none": a shell that
  // treated the moment before the first listing as an empty disk would
  // refuse to narrate for a beat on every launch.
  //
  // Asked of a named model, because the reader narrates with the Voice they
  // chose and not with whichever Voice Model happens to be downloaded. A
  // `modelId` of `null` is the selection not having been read yet, and asks
  // the weaker question the shell can still act on: is there any Voice Model
  // at all.
  voiceModelInstalled: (modelId: string | null) => boolean | null;
  // Why a re-read of what is on disk failed. The entries already shown stay
  // on screen, so what cannot be said is whether they are still current.
  notice: string | null;
  // Re-read the listing. Disk
  // moves when a download settles and when a model is deleted, and both
  // happen in the sheet — this is how the rest of the shell finds out. It
  // is also the way back from a read that refused: without it a first run
  // whose read failed has nothing left to press.
  refresh: () => Promise<void>;
}

const sentence = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;

// Binds the shell to the Engine's one listing of the Catalog and what is on
// disk (`GET /models`). Re-read when a download settles or a delete lands.
//
// Mounted once, at the top: the composer's Voice pill and the Catalog sheet
// are looking at the same listing, and a model deleted in the sheet has to
// leave the pill's popover in the same breath. Two readings of it would be
// two chances to disagree about what is installed.
export const useCatalog = (
  client: EngineClient,
  engine: EngineBinding,
): CatalogBinding => {
  // The last listing read, whole, or `null` before the first one arrives.
  const [listing, setListing] = useState<Catalog | null>(null);
  // What the last read said when it failed. Whether that is a `failure` or a
  // `notice` depends on whether any entries have ever been read.
  const [problem, setProblem] = useState<string | null>(null);

  const connected = engine.connection.state === "ready";

  const refresh = useCallback(
    () =>
      client.models().then(
        (catalog) => {
          setProblem(null);
          setListing(catalog);
        },
        (error: unknown) => {
          setProblem(sentence(error, "The Catalog could not be read."));
        },
      ),
    [client],
  );

  useEffect(() => {
    if (!connected) return;
    void refresh();
  }, [connected, refresh]);

  const entries = listing?.models ?? null;

  // Asked of the listing, so an entry the Engine has not listed cannot be
  // counted as installed.
  const voiceModelInstalled = useCallback(
    (modelId: string | null) => {
      if (entries === null) return null;
      const installed = (entry: CatalogEntry) => entry.state.kind === "installed";
      if (modelId === null) return entries.some(installed);
      return entries.some((entry) => entry.id === modelId && installed(entry));
    },
    [entries],
  );

  return {
    entries,
    defaultModelId: listing?.defaultModelId ?? null,
    defaultFastModelId: listing?.defaultFastModelId ?? null,
    failure: entries === null ? problem : null,
    voiceModelInstalled,
    notice: entries === null ? null : problem,
    refresh,
  };
};
