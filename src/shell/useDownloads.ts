import { useCallback, useEffect, useRef, useState } from "react";
import type { EngineClient } from "../engine/types";
import type { PullFailure, PullProgress } from "../engine/wire";
import { describeModelDeletion } from "./catalog";
import type { CatalogBinding } from "./useCatalog";

// The one download Readily runs at a time, as the shell sees it: none, the
// one in flight with its latest progress, or the last one that failed, kept
// until the next one starts so the row it failed on can say why and offer
// to try again. One value, so a failure cannot be hidden behind the
// progress it ended.
export type DownloadState =
  | { state: "idle" }
  | { state: "running"; modelId: string; progress: PullProgress }
  // `code` is the Engine's reason, or `null` for a download that never
  // started.
  | { state: "failed"; modelId: string; code: PullFailure["code"] | null; message: string };

const IDLE: DownloadState = { state: "idle" };
const NOTHING_YET: PullProgress = { phase: "downloading", receivedBytes: 0, totalBytes: 0 };

// The Catalog sheet renders this; the shell holds it.
export interface DownloadBinding {
  download: DownloadState;
  // One sentence about the last Voice Model the sheet deleted, or why it
  // could not.
  notice: string | null;
  start: (entryId: string) => void;
  // Stops the download in flight. What was staged stays, so starting it
  // again picks up where it stopped.
  cancel: () => void;
  remove: (entryId: string, name: string) => void;
}

const sentence = (error: unknown, fallback: string) =>
  error instanceof Error ? error.message : fallback;

// Holds the download's request open, and so holds the download: the Engine
// cancels it when the request closes. Mounted for the life of the app rather
// than with the sheet that shows it, because a download is not a screen: a
// reader can start one, close the sheet, and keep reading while it finishes.
// Leaving the app (a reload, a quit) closes the request and so ends it.
export const useDownloads = (
  client: EngineClient,
  catalog: CatalogBinding,
): DownloadBinding => {
  const [download, setDownload] = useState<DownloadState>(IDLE);
  const [notice, setNotice] = useState<string | null>(null);
  const running = useRef<AbortController | null>(null);
  const { refresh } = catalog;

  useEffect(() => () => running.current?.abort(), []);

  const start = useCallback(
    (entryId: string) => {
      if (running.current) return;
      const controller = new AbortController();
      running.current = controller;
      setNotice(null);
      setDownload({ state: "running", modelId: entryId, progress: NOTHING_YET });
      void client
        .pullModel(
          entryId,
          (progress) => { setDownload({ state: "running", modelId: entryId, progress }); },
          controller.signal,
        )
        .then((outcome) => {
          if (outcome.kind === "failed") setDownload({ state: "failed", modelId: entryId, ...outcome.failure });
        })
        .catch((error: unknown) => {
          const message = sentence(error, "That download could not be started.");
          setDownload({ state: "failed", modelId: entryId, code: null, message });
        })
        .finally(() => {
          running.current = null;
          // The listing first, so a finished row goes from "downloading"
          // straight to "downloaded" without a beat of looking idle in
          // between. A download started meanwhile is left alone.
          void refresh().finally(() => {
            if (running.current === null) setDownload((last) => (last.state === "running" ? IDLE : last));
          });
        });
    },
    [client, refresh],
  );

  const cancel = useCallback(() => running.current?.abort(), []);

  const remove = useCallback(
    (entryId: string, name: string) => {
      // Read before the delete, because after it the store reports zero —
      // and the number is the whole point of saying anything at all.
      const state = catalog.entries?.find((entry) => entry.id === entryId)?.state;
      const freed = state?.kind === "installed" ? state.diskBytes : 0;
      void (async () => {
        try {
          await client.deleteModel(entryId);
          setDownload((last) => (last.state === "failed" && last.modelId === entryId ? IDLE : last));
          setNotice(describeModelDeletion(name, freed));
        } catch (error) {
          setNotice(sentence(error, "That Voice Model could not be deleted."));
        }
        await refresh();
      })();
    },
    [catalog.entries, client, refresh],
  );

  return { download, notice, start, cancel, remove };
};
