// What the Catalog sheet says about a Voice Model, in plain language.

import type { CatalogEntry, CatalogVoice, PullFailure } from "../engine/wire";
import { formatBytes } from "./estimate";
import type { DownloadState } from "./useDownloads";

// Where the app keeps its bundled Voice Preview clips, as a URL path. They
// are app resources served from the webview's own origin — auditioning a
// Voice is a bundle read, never an Engine call and never a network one.
const PREVIEW_ROOT = "previews/";

// A path segment the manifest's own validator would have accepted. Checked
// again here because this one becomes a URL: the Engine is trusted, but a
// path that turned into `//host/clip.m4a` would be the UI fetching from
// the network, and the privacy invariant is not a thing to hold on trust.
const SAFE_SEGMENT = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

// The URL for a Voice's bundled preview clip, or `null` when there is no
// clip to play — either because curation has not made one, or because the
// path is not one this app will load. The Catalog names every clip `.m4a`;
// a Linux build ships them as Opus instead (scripts/opus-previews.sh sets
// `VITE_PREVIEW_FORMAT` and transcodes them), so there it asks for `.ogg`.
export const previewUrl = (voice: CatalogVoice): string | null => {
  const path = voice.preview;
  if (!path?.endsWith(".m4a")) return null;
  if (!path.split("/").every((segment) => SAFE_SEGMENT.test(segment))) return null;
  const clip =
    import.meta.env.VITE_PREVIEW_FORMAT === "ogg" ? `${path.slice(0, -".m4a".length)}.ogg` : path;

  // Not redundant with `SAFE_SEGMENT`: `BASE_URL` is a build setting, and a
  // `base` pointing at a CDN turns every clip into a network fetch without a
  // single segment changing. Checked on the resolved URL, not the parts.
  const candidate = `${import.meta.env.BASE_URL}${PREVIEW_ROOT}${clip}`;
  const resolved = new URL(candidate, window.location.href);
  if (resolved.origin !== window.location.origin) return null;
  return candidate;
};

// Why an entry the Engine says cannot run here is not downloadable. The
// expressive Tier runs only on the MLX lane, so this is the one reason there
// is (docs/wire.md: `runsHere`).
export const UNRUNNABLE_REASON = "Needs a Mac with Apple silicon";

// Memory as a class rather than a measurement: `0.5` reads "0.5 GB", `3`
// reads "3 GB" — a trailing `.0` would claim precision the number lacks.
const describeMemory = (ramClassGb: number) =>
  `${String(Number(ramClassGb.toFixed(1)))} GB`;

// The entry's Voices, counted before anything is downloaded. Languages are
// counted by base tag, so en-US and en-GB read as one language.
export const describeVoices = (voices: readonly CatalogVoice[]) => {
  const languages = new Set(
    voices.map((voice) => voice.language.split("-")[0]),
  ).size;
  const counted = `${String(voices.length)} ${voices.length === 1 ? "voice" : "voices"}`;
  return languages > 1 ? `${counted} · ${String(languages)} languages` : counted;
};

export interface DetailLine { cost: string; licence: string }

export const describeDetail = (entry: CatalogEntry): DetailLine => {
  const { state } = entry;
  const disk =
    state.kind === "installed" && state.diskBytes > 0
      ? `${formatBytes(state.diskBytes)} on disk`
      : `${formatBytes(state.kind === "available" ? state.bytes : 0)} download`;
  return {
    cost: `${disk} · ${describeMemory(entry.ramClassGb)} memory`,
    // Accepted once for the whole Catalog at launch (`terms.ts`), so the
    // row names it and nothing more.
    licence: entry.licenseTerms.name,
  };
};

// What pressing "Try again" on a failed download will actually do. A network
// failure resumes from the bytes already staged; bytes that failed their
// pinned hashes were discarded; a folder the store cannot write refuses
// until the reader fixes it (`docs/wire.md`, ADR 0003 §3). `null` is a
// download that never started. A code from a newer Engine that this build
// does not list reads as a network failure.
export const describeDownloadRetry = (code: PullFailure["code"] | null) => {
  switch (code) {
    case "verification_failed":
      return "Trying again downloads it fresh.";
    case "store_unwritable":
      return "Trying again works once that folder can be written.";
    case "insufficient_disk_space":
      return "Trying again works once there is room for it.";
    case "download_failed":
    case null:
    default:
      return "Trying again picks up where it stopped.";
  }
};

// What a failed download says, wherever it is said: why it failed, then
// what pressing "Try again" will do.
export const describeDownloadFailure = (failed: Extract<DownloadState, { state: "failed" }>) =>
  `${failed.message} ${describeDownloadRetry(failed.code)}`;

export interface DownloadLine {
  tone: "working" | "failed";
  message: string;
  // Bytes so far and bytes in total, for the progress bar, or `null` when
  // there is no measurable progress to draw — verification has no bytes of
  // its own.
  progress: { done: number; total: number } | null;
}

// What the sheet says under an entry the Engine is downloading, or last
// failed to download — or `null` when it is neither. `verifying` gets its own
// beat: it is the moment the store decides whether what arrived is what the
// Manifest pinned (ADR 0003 §3).
const describeDownload = (entryId: string, download: DownloadState): DownloadLine | null => {
  if (download.state === "idle" || download.modelId !== entryId) return null;
  if (download.state === "failed") {
    return { tone: "failed", message: describeDownloadFailure(download), progress: null };
  }
  const { phase, receivedBytes, totalBytes } = download.progress;
  if (phase === "verifying") {
    return {
      tone: "working",
      message: "Checking the files match what Readily expects…",
      progress: null,
    };
  }
  return {
    tone: "working",
    message: `Downloading — ${formatBytes(receivedBytes)} of ${formatBytes(totalBytes)}`,
    progress: { done: receivedBytes, total: totalBytes },
  };
};

// "Deleting visibly frees disk — the delete button is not a lie" (ADR 0004
// §6).
export const describeModelDeletion = (name: string, diskBytes: number) =>
  diskBytes > 0
    ? `${name} deleted. ${formatBytes(diskBytes)} freed.`
    : `${name} deleted.`;

export interface RowDownload {
  // What to say under this entry, or `null` when it has nothing to report.
  line: DownloadLine | null;
  // This entry's own download is running. Not the same as having a line: a
  // failed download still has one.
  inFlight: boolean;
}

// Everything one row needs to know about the download, in one derivation.
export const describeRowDownload = (entryId: string, download: DownloadState): RowDownload => ({
  line: describeDownload(entryId, download),
  inFlight: download.state === "running" && download.modelId === entryId,
});
