import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "./App";
import { readyClient, settingsEngine } from "./engine/client.testing";
import type { Connection, EngineClient, PullOutcome, UpdateStatus, VoiceSelection, WatchHandlers } from "./engine/types";
import type {
  BlockInfo,
  Catalog,
  ExportFormat,
  NarrationSummary,
  Overrides,
  PullProgress,
  SettingsChange,
  StreamMessage,
} from "./engine/wire";
import type { PlayerLog } from "./player/player";
import { FakeOutput, must } from "./player/harness.testing";
import { SOURCE_CHARACTER_LIMIT } from "./shell/estimate";
import type { RetentionBinding } from "./shell/useRetention";
import type { NarrationDeps } from "./shell/useNarration";
import { acceptLicences } from "./shell/terms";
import epub from "../fixtures/inputs/lantern.epub?url&inline";
import epubSource from "../fixtures/inputs/epub.source.txt?raw";

// The Engine's sentence, wherever the shell put it — or nothing at all when
// it is nowhere. For a test that only cares that the reader was told.
const engineSaid = (sentence: string) => screen.queryAllByText(sentence)[0] ?? null;

// Renders the app and waits past the launch screen to the shell, the way a
// reader with the Engine up and a Voice Model on disk arrives at it.
const renderShell = async (client: EngineClient, narrationDeps?: NarrationDeps) => {
  render(narrationDeps === undefined ? <App client={client} /> : <App client={client} narrationDeps={narrationDeps} />);
  await screen.findByRole("main", { name: "Readily" });
  // The composer takes focus on arrival, and a prompt waits for the reader to
  // stop typing; these scenarios are about everything but that wait.
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
};

// Every fixture's licence, accepted the way a returning reader already has;
// the tests about the launch screen's tick clear it.
beforeEach(() => acceptLicences(["Apache-2.0"]));

afterEach(() => {
  cleanup();
  localStorage.clear();
});

test("the dials are in Settings and not on the main page, at the entry's presets", async () => {
  const { client } = fakeClient({ catalog: STEPS_CATALOG });
  await renderShell(client);
  expect(screen.queryByRole("spinbutton", { name: "Steps" })).toBeNull();

  const settings = await openSettings();
  const field = await within(settings).findByRole("spinbutton", { name: "Steps" });
  expect(field).toHaveProperty("value", "8");
  expect(within(settings).getByText("Preset")).toBeTruthy();
});

test("changing a dial sends it for this Voice and shows it as the reader's own", async () => {
  const fake = fakeClient({ catalog: STEPS_CATALOG });
  await renderShell(fake.client);
  const settings = await openSettings();
  const field = await within(settings).findByRole("spinbutton", { name: "Steps" });

  fireEvent.change(field, { target: { value: "12" } });
  fireEvent.blur(field);

  await waitFor(() =>
    expect(fake.writeControls).toHaveBeenCalledWith(
      { modelId: "kokoro:82m", voiceId: "af_heart" },
      { steps: 12 },
    ),
  );
  expect(await within(settings).findByText("Your setting. The preset is 8.")).toBeTruthy();
  expect(field).toHaveProperty("value", "12");
});

test("Enter in a number dial saves it", async () => {
  const fake = fakeClient({ catalog: STEPS_CATALOG });
  await renderShell(fake.client);
  const settings = await openSettings();
  const field = await within(settings).findByRole("spinbutton", { name: "Steps" });

  fireEvent.change(field, { target: { value: "9" } });
  fireEvent.keyDown(field, { key: "Enter" });

  await waitFor(() => expect(fake.writeControls).toHaveBeenCalledOnce());
});

test("back to preset clears the reader's value and shows the preset again", async () => {
  const fake = fakeClient({ catalog: STEPS_CATALOG, controls: { steps: 12 } });
  await renderShell(fake.client);
  const settings = await openSettings();
  const field = await within(settings).findByRole("spinbutton", { name: "Steps" });
  expect(field).toHaveProperty("value", "12");

  fireEvent.click(within(settings).getByRole("button", { name: "Steps: back to preset" }));

  await waitFor(() =>
    expect(fake.writeControls).toHaveBeenCalledWith(
      { modelId: "kokoro:82m", voiceId: "af_heart" },
      {},
    ),
  );
  await waitFor(() => expect(field).toHaveProperty("value", "8"));
  expect(within(settings).getByText("Preset")).toBeTruthy();
  expect(within(settings).queryByRole("button", { name: /back to preset/ })).toBeNull();
});

test("a dial at its preset offers no way back", async () => {
  const { client } = fakeClient({ catalog: STEPS_CATALOG });
  await renderShell(client);
  const settings = await openSettings();
  await within(settings).findByRole("spinbutton", { name: "Steps" });
  expect(within(settings).queryByRole("button", { name: /back to preset/ })).toBeNull();
});

test("a model that declares no dials shows none, whatever was saved for it", async () => {
  const { client } = fakeClient({ controls: { steps: 12 } });
  await renderShell(client);
  const settings = await openSettings();
  await within(settings).findByLabelText("Audio to keep");
  expect(within(settings).queryByRole("spinbutton")).toBeNull();
  expect(within(settings).queryByText("Controls")).toBeNull();
});

test("a value the Engine refuses is explained and the old value stays", async () => {
  const { client } = fakeClient({
    catalog: STEPS_CATALOG,
    refuseControls: "Steps must be between 1 and 30.",
  });
  await renderShell(client);
  const settings = await openSettings();
  const field = await within(settings).findByRole("spinbutton", { name: "Steps" });

  fireEvent.change(field, { target: { value: "99" } });
  fireEvent.blur(field);

  const refusal = await within(settings).findByRole("alert");
  expect(refusal.textContent).toBe("Steps must be between 1 and 30.");
  expect(field.closest(".control")?.contains(refusal)).toBe(true);
  expect(field).toHaveProperty("value", "8");
  expect(within(settings).getByText("Preset")).toBeTruthy();
});

test("Settings holds the clean-up settings and the measurements together", async () => {
  const { client } = fakeClient({ catalog: STEPS_CATALOG });
  await renderShell(client);
  expect(screen.queryByRole("region", { name: "Diagnostics" })).toBeNull();

  const settings = await openSettings();
  expect(await within(settings).findByLabelText("Audio to keep")).toBeTruthy();
  expect(within(settings).getByLabelText("Remove audio after")).toBeTruthy();
  expect(within(settings).getByRole("spinbutton", { name: "Steps" })).toBeTruthy();
  expect(
    within(within(settings).getByRole("region", { name: "Diagnostics" })).getByText(
      "Start a Narration to see measurements.",
    ),
  ).toBeTruthy();
});

const KOKORO_BYTES = 1024 * 1024 * 337;

const CATALOG: Catalog = {
  defaultModelId: "kokoro:82m",
  defaultFastModelId: null,
  models: [
    {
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
      voices: [
        {
          id: "af_heart",
          name: "Heart",
          language: "en-US",
          preview: "kokoro/82m/af_heart.m4a",
        },
      ],
      defaultVoiceId: "af_heart",
      state: { kind: "available", bytes: KOKORO_BYTES },
      parameters: {},
      presets: {},
      referenceLicenses: [],
      runsHere: true,
    },
    {
      id: "qwen3-tts:0.6b",
      name: "Qwen3 TTS",
      tier: "expressive",
      licenseTerms: {
        id: "Apache-2.0",
        name: "Apache 2.0",
        bindsReader: false,
        credit: null,
        attribution: null,
        text: "Apache License\nVersion 2.0, January 2004",
      },
      ramClassGb: 3,
      sampleRate: 24000,
      voices: [
        { id: "Chelsie", name: "Chelsie", language: "en-US", preview: null },
      ],
      defaultVoiceId: "Chelsie",
      state: { kind: "available", bytes: 1024 * 1024 * 1700 },
      parameters: {},
      presets: {},
      referenceLicenses: [],
      runsHere: true,
    },
  ],
};

const STEPS_CATALOG: Catalog = {
  ...CATALOG,
  models: CATALOG.models.map((entry) =>
    entry.id === "kokoro:82m"
      ? {
          ...entry,
          presets: { steps: 8 },
          parameters: {
            steps: {
              label: "Steps",
              kind: "integer" as const,
              unit: "steps",
              description: "Generation steps",
              hardRange: { min: 1, max: 30, minExclusive: false },
              recommendedRange: null,
              nullable: false,
            },
          },
        }
      : entry,
  ),
};

const QWEN_BYTES = 1024 * 1024 * 1700;

// What the model store holds for one entry; the fake Engine folds it into
// the listing as the entry's `state`.
type Disk = { id: string; installed: boolean; diskBytes: number };

const NOTHING_INSTALLED: [Disk, Disk] = [
  {
    id: "kokoro:82m",
    installed: false,
    diskBytes: 0,
  },
  {
    id: "qwen3-tts:0.6b",
    installed: false,
    diskBytes: 0,
  },
];

const BOTH_INSTALLED: [Disk, Disk] = [
  {
    id: "kokoro:82m",
    installed: true,
    diskBytes: KOKORO_BYTES,
  },
  {
    id: "qwen3-tts:0.6b",
    installed: true,
    diskBytes: QWEN_BYTES,
  },
];

const downloadingKokoro = (overrides: Partial<PullProgress> = {}): PullProgress => ({
  phase: "downloading",
  totalBytes: KOKORO_BYTES,
  receivedBytes: 1024 * 1024 * 120,
  ...overrides,
});

const failedKokoro = (): PullOutcome => ({
  kind: "failed",
  failure: { code: "download_failed", message: "The download could not be completed." },
});

const GIGABYTE = 1024 * 1024 * 1024;

// ADR 0004 §5's own defaults.
type Retention = NonNullable<RetentionBinding["settings"]>;

const DEFAULT_RETENTION: Retention = {
  audioBudgetBytes: 5 * GIGABYTE,
  keepAudioDays: null,
  diskUsage: {
    modelsBytes: KOKORO_BYTES + QWEN_BYTES,
    audioBytes: 3 * GIGABYTE,
  },
};

// Defaults for fakeClient that keep the whole union as their type, so a test can
// pass any other member for the same option.
const ready = (): Connection => ({ state: "ready" });
const kokoroHeart = (): VoiceSelection => ({ modelId: "kokoro:82m", voiceId: "af_heart" });
const idleUpdate = (): UpdateStatus => ({ state: "idle" });
const noControls = (): Overrides => ({});
const notRefused = (): string | null => null;

const fakeClient = ({
  connection = ready(),
  speed = 1,
  createNarration = vi.fn<EngineClient["createNarration"]>(async () => "n-1"),
  setSpeed = vi.fn(async (speed: number) => void speed),
  fetchPage = vi.fn(async (url: string) => ({
    bytes: new TextEncoder().encode(`The page at ${url}.`),
    contentType: "text/plain",
  })),
  catalog = CATALOG,
  catalogFails = false,
  models = BOTH_INSTALLED,
  holdModels = false,
  downloadModel = vi.fn<(modelId: string) => void>(),
  deleteModel = vi.fn<EngineClient["deleteModel"]>(async () => {}),
  selection = kokoroHeart(),
  voiceFails = false,
  selectVoice = vi.fn(async (chosen: VoiceSelection) => chosen),
  retryEngine = vi.fn(async () => {}),
  retention = DEFAULT_RETENTION,
  retentionFails = false,
  holdRetention = false,
  openAudioFolder = vi.fn(async () => {}),
  openDataFolder = vi.fn(async () => {}),
  revealLogs = vi.fn(async () => {}),
  update = idleUpdate(),
  installUpdate = vi.fn(async () => {}),
  openDownloadPage = vi.fn(async () => {}),
  controls = noControls(),
  refuseControls = notRefused(),
} = {}) => {
  let savedControls = controls;
  const writeControls = vi.fn(async (_voice: VoiceSelection, next: Overrides) => {
    if (refuseControls !== null) throw new Error(refuseControls);
    savedControls = next;
    return next;
  });
  let offering = update;
  const updateStatus = vi.fn(async () => offering);
  let listening: WatchHandlers = {};
  // The pull the app has open, which a test moves along by hand.
  let pulling: { onProgress: (progress: PullProgress) => void; end: (outcome: PullOutcome) => void } | null = null;
  let store: Disk[] = models;
  const watch = vi.fn(async (handlers: WatchHandlers) => {
    listening = handlers;
    handlers.onConnection?.(connection);
  });
  let catalogRefuses = catalogFails;
  let release = () => {};
  const held = holdModels
    ? new Promise<void>((resolve) => {
        release = resolve;
      })
    : Promise.resolve();
  const listModels = vi.fn(async () => {
    if (catalogRefuses) throw new Error("The Catalog could not be read.");
    await held;
    return {
      ...catalog,
      models: catalog.models.map((entry) => {
        const disk = store.find((on) => on.id === entry.id);
        return {
          ...entry,
          state: disk?.installed
            ? ({ kind: "installed", diskBytes: disk.diskBytes } as const)
            : entry.state,
        };
      }),
    };
  });
  const pullModel = vi.fn(
    (modelId: string, onProgress: (progress: PullProgress) => void, signal: AbortSignal) =>
      new Promise<PullOutcome>((resolve) => {
        downloadModel(modelId);
        pulling = { onProgress, end: resolve };
        signal.addEventListener("abort", () => resolve({ kind: "cancelled" }));
      }),
  );
  let chosenVoice = selection;
  let savedSpeed = speed;
  const storeVoice = vi.fn(async (chosen: VoiceSelection) => {
    chosenVoice = await selectVoice(chosen);
    return chosenVoice;
  });
  let policy = retention;
  let readFails = false;
  // The first read fails, as one on connect can; the reads after it answer.
  let voiceUnread = voiceFails;
  let answerRetention = () => {};
  const heldRetention = holdRetention
    ? new Promise<void>((resolve) => {
        answerRetention = resolve;
      })
    : Promise.resolve();
  const setRetention = vi.fn(async (knob: SettingsChange) => {
    await heldRetention;
    if (retentionFails) throw new Error("Retention could not be saved.");
    const audioBudgetBytes = knob.audioBudgetBytes ?? policy.audioBudgetBytes;
    const audioBytes = Math.min(policy.diskUsage.audioBytes, audioBudgetBytes);
    const evictedBytes = policy.diskUsage.audioBytes - audioBytes;
    policy = {
      audioBudgetBytes,
      keepAudioDays: knob.keepAudioDays === undefined ? policy.keepAudioDays : knob.keepAudioDays,
      diskUsage: { ...policy.diskUsage, audioBytes },
    };
    return evictedBytes;
  });
  // `/settings` as the Engine keeps it. The same Overrides stand for
  // whichever Voice is chosen, which is all a test here ever looks at.
  const stored = (measure = false) => ({
    version: 1,
    revision: "stored",
    ...chosenVoice,
    speed: savedSpeed,
    audioBudgetBytes: policy.audioBudgetBytes,
    keepAudioDays: policy.keepAudioDays,
    diskUsage: measure ? policy.diskUsage : null,
    overrides: { [chosenVoice.modelId]: { [chosenVoice.voiceId]: savedControls } },
  });
  const readSettings = vi.fn(async (measure?: boolean) => {
    if (voiceUnread) {
      voiceUnread = false;
      throw new Error("The voice settings table is missing.");
    }
    if (readFails) throw new Error("Retention could not be read.");
    return stored(measure);
  });
  // Each field goes to the spy a test watches for it.
  const changeSettings = vi.fn(async (change: SettingsChange, _revision: string, measure?: boolean) => {
    if (change.modelId !== undefined && change.voiceId !== undefined) {
      await storeVoice({ modelId: change.modelId, voiceId: change.voiceId });
    }
    if (change.speed !== undefined) {
      await setSpeed(change.speed);
      savedSpeed = change.speed;
    }
    for (const [modelId, byVoice] of Object.entries(change.overrides ?? {})) {
      for (const [voiceId, next] of Object.entries(byVoice)) await writeControls({ modelId, voiceId }, next);
    }
    const retained = change.audioBudgetBytes !== undefined || change.keepAudioDays !== undefined;
    const evictedBytes = retained ? await setRetention(change) : 0;
    return { ...stored(measure), evictedBytes };
  });
  const client = {
    watch,
    endpoint: () => ({ port: 1, token: "test" }),
    createNarration,
    settings: readSettings,
    changeSettings,
    fetchPage,
    models: listModels,
    pullModel,
    deleteModel,
    retryEngine,
    openAudioFolder,
    openDataFolder,
    revealLogs,
    updateStatus,
    installUpdate,
    openDownloadPage,
  } satisfies EngineClient;

  return {
    client,
    setSpeed,
    fetchPage,
    listModels,
    downloadModel,
    deleteModel,
    readSettings,
    selectVoice,
    retryEngine,
    setRetention,
    openAudioFolder,
    openDataFolder,
    revealLogs,
    updateStatus,
    installUpdate,
    // What the supervisor answers the next poll with. The check happens in
    // Rust seconds after launch, so a test that wants the offer moves this
    // and lets the poll find it.
    createNarration,
    writeControls,
    serveUpdate: (next: UpdateStatus) => {
      offering = next;
    },
    serveRetention: (next: Retention) => {
      policy = next;
    },
    failReads: (failing: boolean) => {
      readFails = failing;
    },
    answerRetention: () => act(async () => answerRetention()),
    recoverCatalog: () => {
      catalogRefuses = false;
    },
    serveModels: (next: Disk[]) => {
      store = next;
    },
    releaseModels: () => act(async () => release()),
    emitProgress: (progress: PullProgress) =>
      act(async () => pulling?.onProgress(progress)),
    finishPull: (outcome: PullOutcome) => act(async () => pulling?.end(outcome)),
    connect: (next: Connection) => act(async () => listening.onConnection?.(next)),
    // An Engine restart, which is what makes the shell read the listing again.
    restart: async () => {
      await act(async () => listening.onConnection?.({ state: "starting", detail: "restarting" }));
      await act(async () => listening.onConnection?.({ state: "ready" }));
    },
  };
};

// The audio element a spied play() was called on.
const playedElement = (instances: unknown[]) => {
  const element = instances[0];
  if (!(element instanceof HTMLAudioElement)) throw new Error("play() was not called on an audio element");
  return element;
};

const historyList = () => screen.getByRole("group", { name: "History" });
const historyRows = () => within(historyList()).queryAllByRole("listitem");
const openRow = (index = 0) =>
  must(within(must(historyRows()[index])).getAllByRole("button")[0]);

const narrateButton = () => screen.getByRole<HTMLButtonElement>("button", { name: "Narrate" });

const emptyDisk = async (overrides: Parameters<typeof fakeClient>[0] = {}) => {
  const fake = fakeClient({ models: BOTH_INSTALLED, ...overrides });
  await renderShell(fake.client);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());

  fake.serveModels(NOTHING_INSTALLED);
  await fake.restart();
  await waitFor(() =>
    expect(screen.getByRole("button", { name: /^Voice Model/ })).toBeTruthy(),
  );
  await waitFor(() => expect(fake.listModels).toHaveBeenCalledTimes(2));
  return fake;
};

test("the composer counts a Source the way the Engine counts it", async () => {
  // The Engine caps `input` in code points; an emoji is one character to it
  // and two UTF-16 code units to JavaScript.
  const { client } = fakeClient();
  await renderShell(client);

  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "🌊".repeat(3) },
  });

  await waitFor(() =>
    expect(screen.getByText(/^3 characters/)).toBeTruthy(),
  );
});

test("Open link reads the page through the Engine into the draft", async () => {
  const { client, fetchPage } = fakeClient();
  await renderShell(client);

  fireEvent.click(screen.getByRole("button", { name: "Open link" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Link" }), {
    target: { value: "https://example.com/story" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Read" }));

  await waitFor(() =>
    expect(
      screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Source" }).value,
    ).toBe("The page at https://example.com/story."),
  );
  expect(fetchPage).toHaveBeenCalledWith("https://example.com/story");
});

test("past its first run, Readily opens on an empty shell and nothing else", async () => {
  const { client } = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(client);

  expect(screen.getByRole("complementary", { name: "Sidebar" })).toBeTruthy();
  expect(screen.getByRole("main", { name: "Readily" })).toBeTruthy();
  expect(screen.getByRole("heading", { level: 1, name: "What should I read?" })).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy();
  expect(narrateButton().disabled).toBe(true);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());
  // With no player to carry it, the row is where a sentence would be shown.
  expect(
    document.querySelector(".narration__line")?.classList.contains("visually-hidden"),
  ).toBe(false);
});

test("the launch screen covers the composer until the Engine is ready", async () => {
  const { client, connect } = fakeClient({
    connection: { state: "starting", detail: "restarting" },
  });
  render(<App client={client} />);

  expect(await screen.findByText("Restarting the Engine…")).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Source" })).toBe(null);

  await connect({ state: "starting", detail: "launching" });
  expect(screen.getByText("Starting the Engine…")).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Source" })).toBe(null);

  await connect({ state: "ready" });
  expect(await screen.findByRole("textbox", { name: "Source" })).toBeTruthy();
});

// ~337 MB to fetch before Readily can read a word (ADR 0001 §6).

test("a clean machine is told what the wait is for, not shown an app that cannot read", async () => {
  const { client } = fakeClient({
    connection: { state: "starting", detail: "provisioning", note: null },
  });
  render(<App client={client} />);

  await waitFor(() =>
    expect(screen.getByText("Setting up Readily…")).toBeTruthy(),
  );
  expect(screen.getByText(/This happens once/)).toBeTruthy();
  expect(screen.queryByRole("complementary", { name: "Sidebar" })).toBe(null);
  expect(screen.queryByRole("textbox", { name: "Source" })).toBe(null);
});

test("one tick accepts every licence before anything is downloaded, and is remembered", async () => {
  localStorage.clear();
  const { client, downloadModel } = fakeClient({ models: NOTHING_INSTALLED });
  render(<App client={client} />);

  const tick = await screen.findByRole("checkbox", {
    name: "I accept the terms and conditions of every voice model Readily supports",
  });
  fireEvent.click(screen.getByRole("button", { name: "Apache 2.0" }));
  expect(await screen.findByText(/Apache License/)).toBeTruthy();
  expect(downloadModel).not.toHaveBeenCalled();

  fireEvent.click(tick);
  await waitFor(() => expect(downloadModel).toHaveBeenCalledWith("kokoro:82m"));

  cleanup();
  const again = fakeClient();
  await renderShell(again.client);
  expect(screen.queryByRole("checkbox")).toBe(null);
});

test("a Catalog that cannot be read says so, and Try again reads it once it can", async () => {
  localStorage.clear();
  const { client, recoverCatalog } = fakeClient({ catalogFails: true });
  render(<App client={client} />);

  expect(
    await screen.findByText("Readily could not check what is already downloaded."),
  ).toBeTruthy();
  expect(screen.getByText("The Catalog could not be read.")).toBeTruthy();

  recoverCatalog();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));

  fireEvent.click(await screen.findByRole("checkbox", {
    name: "I accept the terms and conditions of every voice model Readily supports",
  }));
  expect(await screen.findByRole("main", { name: "Readily" })).toBeTruthy();
});

test("the first Voice Model is fetched without being asked for, and named while it lands", async () => {
  const { client, downloadModel, emitProgress, finishPull, serveModels } = fakeClient({
    models: NOTHING_INSTALLED,
  });
  render(<App client={client} />);

  await waitFor(() =>
    expect(downloadModel).toHaveBeenCalledWith("kokoro:82m"),
  );
  await emitProgress(downloadingKokoro());
  expect(screen.getByText("Getting the first voice model…")).toBeTruthy();
  expect(screen.getByText("Kokoro — 120.0 MB of 337.0 MB")).toBeTruthy();
  expect(screen.getByRole("progressbar", { name: "Download progress" })).toBeTruthy();

  await emitProgress(downloadingKokoro({ phase: "verifying" }));
  expect(
    screen.getByText("Checking the files match what Readily expects…"),
  ).toBeTruthy();

  serveModels(BOTH_INSTALLED);
  await finishPull({ kind: "done" });

  await waitFor(() =>
    expect(
      screen.getByRole("heading", { level: 1, name: "What should I read?" }),
    ).toBeTruthy(),
  );
  expect(downloadModel).toHaveBeenCalledTimes(1);
});

test("a first-run download that dies is a retry, not a dead end", async () => {
  const { client, downloadModel, finishPull } = fakeClient({
    models: NOTHING_INSTALLED,
  });
  render(<App client={client} />);
  await waitFor(() => expect(downloadModel).toHaveBeenCalledTimes(1));

  await finishPull(failedKokoro());

  expect(
    await screen.findByText("The download could not be completed."),
  ).toBeTruthy();
  expect(
    screen.getByText("Trying again picks up where it stopped."),
  ).toBeTruthy();
  expect(downloadModel).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Try again" }));

  expect(downloadModel).toHaveBeenCalledTimes(2);
});

test("an Engine that gave up on a first run can be started over", async () => {
  const { client, retryEngine } = fakeClient({
    connection: {
      state: "failed",
      message: "`uv sync --locked` failed — gave up after 5 attempts",
    },
    models: NOTHING_INSTALLED,
  });
  render(<App client={client} />);

  await waitFor(() =>
    expect(
      screen.getByText("Readily could not finish setting itself up."),
    ).toBeTruthy(),
  );
  expect(screen.getByText(/Setting up needs the network/)).toBeTruthy();
  expect(
    screen.getByText("`uv sync --locked` failed — gave up after 5 attempts"),
  ).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Try again" }));

  await waitFor(() => expect(retryEngine).toHaveBeenCalledOnce());
});

test("a first run whose reads refuse is a button, not a spinner forever", async () => {
  const { client, listModels: listCatalog } = fakeClient({
    catalogFails: true,
    models: NOTHING_INSTALLED,
  });
  render(<App client={client} />);

  await waitFor(() =>
    expect(
      screen.getByText("Readily could not check what is already downloaded."),
    ).toBeTruthy(),
  );
  expect(screen.getByText("The Catalog could not be read.")).toBeTruthy();
  expect(listCatalog).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Try again" }));

  await waitFor(() => expect(listCatalog).toHaveBeenCalledTimes(2));
});

test("the first-run screen never comes back once the app has been usable", async () => {
  await emptyDisk();

  expect(
    screen.getByRole("heading", { level: 1, name: "What should I read?" }),
  ).toBeTruthy();
  expect(screen.queryByText("Getting the first voice model…")).toBe(null);
});

test("the composer estimates the Source before anything is narrated", async () => {
  const { client } = fakeClient();
  await renderShell(client);

  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "a".repeat(155) },
  });

  await waitFor(() =>
    expect(screen.getByText("155 characters · about 0:10")).toBeTruthy(),
  );
});

test("a file let go outside the composer is refused; dragged text is not", () => {
  const { client } = fakeClient();
  render(<App client={client} />);

  const file = createEvent.drop(document.body, {
    dataTransfer: { types: ["Files"], files: [], items: [] },
  });
  fireEvent(document.body, file);
  expect(file.defaultPrevented).toBe(true);

  const text = createEvent.dragOver(document.body, {
    dataTransfer: { types: ["text/plain"] },
  });
  fireEvent(document.body, text);
  expect(text.defaultPrevented).toBe(false);
});

test("a Source past the Engine's limit is refused with a sentence, not a 422", async () => {
  const { client, createNarration } = fakeClient();
  await renderShell(client);

  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "a".repeat(SOURCE_CHARACTER_LIMIT + 1) },
  });

  await waitFor(() =>
    expect(
      screen.getByText(/1 more than Readily can narrate at once/),
    ).toBeTruthy(),
  );
  expect(narrateButton().disabled).toBe(true);
  expect(createNarration).not.toHaveBeenCalled();
});

test("with nothing downloaded, Narrate says so instead of offering a refusal", async () => {
  const { createNarration } = await emptyDisk();
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "A local Narration." },
  });

  await waitFor(() =>
    expect(
      screen.getByText(
        "Readily needs the chosen voice model on disk to read with. Pick it from the model menu to download it.",
      ),
    ).toBeTruthy(),
  );
  expect(narrateButton().disabled).toBe(true);
  expect(createNarration).not.toHaveBeenCalled();
});

test("a Voice Model downloaded is not the chosen one downloaded", async () => {
  const { client, createNarration } = fakeClient({
    selection: { modelId: "kokoro:82m", voiceId: "af_heart" },
    models: [NOTHING_INSTALLED[0], BOTH_INSTALLED[1]],
  });
  await renderShell(client);
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "A local Narration." },
  });

  await waitFor(() =>
    expect(
      screen.getByText(
        "Readily needs the chosen voice model on disk to read with. Pick it from the model menu to download it.",
      ),
    ).toBeTruthy(),
  );
  expect(narrateButton().disabled).toBe(true);
  expect(createNarration).not.toHaveBeenCalled();
});

test("the launch screen holds until the model store has answered", async () => {
  const { client, releaseModels } = fakeClient({ holdModels: true });
  render(<App client={client} />);

  expect(await screen.findByText("Nearly ready…")).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Source" })).toBe(null);

  await releaseModels();
  expect(await screen.findByRole("textbox", { name: "Source" })).toBeTruthy();
});

test("New Narration keeps an unsent draft", async () => {
  const { client } = fakeClient();
  await renderShell(client);
  const source = screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "Source",
  });
  fireEvent.change(source, { target: { value: "Something to keep." } });

  fireEvent.click(screen.getByRole("button", { name: "New Narration" }));

  expect(source.value).toBe("Something to keep.");
});

test("no meter, no Block table, no unactionable percentage", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await waitFor(() => expect(engineSaid("Reading aloud…")).toBeTruthy());

  const container = document.body;
  expect(container.querySelector("progress")).toBe(null);
  expect(container.querySelector("meter")).toBe(null);
  expect(container.querySelector("table")).toBe(null);
  expect(container.textContent).not.toMatch(/%/);
});

test("the line a reader is told the Narration by is never remounted", async () => {
  // An `aria-live` region that arrives already holding its first message is
  // announced unreliably, so it must be mounted before there is anything to say.
  const bench = narrationBench();
  const { client } = fakeClient();
  await renderShell(client, bench.deps);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());

  const region = () => document.querySelector(".narration__line");
  const before = region();
  expect(before).toBeTruthy();
  expect(before?.textContent).toBe("");

  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "One. Two. Three." },
  });
  fireEvent.click(narrateButton());
  await waitFor(() => expect(screen.getByRole("heading", { level: 1 })).toBeTruthy());

  expect(region()).toBe(before);
  await waitFor(() => expect(before?.textContent).toBe("Getting the words ready…"));
});

const popover = () => screen.getByRole("group", { name: "Voice Models" });

const voiceShown = async (model: string, voice: string) => {
  await screen.findByRole("button", { name: `Voice Model: ${model}` });
  await waitFor(() =>
    expect(document.querySelector(".carousel__voice")?.textContent).toBe(voice),
  );
};

const modelRowIn = (name: string) =>
  within(popover()).getByRole("button", { name: new RegExp(`^${name}`) });

const ONLY_QWEN_INSTALLED: [Disk, Disk] = [
  {
    id: "kokoro:82m",
    installed: false,
    diskBytes: 0,
  },
  {
    id: "qwen3-tts:0.6b",
    installed: true,
    diskBytes: QWEN_BYTES,
  },
];

test("the pill names the Voice Model the Engine remembers, and lists the rest", async () => {
  const { client } = fakeClient({
    models: BOTH_INSTALLED,
    selection: { modelId: "qwen3-tts:0.6b", voiceId: "Chelsie" },
  });
  await renderShell(client);

  await voiceShown("Qwen3 TTS", "Chelsie");
  await openPopover();

  expect(modelRowIn("Qwen3 TTS").getAttribute("aria-current")).toBe("true");
  expect(modelRowIn("Kokoro").getAttribute("aria-current")).toBe(null);
  expect(within(popover()).getByText("instant")).toBeTruthy();
  expect(within(popover()).getByText("expressive")).toBeTruthy();
  expect(within(popover()).queryByRole("button", { name: /^Download / })).toBe(null);
});

test("switching Voice Model tells the Engine, so the choice outlives the session", async () => {
  const { client, selectVoice } = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");
  await openPopover();

  fireEvent.click(modelRowIn("Qwen3 TTS"));

  await waitFor(() =>
    expect(selectVoice).toHaveBeenCalledWith({
      modelId: "qwen3-tts:0.6b",
      voiceId: "Chelsie",
    }),
  );
  await voiceShown("Qwen3 TTS", "Chelsie");
  expect(screen.queryByRole("group", { name: "Voice Models" })).toBe(null);
});

test("coming back to a Voice Model lands on the Voice it was last left on", async () => {
  const kokoro = must(CATALOG.models[0]);
  const rest = CATALOG.models.slice(1);
  const bella = { id: "af_bella", name: "Bella", language: "en-US", preview: null };
  const catalog = {
    ...CATALOG,
    models: [{ ...kokoro, voices: [...kokoro.voices, bella] }, ...rest],
  };
  const { client } = fakeClient({ catalog, models: BOTH_INSTALLED });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");

  fireEvent.click(screen.getByRole("button", { name: "Next voice" }));
  await voiceShown("Kokoro", "Bella");
  await openPopover();
  fireEvent.click(modelRowIn("Qwen3 TTS"));
  await voiceShown("Qwen3 TTS", "Chelsie");
  await openPopover();
  fireEvent.click(modelRowIn("Kokoro"));

  await voiceShown("Kokoro", "Bella");
});

test("launch reads the settings once, for the Voice, the speed and the dials alike", async () => {
  const engine = settingsEngine({
    modelId: "kokoro:82m",
    voiceId: "af_heart",
    speed: 1.5,
    audioBudgetBytes: 5 * GIGABYTE,
    keepAudioDays: null,
    overrides: { "kokoro:82m": { af_heart: { steps: 12 } } },
  });
  await engine.ready;
  const fake = fakeClient({ catalog: STEPS_CATALOG });
  await renderShell({ ...fake.client, settings: engine.client.settings, changeSettings: engine.client.changeSettings });
  await voiceShown("Kokoro", "Heart");
  // Each slice read for itself before: three at launch, four with the sheet open.
  expect(engine.record.gets).toBe(1);

  const settings = await openSettings();
  expect(await within(settings).findByRole("spinbutton", { name: "Steps" })).toHaveProperty("value", "12");
  // The sheet's one more read is the one that measures the disk.
  expect(engine.record.gets).toBe(2);
});

test("a Voice the Engine will not store leaves the pill honest and says why", async () => {
  const { client } = fakeClient({
    models: BOTH_INSTALLED,
    selectVoice: vi.fn(async () => {
      throw new Error("That Voice Model is no longer in the Catalog.");
    }),
  });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");
  await openPopover();

  fireEvent.click(modelRowIn("Qwen3 TTS"));

  await waitFor(() =>
    expect(
      screen.getByText("That Voice Model is no longer in the Catalog."),
    ).toBeTruthy(),
  );
  await voiceShown("Kokoro", "Heart");
});

// A client whose every settings write the Engine applies and whose answer is
// then lost, as when it answers after the client stopped waiting.
const answersLost = (fake: ReturnType<typeof fakeClient>): EngineClient => ({
  ...fake.client,
  changeSettings: async (...args) => {
    await fake.client.changeSettings(...args);
    throw new Error("The Engine did not answer.");
  },
});

test("a Voice the Engine stored but whose answer was lost is shown once the settings are read again", async () => {
  const fake = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(answersLost(fake));
  await voiceShown("Kokoro", "Heart");
  await openPopover();

  fireEvent.click(modelRowIn("Qwen3 TTS"));

  await waitFor(() => expect(screen.getByText("The Engine did not answer.")).toBeTruthy());
  await voiceShown("Qwen3 TTS", "Chelsie");
});

test("a Voice whose answer was lost while reads fail is not narrated with until the settings are read", async () => {
  const fake = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(answersLost(fake));
  await voiceShown("Kokoro", "Heart");
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "A local Narration." },
  });
  await waitFor(() => expect(narrateButton().disabled).toBe(false));

  fake.failReads(true);
  await openPopover();
  fireEvent.click(modelRowIn("Qwen3 TTS"));

  await waitFor(() => expect(narrateButton().disabled).toBe(true));
  expect(screen.getByText("The Engine did not answer.")).toBeTruthy();

  fake.failReads(false);
  await openSettings();
  await closeSettings();
  await voiceShown("Qwen3 TTS", "Chelsie");
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
});

test("a chosen Voice that could not be read is not a licence to narrate with any", async () => {
  const { client } = fakeClient({
    models: ONLY_QWEN_INSTALLED,
    voiceFails: true,
  });
  await renderShell(client);
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "A local Narration." },
  });

  await waitFor(() =>
    expect(screen.getByText("The voice settings table is missing.")).toBeTruthy(),
  );
  expect(narrateButton().disabled).toBe(true);

  await openPopover();
  fireEvent.click(modelRowIn("Qwen3 TTS"));

  await voiceShown("Qwen3 TTS", "Chelsie");
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
  expect(screen.queryByText("The voice settings table is missing.")).toBe(null);
});

test("the chosen Voice auditions under its orb, without a Narration", async () => {
  const play = vi
    .spyOn(window.HTMLMediaElement.prototype, "play")
    .mockResolvedValue(undefined);
  const { client, createNarration } = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");

  fireEvent.click(screen.getByRole("button", { name: "Hear Heart" }));

  await waitFor(() => expect(play).toHaveBeenCalled());
  const element = playedElement(play.mock.instances);
  expect(new URL(element.src).pathname).toBe("/previews/kokoro/82m/af_heart.m4a");
  expect(createNarration).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Stop Heart" })).toBeTruthy();
  play.mockRestore();
});

test("with nothing downloaded the menu marks every model, and offers the Catalog", async () => {
  await emptyDisk();

  await openPopover();

  expect(within(popover()).getAllByRole("button", { name: /^Download / })).toHaveLength(2);
  expect(
    within(popover()).getByRole("button", { name: "Manage voice models…" }),
  ).toBeTruthy();
});

test("choosing a model that is not on disk opens the Catalog instead", async () => {
  await emptyDisk();
  await openPopover();

  fireEvent.click(modelRowIn("Qwen3 TTS"));

  await screen.findByRole("dialog", { name: "Voice models" });
  expect(screen.queryByRole("group", { name: "Voice Models" })).toBe(null);
});

test("the menu's download button starts that model's download in place", async () => {
  const { downloadModel, emitProgress } = await emptyDisk();
  await openPopover();

  const download = within(popover()).getByRole("button", { name: "Download Kokoro" });
  download.focus();
  fireEvent.click(download);

  await waitFor(() => expect(downloadModel).toHaveBeenCalledWith("kokoro:82m"));
  await emitProgress(downloadingKokoro());
  const running = await within(popover()).findByRole("button", {
    name: "Cancel downloading Kokoro",
  });
  // The same button, still focused, so a keyboard reader keeps their place.
  expect(running).toBe(download);
  expect(document.activeElement).toBe(download);
  // One download at a time: the other model's button is inert until it ends.
  const other = within(popover()).getByRole("button", { name: "Download Qwen3 TTS" });
  expect(other.getAttribute("aria-disabled")).toBe("true");
  fireEvent.click(other);
  expect(downloadModel).toHaveBeenCalledTimes(1);
});

test("a download can be cancelled from the menu, and nothing is left running", async () => {
  const { downloadModel } = await emptyDisk();
  await openPopover();
  fireEvent.click(within(popover()).getByRole("button", { name: "Download Kokoro" }));
  fireEvent.click(
    await within(popover()).findByRole("button", { name: "Cancel downloading Kokoro" }),
  );

  const again = await within(popover()).findByRole("button", { name: "Download Kokoro" });
  fireEvent.click(again);
  await waitFor(() => expect(downloadModel).toHaveBeenCalledTimes(2));
});

test("a download started from the menu says why it failed, in the menu", async () => {
  const { finishPull } = await emptyDisk();
  await openPopover();

  fireEvent.click(within(popover()).getByRole("button", { name: "Download Kokoro" }));
  await finishPull(failedKokoro());

  await waitFor(() =>
    expect(within(popover()).getByRole("status").textContent).toBe(
      "Kokoro: The download could not be completed. Trying again picks up where it stopped.",
    ),
  );
});

test("the menu's trash button arms first, then deletes that model", async () => {
  const { client, deleteModel } = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");
  await openPopover();

  fireEvent.click(within(popover()).getByRole("button", { name: "Delete Qwen3 TTS" }));
  expect(deleteModel).not.toHaveBeenCalled();
  fireEvent.click(
    within(popover()).getByRole("button", { name: "Confirm delete Qwen3 TTS" }),
  );

  await waitFor(() => expect(deleteModel).toHaveBeenCalledWith("qwen3-tts:0.6b"));
});

test("an armed trash button is disarmed when the popover closes", async () => {
  const { client } = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");
  await openPopover();

  fireEvent.click(within(popover()).getByRole("button", { name: "Delete Qwen3 TTS" }));
  // A click on nothing focusable outside the popover, which fires no blur.
  fireEvent.pointerDown(document.body);
  await waitFor(() => expect(screen.queryByRole("group", { name: "Voice Models" })).toBe(null));
  await openPopover();

  expect(within(popover()).getByRole("button", { name: "Delete Qwen3 TTS" })).toBeTruthy();
});

test("Escape closes the popover and gives the pill its focus back", async () => {
  const { client } = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");
  const pill = await openPopover().then(() => voicePill());

  fireEvent.keyDown(popover(), { key: "Escape" });

  await waitFor(() =>
    expect(screen.queryByRole("group", { name: "Voice Models" })).toBe(null),
  );
  expect(document.activeElement).toBe(pill);
});

test("a download that finishes after the sheet is closed still reaches the pill", async () => {
  const { serveModels, emitProgress, finishPull } = await emptyDisk();
  await openSheet();
  fireEvent.click(
    within(modelRow("Kokoro")).getByRole("button", { name: /^Download/ }),
  );
  await emitProgress(downloadingKokoro());
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Voice models" })).toBe(null),
  );

  serveModels([BOTH_INSTALLED[0], NOTHING_INSTALLED[1]]);
  await finishPull({ kind: "done" });

  await openPopover();
  await waitFor(() =>
    expect(within(popover()).queryByRole("button", { name: "Download Kokoro" })).toBe(null),
  );
  expect(within(popover()).getByRole("button", { name: "Download Qwen3 TTS" })).toBeTruthy();
});

test("stepping to another Voice stops the one auditioning", async () => {
  const play = vi
    .spyOn(window.HTMLMediaElement.prototype, "play")
    .mockResolvedValue(undefined);
  const pause = vi.spyOn(window.HTMLMediaElement.prototype, "pause");
  const kokoro = must(CATALOG.models[0]);
  const rest = CATALOG.models.slice(1);
  const bella = { id: "af_bella", name: "Bella", language: "en-US", preview: null };
  const catalog = { ...CATALOG, models: [{ ...kokoro, voices: [...kokoro.voices, bella] }, ...rest] };
  const { client } = fakeClient({ catalog });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");
  fireEvent.click(screen.getByRole("button", { name: "Hear Heart" }));
  await waitFor(() => expect(play).toHaveBeenCalled());

  fireEvent.click(screen.getByRole("button", { name: "Next voice" }));

  await waitFor(() => expect(pause).toHaveBeenCalled());
  expect(screen.queryByRole("button", { name: /^Stop / })).toBe(null);
  play.mockRestore();
  pause.mockRestore();
});

test("a Voice with no clip yet has nothing to press under its orb", async () => {
  const { client } = fakeClient({
    models: BOTH_INSTALLED,
    selection: { modelId: "qwen3-tts:0.6b", voiceId: "Chelsie" },
  });
  await renderShell(client);
  await voiceShown("Qwen3 TTS", "Chelsie");

  expect(screen.queryByRole("button", { name: "Hear Chelsie" })).toBe(null);
});

test("a Voice Model deleted in the sheet is marked as gone in the menu", async () => {
  const { client, serveModels } = fakeClient({ models: BOTH_INSTALLED });
  await renderShell(client);
  await voiceShown("Kokoro", "Heart");
  await openSheet();

  const arm = await waitFor(() =>
    within(modelRow("Qwen3 TTS")).getByRole("button", { name: /^Delete/ }),
  );
  fireEvent.click(arm);
  serveModels([BOTH_INSTALLED[0], NOTHING_INSTALLED[1]]);
  fireEvent.click(
    within(modelRow("Qwen3 TTS")).getByRole("button", { name: "Delete?" }),
  );
  await waitFor(() => expect(screen.getByText(/Qwen3 TTS deleted/)).toBeTruthy());
  fireEvent.click(screen.getByRole("button", { name: "Done" }));

  await openPopover();

  expect(within(popover()).getByRole("button", { name: "Download Qwen3 TTS" })).toBeTruthy();
  expect(within(popover()).queryByRole("button", { name: "Download Kokoro" })).toBe(null);
});

const voicePill = () => screen.getByRole("button", { name: /^Voice Model/ });

const openPopover = async () => {
  fireEvent.click(voicePill());
  return await screen.findByRole("group", { name: "Voice Models" });
};

const openSheet = async () => {
  await openPopover();
  fireEvent.click(
    screen.getByRole("button", { name: "Manage voice models…" }),
  );
  await screen.findByRole("dialog", { name: "Voice models" });
};

const modelRow = (name: string) =>
  must(
    within(screen.getByRole("dialog", { name: "Voice models" }))
      .getAllByRole("listitem")
      .find((row) => within(row).queryByText(name) !== null),
  );

test("the Catalog sheet lists every entry, downloaded or not", async () => {
  await emptyDisk();

  await openSheet();

  const kokoro = modelRow("Kokoro");
  expect(within(kokoro).getByText("instant")).toBeTruthy();
  expect(detailLine(kokoro)).toBe(
    "1 voice · 337.0 MB download · 0.5 GB memory · Apache 2.0",
  );
  expect(within(modelRow("Qwen3 TTS")).getByText("expressive")).toBeTruthy();
});

const licenceLink = (row: HTMLElement, name: string) =>
  within(row).getByRole("button", { name });

const detailLine = (row: HTMLElement) =>
  row.querySelector(".model__detail")?.textContent;

test("the licence text is one tap from the detail line, and the sheet stays put", async () => {
  await emptyDisk();
  await openSheet();

  fireEvent.click(licenceLink(modelRow("Kokoro"), "Apache 2.0"));

  const licence = await screen.findByRole("dialog", { name: "Apache 2.0" });
  expect(
    within(licence).getByText(/Apache License Version 2.0, January 2004/),
  ).toBeTruthy();
  expect(screen.getByRole("dialog", { name: "Voice models" })).toBeTruthy();

  fireEvent.click(within(licence).getByRole("button", { name: "Done" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Apache 2.0" })).toBe(null),
  );
});

test("a Voice auditions before its model is downloaded, from the app's own bundle", async () => {
  const play = vi
    .spyOn(window.HTMLMediaElement.prototype, "play")
    .mockResolvedValue(undefined);
  const { client, listModels } = fakeClient();
  await renderShell(client);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());
  await openSheet();
  await waitFor(() => expect(listModels).toHaveBeenCalled());

  fireEvent.click(
    within(modelRow("Kokoro")).getByRole("button", { name: "Hear Heart" }),
  );

  await waitFor(() => expect(play).toHaveBeenCalled());
  const element = playedElement(play.mock.instances);
  expect(new URL(element.src).pathname).toBe("/previews/kokoro/82m/af_heart.m4a");
  expect(
    within(modelRow("Kokoro")).getByRole("button", { name: "Stop Heart" }),
  ).toBeTruthy();
  play.mockRestore();
});

test("a Voice with no preview clip yet offers nothing to press", async () => {
  const { client } = fakeClient();
  await renderShell(client);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());
  await openSheet();

  const row = modelRow("Qwen3 TTS");
  const button = within(row).getByRole<HTMLButtonElement>("button", {
    name: "Hear Chelsie",
  });

  expect(button.disabled).toBe(true);
  expect(within(row).getAllByText("No preview yet").length).toBeGreaterThan(0);
});

test("a download that fails says so on its row while the listing is still being read again", async () => {
  const { emitProgress, finishPull, listModels } = await emptyDisk();
  await openSheet();
  fireEvent.click(within(modelRow("Kokoro")).getByRole("button", { name: "Download · 337.0 MB" }));
  await emitProgress(downloadingKokoro());

  // The re-read after the failure never answers.
  listModels.mockImplementationOnce(() => new Promise(() => {}));
  await finishPull(failedKokoro());

  const row = modelRow("Kokoro");
  expect(
    within(row).getByText(
      "The download could not be completed. Trying again picks up where it stopped.",
    ),
  ).toBeTruthy();
  expect(within(row).queryByRole("progressbar")).toBeNull();
});

test("downloading runs inline: progress, a verify beat, then usable", async () => {
  const { downloadModel, emitProgress, finishPull, serveModels } = await emptyDisk();
  await openSheet();

  fireEvent.click(
    within(modelRow("Kokoro")).getByRole("button", {
      name: "Download · 337.0 MB",
    }),
  );
  expect(downloadModel).toHaveBeenCalledWith("kokoro:82m");

  await emitProgress(downloadingKokoro());
  expect(screen.getByText("Downloading — 120.0 MB of 337.0 MB")).toBeTruthy();
  expect(screen.getByRole("progressbar")).toBeTruthy();

  await emitProgress(downloadingKokoro({ phase: "verifying" }));
  expect(
    screen.getByText("Checking the files match what Readily expects…"),
  ).toBeTruthy();

  serveModels([
    { id: "kokoro:82m", installed: true, diskBytes: KOKORO_BYTES },
    NOTHING_INSTALLED[1],
  ]);
  await finishPull({ kind: "done" });

  await waitFor(() =>
    expect(within(modelRow("Kokoro")).getByText("Downloaded")).toBeTruthy(),
  );
});

test("a download that failed mid-flight retries, and says it resumes", async () => {
  const { downloadModel, finishPull } = await emptyDisk();
  await openSheet();
  fireEvent.click(
    within(modelRow("Kokoro")).getByRole("button", { name: "Download · 337.0 MB" }),
  );

  await finishPull(failedKokoro());

  expect(
    await screen.findByText(
      "The download could not be completed. Trying again picks up where it stopped.",
    ),
  ).toBeTruthy();

  fireEvent.click(
    within(modelRow("Kokoro")).getByRole("button", {
      name: "Download · 337.0 MB",
    }),
  );
  expect(downloadModel).toHaveBeenCalledTimes(2);
  expect(downloadModel).toHaveBeenLastCalledWith("kokoro:82m");
});

test("a second download is not offered while one runs, and cancelling frees the sheet", async () => {
  const { downloadModel, emitProgress } = await emptyDisk();
  await openSheet();
  fireEvent.click(
    within(modelRow("Kokoro")).getByRole("button", { name: /^Download/ }),
  );
  await emitProgress(downloadingKokoro());
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Voice models" })).toBe(null),
  );
  await openSheet();

  expect(
    within(modelRow("Qwen3 TTS")).getByRole<HTMLButtonElement>("button", { name: /^Download/ })
      .disabled,
  ).toBe(true);
  expect(screen.getByText("Downloading — 120.0 MB of 337.0 MB")).toBeTruthy();

  fireEvent.click(within(modelRow("Kokoro")).getByRole("button", { name: "Cancel" }));

  await waitFor(() =>
    expect(
      within(modelRow("Qwen3 TTS")).getByRole<HTMLButtonElement>("button", { name: /^Download/ })
        .disabled,
    ).toBe(false),
  );
  expect(screen.queryByText(/Downloading —/)).toBe(null);
  expect(downloadModel).toHaveBeenCalledTimes(1);
});

test("a delete the Engine refuses says why, and the model stays", async () => {
  const deleteModel = vi.fn<EngineClient["deleteModel"]>(async () => {
    throw new Error("Readily is downloading that Voice Model right now.");
  });
  const { client } = fakeClient({ deleteModel, models: BOTH_INSTALLED });
  await renderShell(client);
  await openSheet();

  fireEvent.click(
    within(modelRow("Qwen3 TTS")).getByRole("button", { name: "Delete" }),
  );
  fireEvent.click(
    within(modelRow("Qwen3 TTS")).getByRole("button", { name: "Delete?" }),
  );

  expect(
    await screen.findByText("Readily is downloading that Voice Model right now."),
  ).toBeTruthy();
  expect(within(modelRow("Qwen3 TTS")).getByText("Downloaded")).toBeTruthy();
});

test("deleting a Voice Model arms first, then says the disk it freed", async () => {
  const { client, deleteModel, serveModels } = fakeClient({
    models: [
      {
        id: "kokoro:82m",
        installed: true,
        diskBytes: KOKORO_BYTES,
      },
      NOTHING_INSTALLED[1],
    ],
  });
  await renderShell(client);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());
  await openSheet();

  const arm = await waitFor(() =>
    within(modelRow("Kokoro")).getByRole("button", {
      name: "Delete",
    }),
  );
  fireEvent.click(arm);
  expect(deleteModel).not.toHaveBeenCalled();

  serveModels(NOTHING_INSTALLED);
  fireEvent.click(
    within(modelRow("Kokoro")).getByRole("button", { name: "Delete?" }),
  );

  await waitFor(() => expect(deleteModel).toHaveBeenCalledWith("kokoro:82m"));
  await waitFor(() =>
    expect(screen.getByText("Kokoro deleted. 337.0 MB freed.")).toBeTruthy(),
  );
  await waitFor(() =>
    expect(within(modelRow("Kokoro")).queryByText("Downloaded")).toBe(null),
  );
});

test("the sheet closes and lets the composer have focus back", async () => {
  const { client } = fakeClient();
  await renderShell(client);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());
  await openSheet();

  fireEvent.click(screen.getByRole("button", { name: "Done" }));

  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Voice models" })).toBe(null),
  );
  expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy();
});

const openSettings = async () => {
  fireEvent.click(screen.getByRole("button", { name: "Settings" }));
  return await screen.findByRole("dialog", { name: "Settings" });
};

const shellWithSettings = async (
  overrides: Parameters<typeof fakeClient>[0] = {},
) => {
  const fake = fakeClient(overrides);
  await renderShell(fake.client);
  await openSettings();
  return fake;
};

const budgetMenu = () => screen.getByLabelText<HTMLSelectElement>("Audio to keep");
const keepMenu = () => screen.getByLabelText<HTMLSelectElement>("Remove audio after");

test("the budget is offered as hours of listening rather than as a number of bytes", async () => {
  await shellWithSettings();

  const labels = [...budgetMenu().options].map((option) => option.textContent);
  // The hours are what the Engine's 24-bit Block files hold: retention.test.ts.
  expect(labels).toContainEqual(expect.stringMatching(/^5\.0 GB · about \d+ hours$/));
  expect(labels).toContainEqual(expect.stringMatching(/^1\.0 GB · about \d+ hours$/));
});

test("the disk Readily is using is split into voice models and narrated audio", async () => {
  await shellWithSettings();

  expect(
    screen.getByText(
      "5.0 GB of models and audio · 2.0 GB of voice models, 3.0 GB of narrated audio",
    ),
  ).toBeTruthy();
});

test("lowering the budget evicts audio, and the number on screen drops", async () => {
  const { setRetention } = await shellWithSettings();

  fireEvent.change(budgetMenu(), { target: { value: String(GIGABYTE) } });

  await waitFor(() =>
    expect(
      screen.getByText(
        "3.0 GB of models and audio · 2.0 GB of voice models, 1.0 GB of narrated audio",
      ),
    ).toBeTruthy(),
  );
  expect(
    screen.getByText("2.0 GB of audio removed. That disk is free now."),
  ).toBeTruthy();
  expect(setRetention).toHaveBeenCalledWith({ audioBudgetBytes: GIGABYTE });
});

test("a keep-audio window is written on its own, and the budget beside it stays", async () => {
  const { setRetention } = await shellWithSettings();

  fireEvent.change(keepMenu(), { target: { value: "30" } });

  await waitFor(() => expect(keepMenu().value).toBe("30"));
  expect(setRetention).toHaveBeenCalledWith({ keepAudioDays: 30 });
  expect(budgetMenu().value).toBe(String(5 * GIGABYTE));
});

test("both retention knobs and the chosen Voice outlive a restart", async () => {
  const fake = await shellWithSettings();

  fireEvent.change(budgetMenu(), { target: { value: String(2 * GIGABYTE) } });
  await waitFor(() => expect(budgetMenu().value).toBe(String(2 * GIGABYTE)));
  fireEvent.change(keepMenu(), { target: { value: "90" } });
  await waitFor(() => expect(keepMenu().value).toBe("90"));
  fireEvent.click(
    within(screen.getByRole("dialog", { name: "Settings" })).getByRole("button", {
      name: "Done",
    }),
  );
  await openPopover();
  fireEvent.click(modelRowIn("Qwen3 TTS"));
  await voiceShown("Qwen3 TTS", "Chelsie");

  cleanup();
  await renderShell(fake.client);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());
  await voiceShown("Qwen3 TTS", "Chelsie");
  await openSettings();

  expect(budgetMenu().value).toBe(String(2 * GIGABYTE));
  expect(keepMenu().value).toBe("90");
});

test("a retention change the Engine refuses leaves the menu showing what is stored", async () => {
  await shellWithSettings({ retentionFails: true });

  fireEvent.change(budgetMenu(), { target: { value: String(GIGABYTE) } });

  await waitFor(() =>
    expect(screen.getByText("Retention could not be saved.")).toBeTruthy(),
  );
  expect(budgetMenu().value).toBe(String(5 * GIGABYTE));
  expect(
    screen.getByText(
      "5.0 GB of models and audio · 2.0 GB of voice models, 3.0 GB of narrated audio",
    ),
  ).toBeTruthy();
});

test("a knob turned while another write is in flight does not carry the old value back", async () => {
  const fake = await shellWithSettings({
    retention: { ...DEFAULT_RETENTION, audioBudgetBytes: GIGABYTE },
    holdRetention: true,
  });

  fireEvent.change(budgetMenu(), { target: { value: String(5 * GIGABYTE) } });
  fireEvent.change(keepMenu(), { target: { value: "30" } });
  await fake.answerRetention();

  await waitFor(() => expect(keepMenu().value).toBe("30"));
  expect(fake.setRetention).toHaveBeenLastCalledWith({ keepAudioDays: 30 });
  expect(budgetMenu().value).toBe(String(5 * GIGABYTE));
  expect(
    screen.getByText(
      "5.0 GB of models and audio · 2.0 GB of voice models, 3.0 GB of narrated audio",
    ),
  ).toBeTruthy();
});

test("a write the Engine refuses sends the sheet back to what the Engine is enforcing", async () => {
  const fake = await shellWithSettings({ retentionFails: true });
  fake.serveRetention({
    audioBudgetBytes: GIGABYTE,
    keepAudioDays: null,
    diskUsage: {
      modelsBytes: DEFAULT_RETENTION.diskUsage.modelsBytes,
      audioBytes: GIGABYTE,
    },
  });

  fireEvent.change(budgetMenu(), { target: { value: String(GIGABYTE) } });

  await waitFor(() =>
    expect(screen.getByText("Retention could not be saved.")).toBeTruthy(),
  );
  await waitFor(() => expect(budgetMenu().value).toBe(String(GIGABYTE)));
  expect(
    screen.getByText(
      "3.0 GB of models and audio · 2.0 GB of voice models, 1.0 GB of narrated audio",
    ),
  ).toBeTruthy();
});

const closeSettings = async () => {
  fireEvent.click(
    within(screen.getByRole("dialog", { name: "Settings" })).getByRole("button", {
      name: "Done",
    }),
  );
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Settings" })).toBe(null),
  );
};

test("a knob turned in a reopened sheet does not undo the write the last one left out", async () => {
  const fake = await shellWithSettings({
    retention: { ...DEFAULT_RETENTION, audioBudgetBytes: GIGABYTE },
    holdRetention: true,
  });

  fireEvent.change(budgetMenu(), { target: { value: String(5 * GIGABYTE) } });
  await closeSettings();
  await openSettings();

  expect(budgetMenu().value).toBe(String(GIGABYTE));
  fireEvent.change(keepMenu(), { target: { value: "30" } });
  await fake.answerRetention();

  await waitFor(() => expect(budgetMenu().value).toBe(String(5 * GIGABYTE)));
  expect(fake.setRetention).toHaveBeenLastCalledWith({ keepAudioDays: 30 });
  expect(keepMenu().value).toBe("30");
  expect(
    screen.getByText(
      "5.0 GB of models and audio · 2.0 GB of voice models, 3.0 GB of narrated audio",
    ),
  ).toBeTruthy();
});

test("a write the Engine never answers does not take Settings down with it", async () => {
  await shellWithSettings({ holdRetention: true });

  fireEvent.change(budgetMenu(), { target: { value: String(GIGABYTE) } });
  await closeSettings();
  await openSettings();

  await waitFor(() => expect(budgetMenu().value).toBe(String(5 * GIGABYTE)));
  expect(
    screen.getByText(
      "5.0 GB of models and audio · 2.0 GB of voice models, 3.0 GB of narrated audio",
    ),
  ).toBeTruthy();
});

test("a sheet left with nothing trustworthy to show gets its knobs back on reopening", async () => {
  const fake = await shellWithSettings({ retentionFails: true });

  fake.failReads(true);
  fireEvent.change(budgetMenu(), { target: { value: String(GIGABYTE) } });

  const sheet = screen.getByRole("dialog", { name: "Settings" });
  await waitFor(() =>
    expect(within(sheet).getByText("Retention could not be read.")).toBeTruthy(),
  );
  expect(screen.queryByLabelText("Audio to keep")).toBe(null);

  fake.failReads(false);
  await closeSettings();
  await openSettings();

  expect(budgetMenu().value).toBe(String(5 * GIGABYTE));
});

test("a disk Settings could not measure while the Engine restarted is measured once it is back", async () => {
  const fake = fakeClient();
  await renderShell(fake.client);
  await voiceShown("Kokoro", "Heart");

  fake.failReads(true);
  const sheet = await openSettings();
  await waitFor(() => expect(within(sheet).getByText("Retention could not be read.")).toBeTruthy());

  fake.failReads(false);
  await fake.restart();

  await waitFor(() => expect(budgetMenu().value).toBe(String(5 * GIGABYTE)));
  expect(
    within(sheet).getByText("5.0 GB of models and audio · 2.0 GB of voice models, 3.0 GB of narrated audio"),
  ).toBeTruthy();
  expect(within(sheet).queryByText("Retention could not be read.")).toBe(null);
});

test("the audio folder is opened by the shell, not by the page", async () => {
  const { openAudioFolder } = await shellWithSettings();

  fireEvent.click(screen.getByRole("button", { name: "Open audio folder" }));

  await waitFor(() => expect(openAudioFolder).toHaveBeenCalledWith());
});

test("the data folder is opened by the shell, not by the page", async () => {
  const { openDataFolder } = await shellWithSettings();

  fireEvent.click(screen.getByRole("button", { name: "Open data folder" }));

  await waitFor(() => expect(openDataFolder).toHaveBeenCalledWith());
});

test("the log file is shown by the shell, not by the page", async () => {
  const { revealLogs } = await shellWithSettings();

  fireEvent.click(screen.getByRole("button", { name: "Show log file" }));

  await waitFor(() => expect(revealLogs).toHaveBeenCalledWith());
});

test("a log that was never written says so rather than doing nothing", async () => {
  // Tauri rejects an `invoke` with the command's `Err` as it was
  // serialised: for `reveal_logs` a plain string, not an `Error`.
  const revealLogs = vi.fn(async () => {
    throw "Readily has not written a log yet.";
  });
  await shellWithSettings({ revealLogs });

  fireEvent.click(screen.getByRole("button", { name: "Show log file" }));

  await waitFor(() =>
    expect(screen.getByText("Readily has not written a log yet.")).toBeTruthy(),
  );
});

test("a data folder that cannot be opened says so rather than doing nothing", async () => {
  const openDataFolder = vi.fn(async () => {
    throw new Error("Readily has not made its data folder yet.");
  });
  await shellWithSettings({ openDataFolder });

  fireEvent.click(screen.getByRole("button", { name: "Open data folder" }));

  await waitFor(() =>
    expect(
      screen.getByText("Readily has not made its data folder yet."),
    ).toBeTruthy(),
  );
});

test("Settings closes without disturbing what the composer was holding", async () => {
  const { client } = fakeClient();
  await renderShell(client);
  await waitFor(() => expect(screen.getByText("Engine ready")).toBeTruthy());
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "The sea was calm." },
  });
  await openSettings();

  fireEvent.click(
    within(screen.getByRole("dialog", { name: "Settings" })).getByRole("button", {
      name: "Done",
    }),
  );

  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Settings" })).toBe(null),
  );
  expect(
    screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Source" }).value,
  ).toBe("The sea was calm.");
});

test("a newer Readily is offered to the reader rather than installed behind them", async () => {
  const fake = fakeClient({
    update: { state: "available", version: "0.2.0", notes: "Faster Narration." },
  });
  await renderShell(fake.client);

  await screen.findByRole("dialog", { name: "Readily 0.2.0 is ready" });
  expect(screen.getByText("Faster Narration.")).toBeTruthy();
  expect(fake.installUpdate).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Install and restart" }));

  await waitFor(() => expect(fake.installUpdate).toHaveBeenCalledWith());
});

test("a reader still waiting on the Engine is asked about the Engine, not a version", async () => {
  const fake = fakeClient({
    connection: { state: "starting", detail: "provisioning", note: null },
    models: NOTHING_INSTALLED,
    holdModels: true,
    update: { state: "available", version: "0.2.0", notes: null },
  });
  render(<App client={fake.client} />);

  await waitFor(() => expect(fake.updateStatus).toHaveBeenCalled());
  // The first-run screen is what is on the glass, and it has no dialog over
  // it: the offer waits for a Readily the reader can actually use.
  expect(screen.getByRole("main", { name: "Setting up Readily" })).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBe(null);
});

test("a reader who says later is not asked again for the rest of the run", async () => {
  const fake = fakeClient({
    update: { state: "available", version: "0.2.0", notes: null },
  });
  await renderShell(fake.client);

  await screen.findByRole("dialog", { name: "Readily 0.2.0 is ready" });
  fireEvent.click(screen.getByRole("button", { name: "Later" }));

  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Readily 0.2.0 is ready" })).toBe(null),
  );
});

// An output and an event stream the test holds: what the click opens, and the
// messages the Engine would send for it.
const narrationBench = () => {
  const output = new FakeOutput();
  const queue: (StreamMessage | Error)[] = [];
  const opened: AbortSignal[] = [];
  const stored: NarrationSummary[] = [];
  const exported = vi.fn(async (_id: string, format: ExportFormat) => `/exports/n.${format}`);
  let wake = () => {};
  const fetchBlock = vi.fn(async () => ({
    samples: new Float32Array(2400),
    sampleRate: 24000,
    speechSeconds: 1.5,
  }));
  const createOutput = vi.fn<(rate: number, log?: (record: PlayerLog) => void) => FakeOutput>(
    () => output,
  );
  const deps: NarrationDeps = {
    createOutput,
    reconnectDelaysMs: [],
    narrations: () => ({
      async *events(_id, signal) {
        opened.push(signal);
        signal.addEventListener("abort", () => wake());
        while (!signal.aborted) {
          const next = queue.shift();
          if (next instanceof Error) throw next;
          if (next) yield next;
          else await new Promise<void>((resolve) => (wake = resolve));
        }
      },
      api: () => ({ fetchBlock, moveCursor: async () => {} }),
      list: async () => [...stored],
      remove: async (id) => {
        stored.splice(0, stored.length, ...stored.filter((entry) => entry.id !== id));
      },
      exportNarration: exported,
    }),
  };
  return {
    stored,
    exported,
    output,
    deps,
    createOutput,
    opened,
    fetchBlock,
    push: (message: StreamMessage | Error) => {
      queue.push(message);
      wake();
    },
  };
};

const word = (start: number, end: number, startSec: number) => ({
  start,
  end,
  startSec,
  endSec: startSec + 0.4,
  measured: true,
});

const SEA_NARRATION = {
  id: "n-1",
  source: "The sea was calm.",
  model: "kokoro:82m",
  voice: "af_heart",
  controls: {},
  createdAt: "2026-01-01T00:00:00Z",
  cursor: { block: 0, offsetSec: 0 },
};

const SEA: StreamMessage = {
  event: "snapshot",
  data: {
    narration: SEA_NARRATION,
    blocks: [
      {
        n: 0,
        start: 0,
        end: 17,
        boundary: "paragraph",
        state: {
          kind: "ready",
          speechSec: 1.5,
          pauseSec: 0.5,
          madeInSec: 0.5,
          words: [word(0, 3, 0), word(4, 7, 0.4), word(8, 11, 0.8), word(12, 16, 1.2)],
        },
      },
      { n: 1, start: 17, end: 17, boundary: "paragraph", state: { kind: "making" } },
    ],
  },
};

const pressNarrate = async (
  client: EngineClient,
  bench: ReturnType<typeof narrationBench>,
  text = "A local Narration.",
) => {
  await renderShell(client, bench.deps);
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: text },
  });
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
  fireEvent.click(narrateButton());
};

test("Narrate opens one output at the model's rate and one player, and the words come from the stream", async () => {
  const bench = narrationBench();
  const { client, createNarration } = fakeClient();

  await pressNarrate(client, bench);

  await waitFor(() => expect(createNarration).toHaveBeenCalledOnce());
  expect(createNarration).toHaveBeenCalledWith(
    "A local Narration.",
    { modelId: "kokoro:82m", voiceId: "af_heart" },
  );
  expect(bench.createOutput).toHaveBeenCalledOnce();
  expect(bench.createOutput).toHaveBeenCalledWith(24000, expect.any(Function));
  expect(bench.output.resumes).toBe(1);

  await act(async () => bench.push(SEA));
  const calm = await screen.findByRole("button", { name: "calm" });
  expect(calm.closest(".opened")).toBeTruthy();
  await waitFor(() => expect(bench.fetchBlock).toHaveBeenCalledWith(0, 1));
});

test("a disk Settings could not measure is said there, and the reader can still narrate", async () => {
  const bench = narrationBench();
  const fake = fakeClient();
  await renderShell(fake.client, bench.deps);
  await voiceShown("Kokoro", "Heart");

  fake.failReads(true);
  const sheet = await openSettings();
  await waitFor(() => expect(within(sheet).getByText("Retention could not be read.")).toBeTruthy());
  await closeSettings();
  expect(engineSaid("Retention could not be read.")).toBe(null);

  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), {
    target: { value: "A local Narration." },
  });
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
  fireEvent.click(narrateButton());
  await waitFor(() =>
    expect(fake.createNarration).toHaveBeenCalledWith("A local Narration.", {
      modelId: "kokoro:82m",
      voiceId: "af_heart",
    }),
  );
});

test("an EPUB given to the Composer reaches the Engine as its Source, paragraph breaks intact", async () => {
  // The real client over a network that records what it is sent, so every
  // hand-off from the opened file to the POST is the shipped code: Composer,
  // App, useNarration and client.
  let posted: unknown;
  const { client: real, ready } = readyClient(async (_url, init) => {
    posted = JSON.parse(typeof init?.body === "string" ? init.body : "");
    return Response.json({ id: "n-1" });
  });
  await ready;
  const bench = narrationBench();
  const { client } = fakeClient({
    createNarration: vi.fn<EngineClient["createNarration"]>((...args) => real.createNarration(...args)),
  });
  await renderShell(client, bench.deps);

  const book = new File([await (await fetch(epub)).arrayBuffer()], "lantern.epub");
  fireEvent.drop(screen.getByRole("textbox", { name: "Source" }), {
    dataTransfer: { types: ["Files"], files: [book], items: [] },
  });
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
  fireEvent.click(narrateButton());

  await waitFor(() => expect(posted).toBeDefined());
  expect(epubSource).toContain("\n\n");
  expect(posted).toMatchObject({ source: epubSource.trimEnd() });
});

test("every Voice Model starts a Narration at its own rate, including one the old path could not play", async () => {
  const bench = narrationBench();
  const kokoro = must(CATALOG.models[0]);
  const rest = CATALOG.models.slice(1);
  const catalog = { ...CATALOG, models: [{ ...kokoro, sampleRate: 22050 }, ...rest] };
  const { client, createNarration } = fakeClient({ catalog });

  await pressNarrate(client, bench);

  await waitFor(() => expect(createNarration).toHaveBeenCalledOnce());
  expect(bench.createOutput).toHaveBeenCalledWith(22050, expect.any(Function));
});

test("Cancel closes the event stream and the output and brings the composer back", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });

  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));

  await waitFor(() => expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy());
  expect(bench.opened).toHaveLength(1);
  expect(bench.opened[0]?.aborted).toBe(true);
  expect(bench.output.closed).toBe(true);
});

test("the readout shows the stream's figures", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  const readout = await within(await openSettings()).findByRole("region", { name: "Diagnostics" });

  await waitFor(() => expect(within(readout).getByText("4.00 seconds audio / second")).toBeTruthy());
  expect(within(readout).getByText("Block 2")).toBeTruthy();
  expect(within(readout).getByText("2 / 0 failed")).toBeTruthy();
});

test("a Narration the Engine refuses shows its sentence and leaves nothing open", async () => {
  const bench = narrationBench();
  const { client } = fakeClient({
    createNarration: vi.fn(async () => {
      throw new Error("Narrating needs a Voice Model you have not downloaded.");
    }),
  });

  await pressNarrate(client, bench);

  await waitFor(() =>
    expect(screen.getByText("Narrating needs a Voice Model you have not downloaded.")).toBeTruthy(),
  );
  expect(bench.output.closed).toBe(true);
  expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy();
});

test("clicking a word seeks the player to it", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));

  fireEvent.click(await screen.findByRole("button", { name: "calm" }));

  await waitFor(() => expect(bench.fetchBlock).toHaveBeenCalledWith(0, 1));
  expect(screen.queryByText(/TypeError/)).toBeNull();
});

test("a stream the Engine drops before the first Block shows its sentence, and Cancel is a way on", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);

  await act(async () => bench.push(new Error("The Engine stopped before the Narration finished.")));

  await waitFor(() =>
    expect(engineSaid("The Engine stopped before the Narration finished. The rest of this Narration was not made.")).toBeTruthy(),
  );
  expect(screen.queryByText("Getting the words ready…")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy());
});

const DONE: StreamMessage = { event: "done", data: {} };

// SEA once the Engine has made the one Block it was making.
const SEA_MADE: StreamMessage = {
  ...SEA,
  data: { ...SEA.data, blocks: SEA.data.blocks.slice(0, 1) },
};

const newNarration = () => fireEvent.click(screen.getByRole("button", { name: "New Narration" }));

test("New Narration while the stream is still making Blocks asks first, and Keep leaves it running", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });

  newNarration();

  expect(screen.getByText("Still generating")).toBeTruthy();
  expect(screen.getByText("Generating “The sea was calm.” is still in progress. Continuing will cancel it.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Keep generating" }));
  expect(screen.queryByText("Still generating")).toBeNull();
  expect(bench.opened[0]?.aborted).toBe(false);
  expect(screen.queryByRole("textbox", { name: "Source" })).toBeNull();
});

test("cancelling at the prompt closes the Narration and brings the composer back", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });

  newNarration();
  fireEvent.click(screen.getByRole("button", { name: "Cancel generation and continue" }));

  await waitFor(() => expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy());
  expect(bench.opened[0]?.aborted).toBe(true);
  expect(bench.output.closed).toBe(true);
  expect(screen.queryByText("Still generating")).toBeNull();
});

test("a paused Narration whose stream is not done is still being generated, so leaving asks", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  fireEvent.click(await screen.findByRole("button", { name: "Pause" }));
  await screen.findByRole("button", { name: "Play" });

  newNarration();

  expect(screen.getByText("Still generating")).toBeTruthy();
  expect(bench.opened[0]?.aborted).toBe(false);
});

test("a Narration whose stream said done is left without a question", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });
  await act(async () => bench.push(DONE));

  newNarration();

  await waitFor(() => expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy());
  expect(screen.queryByText("Still generating")).toBeNull();
});

test("the prompt goes away and the reader moves on when the stream says done", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });
  newNarration();
  expect(screen.getByText("Still generating")).toBeTruthy();

  await act(async () => bench.push(DONE));

  await waitFor(() => expect(screen.queryByText("Still generating")).toBeNull());
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy());
});

test("a dropped stream is not asked about: nothing more is coming to cancel", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });
  await act(async () => bench.push(new Error("The Engine stopped before the Narration finished.")));
  await waitFor(() =>
    expect(engineSaid("The Engine stopped before the Narration finished. The rest of this Narration was not made.")).toBeTruthy(),
  );

  newNarration();

  await waitFor(() => expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy());
  expect(screen.queryByText("Still generating")).toBeNull();
});

test("the prompt names the Narration by its first words, cut between code points", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench, `${"x".repeat(47)}😀 and more words after`);
  const source = `${"x".repeat(47)}😀 and more words after`;
  await act(async () =>
    bench.push({ ...SEA, data: { ...SEA.data, narration: { ...SEA_NARRATION, source } } }),
  );

  newNarration();

  expect(
    screen.getByText(`Generating “${"x".repeat(47)}😀…” is still in progress. Continuing will cancel it.`),
  ).toBeTruthy();
});

test("time to first audio runs from the click to the first Block's start plus the output latency", async () => {
  const bench = narrationBench();
  bench.output.outputLatency = 2;
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  const readout = await within(await openSettings()).findByRole("region", { name: "Diagnostics" });

  await act(async () => bench.push(SEA));

  // The player is "playing" within moments, but nothing is heard before the
  // Block's start at the clock's 0.05 s and the 2 s the output takes to sound it.
  const shown = await within(readout).findByText(/^\d+\.\d\d seconds$/);
  expect(Number.parseFloat(shown.textContent)).toBeGreaterThanOrEqual(2.05);
});

test("a script that watches the page receives the player's records and the output's", async () => {
  const seen: unknown[] = [];
  window.__rd = { log: seen };
  try {
    const bench = narrationBench();
    const { client } = fakeClient();
    await pressNarrate(client, bench);
    await act(async () => bench.push(SEA));
    await waitFor(() => expect(seen).toContainEqual(expect.objectContaining({ k: "player", kind: "scheduled", block: 0 })));

    must(bench.createOutput.mock.calls[0])[1]?.({ kind: "late", at: 1, clock: 2 });
    expect(seen).toContainEqual(expect.objectContaining({ k: "player", kind: "late", at: 1, clock: 2 }));
  } finally {
    delete window.__rd;
  }
});

// One Block made, slowly, and three long ones still to make: the start rule
// holds the player back.
const SLOW: StreamMessage = {
  event: "snapshot",
  data: {
    narration: SEA_NARRATION,
    blocks: [
      {
        n: 0,
        start: 0,
        end: 17,
        boundary: "paragraph",
        state: { kind: "ready", speechSec: 1.5, pauseSec: 0.5, madeInSec: 4, words: [word(0, 3, 0)] },
      },
      ...[1, 2, 3].map((n) => ({
        n,
        start: 17 + (n - 1) * 3000,
        end: 17 + n * 3000,
        boundary: "paragraph" as const,
        state: { kind: "pending" as const },
      })),
    ],
  },
};

test("while the start rule holds playback back the reader sees the seconds ready and the wait, and Play now starts it", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);

  await act(async () => bench.push(SLOW));

  const wait = await screen.findByText(/^2 seconds ready, about \d+ (seconds?|minutes) until it starts\.$/);
  expect(bench.fetchBlock).not.toHaveBeenCalled();
  // The eye gets the figures; the live region only says which wait it is, so a
  // screen reader is not read a new sentence every second.
  expect(wait.getAttribute("aria-hidden")).toBe("true");
  expect(document.querySelector(".player__generation[aria-live]")?.textContent).toBe(
    "Getting the words ready.",
  );
  fireEvent.click(screen.getByRole("button", { name: "Play now" }));
  await waitFor(() => expect(bench.fetchBlock).toHaveBeenCalledWith(0, 1));
});

// A stored Narration as the Engine lists it, opened from History.
const stored = (over: Partial<NarrationSummary> = {}): NarrationSummary => ({
  id: "n-1",
  sourcePreview: "The sea was calm.",
  model: "kokoro:82m",
  voice: "af_heart",
  createdAt: "2026-01-01T00:00:00Z",
  playedAt: null,
  cursor: { block: 0, offsetSec: 0 },
  blockCount: 1,
  readyCount: 1,
  failedCount: 0,
  durationSec: 2,
  ...over,
});

const openStored = async (bench: ReturnType<typeof narrationBench>, ...rows: NarrationSummary[]) => {
  bench.stored.push(...rows);
  await renderShell(fakeClient().client, bench.deps);
  await waitFor(() => expect(historyRows()).toHaveLength(rows.length));
};

test("History is one row per Narration on the new path, with its place, Voice and how much is made", async () => {
  const bench = narrationBench();
  await openStored(
    bench,
    stored({ id: "n-2", sourcePreview: "The newest one.", readyCount: 1, blockCount: 3, durationSec: 0 }),
    stored({ cursor: { block: 2, offsetSec: 1 }, blockCount: 4, readyCount: 4 }),
  );

  expect(historyRows()[0]?.textContent).toMatch(/The newest one\..*1 of 3 parts made/);
  expect(historyRows()[1]?.textContent).toMatch(/The sea was calm\..*Part 3 of 4.*Kokoro · Heart/);
});

test("a History row opens paused where the reader left it, and Play reads from there", async () => {
  const bench = narrationBench();
  await openStored(bench, stored({ cursor: { block: 0, offsetSec: 0.5 } }));

  fireEvent.click(openRow());
  await act(async () => bench.push(SEA));

  expect(await screen.findByRole("button", { name: "Play" })).toBeTruthy();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("The sea was calm.");
  expect(bench.createOutput).toHaveBeenCalledWith(24000, expect.any(Function));
  expect(bench.output.scheduled).toHaveLength(0);

  fireEvent.click(screen.getByRole("button", { name: "Play" }));
  await waitFor(() => expect(bench.fetchBlock).toHaveBeenCalledWith(0, 1));
  await waitFor(() => expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy());
});

test("a reopened History row shows the saved place on the clock and the scrubber, not 0:00", async () => {
  const bench = narrationBench();
  // Left at the start of Block 1, whose first word begins 0.4 s in: no word
  // is lit there, so the clock has only the saved place to go by.
  const left = { block: 1, offsetSec: 0 };
  await openStored(bench, stored({ cursor: left, blockCount: 2 }));
  const ready = (n: number, start: number, end: number): BlockInfo => ({
    n,
    start,
    end,
    boundary: "paragraph",
    state: {
      kind: "ready",
      speechSec: 1.5,
      pauseSec: 0.5,
      madeInSec: 0.5,
      words: [word(0, 3, 0.4)],
    },
  });

  fireEvent.click(openRow());
  await act(async () =>
    bench.push({
      event: "snapshot",
      data: {
        narration: { ...SEA_NARRATION, cursor: left },
        blocks: [ready(0, 0, 17), ready(1, 17, 34)],
      },
    }),
  );
  await screen.findByRole("button", { name: "Play" });

  expect(document.querySelector(".player__clock")?.textContent).toBe("0:02 of 0:04");
  expect(document.querySelector<HTMLInputElement>(".player__scrubber")?.value).toBe("2");
});

test("the History row on screen is the one that says so, and a second press on it does nothing", async () => {
  const bench = narrationBench();
  await openStored(bench, stored({ id: "n-2" }), stored());

  fireEvent.click(openRow(0));
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "Play" });
  await waitFor(() => expect(openRow(0).getAttribute("aria-current")).toBe("true"));
  expect(openRow(1).getAttribute("aria-current")).toBe(null);

  fireEvent.click(openRow(0));
  expect(bench.createOutput).toHaveBeenCalledTimes(1);
});

test("Opening a document while another is read asks", async () => {
  const bench = narrationBench();
  await openStored(bench, stored({ id: "n-2", sourcePreview: "Second one." }));
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), { target: { value: "A local Narration." } });
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
  fireEvent.click(narrateButton());
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });

  fireEvent.click(openRow());

  expect(screen.getByText("Still generating")).toBeTruthy();
  expect(bench.createOutput).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Cancel generation and continue" }));
  await waitFor(() => expect(bench.createOutput).toHaveBeenCalledTimes(2));
  expect(bench.opened[0]?.aborted).toBe(true);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Second one.");
});

test("deleting a History row takes a second press, removes it from the Engine and says nothing", async () => {
  const bench = narrationBench();
  await openStored(bench, stored());

  fireEvent.click(screen.getByRole("button", { name: "Delete The sea was calm." }));
  expect(bench.stored).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Delete The sea was calm. permanently" }));

  await waitFor(() => expect(bench.stored).toHaveLength(0));
  await waitFor(() => expect(historyRows()).toHaveLength(0));
});

const exportButton = () => screen.getByRole<HTMLButtonElement>("button", { name: "Export" });

// A Narration the Engine has made every part of and said is done.
const finishedNarration = async (bench: ReturnType<typeof narrationBench>) => {
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA_MADE));
  await act(async () => bench.push(DONE));
  await waitFor(() => expect(exportButton().disabled).toBe(false));
};

test("Export waits for every part, and for the stream to say done", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });
  expect(exportButton().disabled).toBe(true);

  // Every Block made, but the Engine has not said the Narration is whole.
  await act(async () => bench.push(SEA_MADE));
  await waitFor(() => expect(bench.fetchBlock).toHaveBeenCalled());
  expect(exportButton().disabled).toBe(true);

  await act(async () => bench.push(DONE));
  await waitFor(() => expect(exportButton().disabled).toBe(false));
});

test("where the Engine can only write WAV, Export is one button that writes it", async () => {
  const bench = narrationBench();
  await finishedNarration(bench);

  fireEvent.click(exportButton());

  await waitFor(() => expect(bench.exported).toHaveBeenCalledWith("n-1", "wav"));
  expect(await screen.findByText("Saved to /exports/n.wav")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "M4A" })).toBeNull();
});

test("on a Mac Export offers M4A and WAV, and saves the one picked", async () => {
  const agent = vi
    .spyOn(navigator, "userAgent", "get")
    .mockReturnValue("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)");
  try {
    const bench = narrationBench();
    await finishedNarration(bench);
    fireEvent.click(exportButton());
    fireEvent.click(screen.getByRole("button", { name: "M4A" }));

    await waitFor(() => expect(bench.exported).toHaveBeenCalledWith("n-1", "m4a"));
    expect(await screen.findByText("Saved to /exports/n.m4a")).toBeTruthy();
    fireEvent.click(exportButton());
    fireEvent.click(screen.getByRole("button", { name: "WAV" }));
    await waitFor(() => expect(bench.exported).toHaveBeenCalledWith("n-1", "wav"));
  } finally {
    agent.mockRestore();
  }
});

test("an Export's answer for a Narration the reader has left is not shown on the next one", async () => {
  const bench = narrationBench();
  bench.stored.push(stored({ id: "n-2", sourcePreview: "Second one." }));
  let answer: (path: string) => void = () => {};
  bench.exported.mockImplementationOnce(() => new Promise<string>((resolve) => (answer = resolve)));
  await finishedNarration(bench);
  fireEvent.click(exportButton());
  await waitFor(() => expect(bench.exported).toHaveBeenCalled());

  fireEvent.click(openRow());
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "Play" });
  await act(async () => answer("/exports/late.wav"));

  expect(screen.queryByText("Saved to /exports/late.wav")).toBeNull();
});

test("the Engine's refusal of an early Export is shown in its own words", async () => {
  const bench = narrationBench();
  bench.exported.mockRejectedValueOnce(new Error("Every part of this Narration must be made before it can be exported."));
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA_MADE));
  await act(async () => bench.push(DONE));
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>("button", { name: "Export" }).disabled).toBe(false));

  fireEvent.click(exportButton());

  expect(await screen.findByText("Every part of this Narration must be made before it can be exported.")).toBeTruthy();
});

test("a dropped stream is asked for again, and the Narration carries on when it answers", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await renderShell(client, { ...bench.deps, reconnectDelaysMs: [0] });
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), { target: { value: "A local Narration." } });
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
  fireEvent.click(narrateButton());
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });

  await act(async () => bench.push(new Error("The stream dropped.")));
  await act(async () => bench.push(SEA));

  await waitFor(() => expect(bench.opened).toHaveLength(2));
  expect(screen.queryByText(/was not made/)).toBeNull();
});

test("a Narration whose stream will not come back says plainly that making it stopped", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });

  await act(async () => bench.push(new Error("The Engine stopped.")));

  expect((await screen.findAllByText("The Engine stopped. The rest of this Narration was not made.")).length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: "Play now" })).toBeNull();
});

test("the reader's speed is restored from the Engine and saved when changed", async () => {
  const bench = narrationBench();
  const { client, setSpeed } = fakeClient({ speed: 1.5 });
  await pressNarrate(client, bench);
  await act(async () => bench.push(SEA));

  const select = await screen.findByRole<HTMLSelectElement>("combobox", { name: "Playback speed" });
  expect(select.value).toBe("1.5");

  fireEvent.change(select, { target: { value: "2" } });

  await waitFor(() => expect(setSpeed).toHaveBeenCalledWith(2));
  expect(select.value).toBe("2");
});

test("a dropped stream is asked for again each time it drops, not for a total of three", async () => {
  const bench = narrationBench();
  const { client } = fakeClient();
  await renderShell(client, { ...bench.deps, reconnectDelaysMs: [0] });
  fireEvent.change(screen.getByRole("textbox", { name: "Source" }), { target: { value: "A local Narration." } });
  await waitFor(() => expect(narrateButton().disabled).toBe(false));
  fireEvent.click(narrateButton());
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "calm" });

  await act(async () => bench.push(new Error("The stream dropped.")));
  await act(async () => bench.push(SEA));
  await waitFor(() => expect(bench.opened).toHaveLength(2));
  await act(async () => bench.push(new Error("The stream dropped again.")));
  await act(async () => bench.push(SEA));

  await waitFor(() => expect(bench.opened).toHaveLength(3));
  expect(screen.queryByText(/was not made/)).toBeNull();
});

test("moving between History rows, or to a new Narration, asks nothing of a row that was only opened", async () => {
  const bench = narrationBench();
  await openStored(bench, stored({ id: "n-2", sourcePreview: "Second one." }), stored());
  fireEvent.click(openRow(1));
  await act(async () => bench.push(SEA));
  await screen.findByRole("button", { name: "Play" });

  fireEvent.click(openRow(0));

  expect(screen.queryByText("Still generating")).toBeNull();
  await waitFor(() => expect(bench.createOutput).toHaveBeenCalledTimes(2));
  expect(bench.opened[0]?.aborted).toBe(true);
  await screen.findByRole("button", { name: "Play" });

  newNarration();

  expect(screen.queryByText("Still generating")).toBeNull();
  await waitFor(() => expect(screen.getByRole("textbox", { name: "Source" })).toBeTruthy());
});

test("a row the reader pressed Play on, and paused, is still being made, so leaving asks", async () => {
  const bench = narrationBench();
  await openStored(bench, stored());
  fireEvent.click(openRow());
  await act(async () => bench.push(SEA));
  fireEvent.click(await screen.findByRole("button", { name: "Play" }));
  fireEvent.click(await screen.findByRole("button", { name: "Pause" }));
  await screen.findByRole("button", { name: "Play" });

  newNarration();

  expect(screen.getByText("Still generating")).toBeTruthy();
});

test("a row whose Voice Model has left the Catalog says so instead of doing nothing", async () => {
  const bench = narrationBench();
  await openStored(bench, stored({ model: "retired:1" }));

  fireEvent.click(openRow());

  expect(await screen.findByText(/no longer in Readily's Catalog/)).toBeTruthy();
  expect(bench.createOutput).not.toHaveBeenCalled();
});

test("opening a History row stops the Voice it was auditioning", async () => {
  const play = vi.spyOn(window.HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  const pause = vi.spyOn(window.HTMLMediaElement.prototype, "pause");
  try {
    const bench = narrationBench();
    bench.stored.push(stored());
    const { client } = fakeClient({ models: BOTH_INSTALLED });
    await renderShell(client, bench.deps);
    await voiceShown("Kokoro", "Heart");
    await waitFor(() => expect(historyRows()).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Hear Heart" }));
    await waitFor(() => expect(play).toHaveBeenCalled());

    fireEvent.click(openRow());

    await waitFor(() => expect(pause).toHaveBeenCalled());
  } finally {
    play.mockRestore();
    pause.mockRestore();
  }
});

test("History's rows are what make its scroll region reachable from the keyboard", async () => {
  // The container has no `tabindex`: a scrollable region whose children are
  // focusable is already keyboard-scrollable.
  const bench = narrationBench();
  await openStored(bench, stored());

  const row = openRow();
  row.focus();

  expect(document.activeElement).toBe(row);
  expect(historyList().getAttribute("tabindex")).toBe(null);
});

test("the player's notice is one region the reader's software is already watching", async () => {
  const bench = narrationBench();
  await finishedNarration(bench);
  const region = () => document.querySelector(".player__notice");
  const before = region();
  expect(before?.textContent).toBe("");

  fireEvent.click(exportButton());

  await waitFor(() => expect(before?.textContent).toBe("Saved to /exports/n.wav"));
  expect(region()).toBe(before);
  expect(before?.getAttribute("aria-live")).toBe("polite");
});

test("the title bar names the Narration after its Source's first words, and stops at six", async () => {
  const long = "Hi everyone, thanks for your interest in the accelerator. Our first meeting is Wednesday.";
  const bench = narrationBench();
  await openStored(bench, stored({ sourcePreview: long }));
  fireEvent.click(openRow());

  expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("Hi everyone, thanks for your interest…");
});

test("the sidebar folds away and comes back from the title bar, keeping the focus and the way to a new Narration", async () => {
  const bench = narrationBench();
  await openStored(bench, stored());
  const titleBar = () => within(must(document.querySelector<HTMLElement>(".main__bar") ?? undefined));
  expect(titleBar().queryByRole("button", { name: "New Narration" })).toBe(null);

  fireEvent.click(screen.getByRole("button", { name: "Hide sidebar" }));
  expect(screen.queryByRole("complementary", { name: "Sidebar" })).toBe(null);
  const show = screen.getByRole("button", { name: "Show sidebar" });
  expect(show.getAttribute("aria-expanded")).toBe("false");
  expect(document.activeElement).toBe(show);
  expect(titleBar().getByRole("button", { name: "New Narration" })).toBeTruthy();

  fireEvent.click(show);
  expect(screen.getByRole("complementary", { name: "Sidebar" })).toBeTruthy();
  const hide = screen.getByRole("button", { name: "Hide sidebar" });
  expect(hide.getAttribute("aria-expanded")).toBe("true");
  expect(document.activeElement).toBe(hide);
  expect(screen.queryByRole("button", { name: "Show sidebar" })).toBe(null);
});
