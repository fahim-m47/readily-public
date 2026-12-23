import { afterEach, assert, expect, test, vi } from "vitest";
import { isPullFailure } from "../engine/replies";
import type { CatalogEntry, CatalogVoice, PullFailure, PullProgress } from "../engine/wire";
import type { DownloadState } from "./useDownloads";
import {
  describeDetail,
  describeModelDeletion,
  describeRowDownload,
  describeVoices,
  previewUrl,
} from "./catalog";

const VOICE: CatalogVoice = {
  id: "af_heart",
  name: "Heart",
  language: "en-US",
  preview: "kokoro/82m/af_heart.m4a",
};

const ENTRY: CatalogEntry = {
  id: "kokoro:82m",
  name: "Kokoro",
  tier: "instant",
  licenseTerms: {
    id: "Apache-2.0",
    name: "Apache 2.0",
    bindsReader: false,
    credit: null,
    attribution: null,
    text: "Apache License\nVersion 2.0, January 2004",
  },
  ramClassGb: 0.5,
  sampleRate: 24000,
  voices: [VOICE],
  defaultVoiceId: "af_heart",
  state: { kind: "available", bytes: 1024 * 1024 * 337 },
  parameters: {},
  presets: {},
  referenceLicenses: [],
  runsHere: true,
};

const PROGRESS: PullProgress = {
  phase: "downloading",
  totalBytes: 1024 * 1024 * 337,
  receivedBytes: 1024 * 1024 * 120,
};

const DOWNLOAD: DownloadState = { state: "running", modelId: "kokoro:82m", progress: PROGRESS };

const IDLE: DownloadState = { state: "idle" };

// The last download failed on `kokoro:82m` with `failure`.
const failedWith = (failure: PullFailure): DownloadState => ({
  state: "failed",
  modelId: "kokoro:82m",
  ...failure,
});

test("a preview clip resolves inside the app's own bundle", () => {
  expect(previewUrl(VOICE)).toBe("/previews/kokoro/82m/af_heart.m4a");
});

afterEach(() => {
  vi.unstubAllEnvs();
});

test("a Linux build, which ships its clips as Opus, asks for the .ogg", () => {
  vi.stubEnv("VITE_PREVIEW_FORMAT", "ogg");
  expect(previewUrl(VOICE)).toBe("/previews/kokoro/82m/af_heart.ogg");
});

test("a Voice with no clip yet has nothing to play", () => {
  expect(previewUrl({ ...VOICE, preview: null })).toBeNull();
});

test.each([
  ["../../etc/passwd.m4a", "climbs out of the preview root"],
  ["//evil.example/clip.m4a", "would become protocol-relative"],
  ["https://evil.example/clip.m4a", "is not a path at all"],
  ["kokoro/82m/af_heart.m4a?x=1", "smuggles a query onto the path"],
  ["kokoro/82m/af_heart.wav", "is not the one container"],
])("a preview path that %s plays nothing", (preview) => {
  expect(previewUrl({ ...VOICE, preview })).toBeNull();
});

test("Voices are counted before anything is downloaded", () => {
  expect(describeVoices([VOICE])).toBe("1 voice");
  expect(describeVoices([VOICE, { ...VOICE, id: "am_puck" }])).toBe("2 voices");
  expect(
    describeVoices([VOICE, { ...VOICE, id: "bf_emma", language: "en-GB" }]),
  ).toBe("2 voices");
  expect(
    describeVoices([VOICE, { ...VOICE, id: "ff_siwis", language: "fr-FR" }]),
  ).toBe("2 voices · 2 languages");
});

test("the detail row is download size, memory class and licence", () => {
  expect(describeDetail(ENTRY)).toEqual({
    cost: "337.0 MB download · 0.5 GB memory",
    licence: "Apache 2.0",
  });
});

test("an installed entry reports the disk it actually takes, not the fetch", () => {
  const installed: CatalogEntry = {
    ...ENTRY,
    state: { kind: "installed", diskBytes: 1024 * 1024 * 340 },
  };

  expect(describeDetail(installed)).toEqual({
    cost: "340.0 MB on disk · 0.5 GB memory",
    licence: "Apache 2.0",
  });
});

test("a memory class never claims a precision it does not have", () => {
  expect(describeDetail({ ...ENTRY, ramClassGb: 3 }).cost).toContain("3 GB memory");
});

test("a download in flight says how far along it is", () => {
  const row = describeRowDownload("kokoro:82m", DOWNLOAD);

  expect(row.line?.message).toBe("Downloading — 120.0 MB of 337.0 MB");
  expect(row.line?.progress).toEqual({
    done: PROGRESS.receivedBytes,
    total: PROGRESS.totalBytes,
  });
  expect(row.inFlight).toBe(true);
});

test("another entry downloading leaves this one with nothing to say", () => {
  const row = describeRowDownload("qwen3-tts:0.6b", DOWNLOAD);

  expect(row.line).toBeNull();
  expect(row.inFlight).toBe(false);
});

test("a download skipped for want of disk says trying again needs room", () => {
  const { line } = describeRowDownload(
    "kokoro:82m",
    failedWith({
      code: "insufficient_disk_space",
      message: "There is not enough free disk space to download this Voice Model.",
    }),
  );

  expect(line?.message).toBe(
    "There is not enough free disk space to download this Voice Model. Trying again works once there is room for it.",
  );
});

test("verification gets its own beat, and no bar to sit at the end of", () => {
  const { line } = describeRowDownload("kokoro:82m", { ...DOWNLOAD, progress: { ...PROGRESS, phase: "verifying" } });

  expect(line?.message).toBe("Checking the files match what Readily expects…");
  expect(line?.progress).toBeNull();
});

test("a download that failed on the network says trying again resumes", () => {
  const { line, inFlight } = describeRowDownload(
    "kokoro:82m",
    failedWith({ code: "download_failed", message: "The download could not be completed." }),
  );

  expect(line?.tone).toBe("failed");
  expect(line?.message).toBe(
    "The download could not be completed. Trying again picks up where it stopped.",
  );
  expect(inFlight).toBe(false);
});

test("a download that failed verification does not promise a resume", () => {
  // The Engine discards staged bytes that missed their pinned hashes, so a
  // retry starts clean (`docs/wire.md`).
  const { line } = describeRowDownload(
    "kokoro:82m",
    failedWith({
      code: "verification_failed",
      message: "The downloaded files did not match the Catalog.",
    }),
  );

  expect(line?.message).toBe(
    "The downloaded files did not match the Catalog. Trying again downloads it fresh.",
  );
});

test("a folder the store cannot write says the retry waits on the folder", () => {
  // Nothing was fetched and nothing is staged: the Engine refused up
  // front, and the message it sent names the folder.
  const { line } = describeRowDownload(
    "kokoro:82m",
    failedWith({
      code: "store_unwritable",
      message: "The folder /models/kokoro is not writable.",
    }),
  );

  expect(line?.message).toBe(
    "The folder /models/kokoro is not writable. Trying again works once that folder can be written.",
  );
});

test("a failure code this build does not know still says what trying again does", () => {
  // The Engine's gate takes any code, so an Engine newer than this build can
  // send one the generated types do not list.
  const wire: unknown = { code: "rate_limited", message: "Hugging Face refused the download." };
  assert(isPullFailure(wire));
  const { line } = describeRowDownload("kokoro:82m", failedWith(wire));

  expect(line?.message).toBe(
    "Hugging Face refused the download. Trying again picks up where it stopped.",
  );
});

test("an entry with no download and no failure has no line", () => {
  const row = describeRowDownload("kokoro:82m", IDLE);
  expect(row.line).toBeNull();
  expect(row.inFlight).toBe(false);
});

test("deleting a Voice Model says the disk it freed", () => {
  expect(describeModelDeletion("Kokoro", 1024 * 1024 * 337)).toBe(
    "Kokoro deleted. 337.0 MB freed.",
  );
  expect(describeModelDeletion("Kokoro", 0)).toBe("Kokoro deleted.");
});
