import type { Catalog, PullFailure, PullProgress, Settings, SettingsApplied, SettingsChange } from "./wire";

export interface EngineConfig { port: number; token: string }

export type EngineStatus =
  | { state: "provisioning"; note: string | null }
  | { state: "starting"; attempt: number }
  | { state: "ready"; port: number }
  | { state: "restarting"; attempt: number; retryInMs: number }
  | { state: "failed"; reason: string };

// Whether a newer Readily is published, and how an install is going. Read
// by polling `update_status`, the same way the Engine's own status is: the
// shell subscribes to nothing, so a screen that mounts late misses nothing.
// A check that could not be made reads as `idle` — the reader never asked
// for it, so a network that was down has nothing to say to them.
export type UpdateStatus =
  | { state: "idle" }
  | { state: "available"; version: string; notes: string | null }
  // Newer, and not this copy's to install: on Linux a package belongs to
  // its package manager (ADR 0016), so the reader is only told.
  | { state: "announced"; version: string; notes: string | null }
  | { state: "installing" }
  // `untouched`: whether this build is still the one on disk. False when
  // the swap itself failed, which can leave no Readily to relaunch.
  | { state: "failed"; reason: string; untouched: boolean };

// What the shell shows about reaching the Engine. `detail` splits the
// supervisor's pre-ready states into the three waits that feel different to
// a reader: the first-run environment build, an ordinary launch, and a
// recovery after the Engine died. The port and attempt counts stay behind
// this boundary — they are the supervisor's business, not a screen's.
export type Connection =
  // The first-run environment build, and the last line `uv` wrote — `null`
  // before it has written one. The note rides on this variant alone
  // because it is the only wait long enough to need proof it is moving.
  | { state: "starting"; detail: "provisioning"; note: string | null }
  | { state: "starting"; detail: "launching" | "restarting" }
  | { state: "ready" }
  | { state: "failed"; message: string };

// How a pull ended. `cancelled` is the reader (or a reload) closing the
// request; the Engine says nothing about it.
export type PullOutcome =
  | { kind: "done" }
  | { kind: "failed"; failure: PullFailure }
  | { kind: "cancelled" };

// The Voice a Narration is made with: a Catalog entry and one of the
// Voices it offers. The Engine resolves it against the baked Manifest
// before answering, so it always names a Voice Model the Catalog still has
// — the shell renders it without a fallback of its own.
export interface VoiceSelection {
  modelId: string;
  voiceId: string;
}

// A page the Engine fetched for "Open link": its bytes exactly as they
// arrived, and the Content-Type they arrived with.
export interface FetchedPage { bytes: Uint8Array; contentType: string }

export interface WatchHandlers {
  onConnection?: (connection: Connection) => void;
}

export interface EngineClient {
  watch: (handlers: WatchHandlers, signal: AbortSignal) => Promise<void>;
  // Ask the supervisor to start the Engine over after it gave up. The only
  // way back from a failed connection, and the reason a first run whose
  // network dropped is a retry rather than a dead app. Resolves once the
  // supervisor has been asked — what happens next arrives on `watch`.
  retryEngine: () => Promise<void>;
  // The launch port and token, for the narration routes the player reads
  // itself. Throws while the Engine is not ready.
  endpoint: () => EngineConfig;
  // Start a Narration on the files-per-Block routes; resolves its id. The
  // Engine refuses a Voice Model that is not installed or not supported here
  // with its own sentence.
  createNarration: (
    source: string,
    voice: VoiceSelection,
  ) => Promise<string>;
  // Everything the reader has chosen, in one read. `measure` asks for the
  // disk usage, which is otherwise `null` (`docs/wire.md`).
  settings: (measure?: boolean) => Promise<Settings>;
  // Change any subset of the settings, built on the ones whose `revision` is
  // given. Answers with all of them after the change has been applied, plus
  // the audio applying it removed, or `"stale"` when the settings have changed
  // since that revision. Rejects with the Engine's refusal. Neither `"stale"`
  // nor a refusal writes anything.
  changeSettings: (
    change: SettingsChange,
    revision: string,
    measure?: boolean,
  ) => Promise<SettingsApplied | "stale">;
  // Have the Engine fetch the page behind a link the reader asked to read.
  // Refused unless it is a public https HTML or plain-text page, with the
  // Engine's own reader-facing sentence as the error (`docs/wire.md`).
  fetchPage: (url: string) => Promise<FetchedPage>;
  // The whole Catalog with what the store holds for each entry. Baked into
  // the release, so this answers with the network off and nothing on disk
  // (ADR 0003 §1).
  models: () => Promise<Catalog>;
  // Download one Voice Model, reporting progress until it ends. Closing
  // `signal` cancels the download on the Engine. Resolves with how it ended;
  // rejects only with the Engine's refusal to start (another download is
  // running, or the model is not one this machine runs).
  pullModel: (
    modelId: string,
    onProgress: (progress: PullProgress) => void,
    signal: AbortSignal,
  ) => Promise<PullOutcome>;
  // Removes a Voice Model's files, idempotently. Refused while that model
  // is being downloaded.
  deleteModel: (modelId: string) => Promise<void>;
  // Show the audio folder — where every Export lands — in the Finder,
  // making it first if nothing has been exported yet. Same shape as
  // `openDataFolder`: the Rust side names the folder, and nothing crosses.
  openAudioFolder: () => Promise<void>;
  // Show the data folder in the Finder. Goes to the supervisor rather than
  // over the wire: the folder is the Rust side's own idea of where it put
  // things, and the command takes no arguments, so nothing the webview
  // holds can steer what gets opened (threat model B4).
  openDataFolder: () => Promise<void>;
  // Show the log file in the Finder: the one file a reader is asked to
  // send with a bug report. Same shape as `openDataFolder`, for the same
  // reason: the path is the Rust side's own, and nothing crosses.
  revealLogs: () => Promise<void>;
  // Whether a newer Readily is published. Goes to the supervisor, not over
  // the wire: the update check is the Rust side's network call, made
  // against the endpoint and the signing key this build was compiled with.
  updateStatus: () => Promise<UpdateStatus>;
  // Take the update that was offered. Argument-free like the rest, so no
  // version, URL or host crosses the boundary to say which release to
  // install (threat model B4, B6). Readily restarts itself when it lands,
  // so this resolving means only that the install has started.
  installUpdate: () => Promise<void>;
  // Open the download page in the reader's browser, for a release this copy
  // cannot install itself. The page is fixed in the Rust side; no URL
  // crosses the boundary.
  openDownloadPage: () => Promise<void>;
}
