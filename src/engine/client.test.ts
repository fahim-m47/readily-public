import { expect, test, vi } from "vitest";
import { createEngineClient } from "./client";
import { CONFIG, readyClient } from "./client.testing";
import { must } from "../player/harness.testing";
import type { Connection, EngineClient } from "./types";

// The JSON a request carried as its body.
const sentBody = (init: RequestInit | undefined): unknown =>
  JSON.parse(typeof init?.body === "string" ? init.body : "");

const streamResponse = (...chunks: string[]) =>
  new Response(
    new ReadableStream({
      start(controller) {
        const encoder = new TextEncoder();
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    }),
    { status: 200, headers: { "content-type": "text/event-stream" } },
  );

test("watch walks through supervisor startup to ready and never fetches", async () => {
  const statuses = [{ state: "starting", attempt: 1 }, { state: "ready", port: 51234 }];
  const invoke = vi.fn(async (command: string) => {
    if (command === "engine_status") return statuses.shift();
    if (command === "engine_config") return CONFIG;
    throw new Error(`unexpected command ${command}`);
  });
  const fetcher = vi.fn();
  const controller = new AbortController();
  const connections: string[] = [];
  const client = createEngineClient({ invoke, fetch: fetcher, delay: async () => {} });

  await client.watch(
    {
      onConnection: (connection) => {
        connections.push(connection.state);
        if (connection.state === "ready") controller.abort();
      },
    },
    controller.signal,
  );

  expect(connections).toEqual(["starting", "ready"]);
  expect(client.endpoint()).toEqual(CONFIG);
  expect(fetcher).not.toHaveBeenCalled();
});

test("a ready Engine is announced once however often the supervisor is asked", async () => {
  let polls = 0;
  const controller = new AbortController();
  const client = createEngineClient({
    invoke: async (command) => {
      if (command === "engine_status") polls += 1;
      return command === "engine_status" ? { state: "ready", port: 51234 } : CONFIG;
    },
    delay: async () => {
      if (polls === 4) controller.abort();
    },
  });
  const seen: Connection[] = [];

  await client.watch({ onConnection: (c) => seen.push(c) }, controller.signal);

  expect(polls).toBe(4);
  expect(seen).toEqual([{ state: "ready" }]);
});

test("an Engine that dies after it was ready is reported failed, and ready again once back", async () => {
  const answers = [
    { state: "ready", port: 51234 },
    { state: "restarting", attempt: 1, retryInMs: 500 },
    { state: "ready", port: 51235 },
  ];
  const controller = new AbortController();
  const client = createEngineClient({
    invoke: async (command) => {
      if (command === "engine_status") return answers.shift();
      return { port: 51235, token: "next" };
    },
    delay: async () => {
      if (answers.length === 0) controller.abort();
    },
  });
  const seen: Connection[] = [];

  await client.watch({ onConnection: (c) => seen.push(c) }, controller.signal);

  expect(seen).toEqual([
    { state: "ready" },
    { state: "starting", detail: "restarting" },
    { state: "ready" },
  ]);
  expect(client.endpoint()).toEqual({ port: 51235, token: "next" });
});

test("an Engine restarted onto a new port is announced ready again", async () => {
  const configs = [CONFIG, { port: 60000, token: "other" }];
  const controller = new AbortController();
  const client = createEngineClient({
    invoke: async (command) =>
      command === "engine_status" ? { state: "ready", port: 1 } : configs.shift(),
    delay: async () => {
      if (configs.length === 0) controller.abort();
    },
  });
  const seen: Connection[] = [];

  await client.watch({ onConnection: (c) => seen.push(c) }, controller.signal);

  expect(seen).toEqual([{ state: "ready" }, { state: "ready" }]);
});

test("a supervisor that cannot be asked is a failed Engine, not a silent one", async () => {
  const controller = new AbortController();
  const client = createEngineClient({
    invoke: async () => {
      throw new Error("The supervisor is gone.");
    },
    delay: async () => {},
  });
  const seen: Connection[] = [];

  await client.watch(
    {
      onConnection: (connection) => {
        seen.push(connection);
        controller.abort();
      },
    },
    controller.signal,
  );

  expect(seen).toEqual([{ state: "failed", message: "The supervisor is gone." }]);
});

const SETTINGS = {
  version: 1,
  revision: "r1",
  modelId: "qwen3-tts:0.6b",
  voiceId: "Chelsie",
  speed: 1.5,
  audioBudgetBytes: 1024,
  keepAudioDays: null,
  diskUsage: null,
  overrides: { "supertonic:66m": { M1: { steps: 12 } } },
};

test("the settings are one read, measured only when asked, and a reply that is not settings is refused", async () => {
  const replies = [SETTINGS, { ...SETTINGS, diskUsage: { modelsBytes: 1, audioBytes: 2 } }, { ...SETTINGS, speed: "fast" }];
  const { client, fetcher, ready } = readyClient(async () => Response.json(replies.shift()));
  await ready;

  await expect(client.settings()).resolves.toEqual(SETTINGS);
  expect(fetcher.mock.calls[0]?.[0]).toBe("http://127.0.0.1:51234/settings");
  expect(fetcher.mock.calls[0]?.[1]).toMatchObject({
    method: "GET",
    headers: { Authorization: "Bearer secret-token" },
  });
  await expect(client.settings(true)).resolves.toMatchObject({ diskUsage: { modelsBytes: 1, audioBytes: 2 } });
  expect(fetcher.mock.calls[1]?.[0]).toBe("http://127.0.0.1:51234/settings?diskUsage=true");
  await expect(client.settings()).rejects.toThrow("settings this app cannot read");
});

test("a change is sent as written, and the Engine's answer is what stuck", async () => {
  const { client, fetcher, ready } = readyClient(async () =>
    Response.json({ ...SETTINGS, evictedBytes: 0 }),
  );
  await ready;

  await expect(client.changeSettings({ modelId: "qwen3-tts", voiceId: "Chelsie" }, "r1")).resolves.toMatchObject({
    modelId: "qwen3-tts:0.6b",
  });
  const [url, request] = must(fetcher.mock.calls[0]);
  expect(url).toBe("http://127.0.0.1:51234/settings");
  expect(request?.method).toBe("PATCH");
  expect(sentBody(request)).toEqual({ modelId: "qwen3-tts", voiceId: "Chelsie", revision: "r1" });

  await client.changeSettings({ keepAudioDays: 30 }, "r1", true);
  expect(fetcher.mock.calls[1]?.[0]).toBe("http://127.0.0.1:51234/settings?diskUsage=true");
});

test("a change built on settings the Engine has since replaced comes back stale, and any other refusal throws", async () => {
  const refusals = [
    { status: 409, error: { version: 1, code: "settings_changed", message: "The settings changed." } },
    { status: 422, error: { version: 1, code: "invalid_control", message: "Steps go up to 32." } },
  ];
  const { client, ready } = readyClient(async () => {
    const { status, error } = must(refusals.shift());
    return Response.json({ error }, { status });
  });
  await ready;

  await expect(client.changeSettings({ speed: 2 }, "r0")).resolves.toBe("stale");
  await expect(client.changeSettings({ speed: 2 }, "r0")).rejects.toThrow("Steps go up to 32.");
});

test("a change answered with something that is not settings is refused", async () => {
  const { client, ready } = readyClient(async () => Response.json({ ...SETTINGS, overrides: [] }));
  await ready;

  await expect(client.changeSettings({ speed: 2 }, "r1")).rejects.toThrow("settings this app cannot read");
});

test.each([
  ["a Narration", (client: EngineClient) => client.createNarration("x", { modelId: "kokoro:82m", voiceId: "af_heart" })],
  ["the settings", (client: EngineClient) => client.settings()],
  ["the measured settings", (client: EngineClient) => client.settings(true)],
  ["a settings change", (client: EngineClient) => client.changeSettings({ speed: 2 }, "r1")],
])("a request for %s the Engine never answers fails with a sentence, not a hang", async (_, ask) => {
  const { client, ready } = readyClient(async (_input, init) => {
    await new Promise<never>((_, reject) => {
      init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
    });
    throw new Error("unreachable");
  });
  await ready;

  vi.useFakeTimers();
  try {
    const asked = expect(ask(client)).rejects.toThrow("The Engine did not answer.");
    await vi.advanceTimersByTimeAsync(10_000);
    await asked;
  } finally {
    vi.useRealTimers();
  }
});

test("versioned Engine errors become useful client errors", async () => {
  const { client, ready } = readyClient(async () =>
    Response.json(
      { error: { version: 1, code: "invalid_request", message: "The request body does not match the v1 contract." } },
      { status: 422 },
    ),
  );
  await ready;

  await expect(
    client.createNarration("bad", { modelId: "kokoro:82m", voiceId: "af_heart" }),
  ).rejects.toThrow("The request body does not match the v1 contract.");
});

test("a Narration is started with the Voice the reader chose", async () => {
  const { client, fetcher, ready } = readyClient(async () =>
    Response.json({ id: "n-1" }, { status: 202 }),
  );
  await ready;

  await expect(
    client.createNarration("Read this one aloud.", { modelId: "qwen3-tts:0.6b", voiceId: "Chelsie" }),
  ).resolves.toBe("n-1");

  const [url, request] = must(fetcher.mock.calls[0]);
  expect(url).toBe("http://127.0.0.1:51234/narrations");
  expect(request?.headers).toEqual({
    Authorization: "Bearer secret-token",
    "Content-Type": "application/json",
  });
  expect(sentBody(request)).toEqual({
    source: "Read this one aloud.",
    model: "qwen3-tts:0.6b",
    voice: "Chelsie",
  });
});

test("the watch loop's delays leave no abort listeners behind", async () => {
  vi.useFakeTimers();
  try {
    const controller = new AbortController();
    const added = vi.spyOn(controller.signal, "addEventListener");
    const removed = vi.spyOn(controller.signal, "removeEventListener");
    const client = createEngineClient({
      invoke: async () => ({ state: "starting", attempt: 1 }),
      fetch: async () => {
        throw new Error("a provisioning Engine is never fetched");
      },
    });

    const watching = client.watch({}, controller.signal);
    for (let tick = 0; tick < 5; tick += 1) {
      await vi.advanceTimersByTimeAsync(250);
    }
    controller.abort();
    await watching;

    expect(added.mock.calls.length).toBeGreaterThanOrEqual(5);
    expect(removed.mock.calls.length).toBe(added.mock.calls.length);
  } finally {
    vi.useRealTimers();
  }
});

test("a link's page comes back as the Engine's bytes and Content-Type, untouched", async () => {
  const bytes = Uint8Array.from([0x43, 0x61, 0x66, 0xe9]);
  const { client, fetcher, ready } = readyClient(
    async () => new Response(bytes, { headers: { "Content-Type": "text/plain; charset=windows-1252" } }),
  );
  await ready;

  expect(await client.fetchPage("https://example.com/story")).toEqual({
    bytes,
    contentType: "text/plain; charset=windows-1252",
  });
  const [url, init] = must(fetcher.mock.calls[0]);
  expect(url).toBe("http://127.0.0.1:51234/v1/sources/fetch");
  expect(sentBody(init)).toEqual({ url: "https://example.com/story" });
});

test("a link the Engine refuses fails with the Engine's own sentence", async () => {
  const { client, ready } = readyClient(async () =>
    Response.json(
      { error: { version: 1, code: "link_refused", message: "Only public https pages can be read." } },
      { status: 422 },
    ),
  );
  await ready;

  await expect(client.fetchPage("http://192.168.1.1")).rejects.toThrow("Only public https pages can be read.");
});

test("the supervisor's pre-ready states arrive as three distinguishable waits", async () => {
  const statuses = [
    { state: "provisioning", note: null },
    { state: "starting", attempt: 1 },
    { state: "restarting", attempt: 2, retryInMs: 1000 },
    { state: "failed", reason: "The Engine would not start." },
  ];
  const client = createEngineClient({
    invoke: async () => statuses.shift(),
    fetch: async () => {
      throw new Error("a pre-ready Engine is never fetched");
    },
    delay: async () => {},
  });
  const seen: Connection[] = [];
  const controller = new AbortController();

  await client.watch(
    {
      onConnection: (connection) => {
        seen.push(connection);
        // The loop no longer ends on a failure, so the test is what stops it.
        if (connection.state === "failed") controller.abort();
      },
    },
    controller.signal,
  );

  expect(seen).toEqual([
    { state: "starting", detail: "provisioning", note: null },
    { state: "starting", detail: "launching" },
    { state: "starting", detail: "restarting" },
    { state: "failed", message: "The Engine would not start." },
  ]);
});

test("a failed Engine keeps being watched, so a retry is noticed", async () => {
  const statuses = [
    { state: "failed", reason: "The Engine would not start." },
    { state: "failed", reason: "The Engine would not start." },
    { state: "provisioning", note: null },
    { state: "starting", attempt: 1 },
  ];
  const client = createEngineClient({
    invoke: async () => statuses.shift(),
    fetch: async () => {
      throw new Error("a pre-ready Engine is never fetched");
    },
    delay: async () => {},
  });
  const seen: Connection[] = [];
  const controller = new AbortController();

  await client.watch(
    {
      onConnection: (connection) => {
        seen.push(connection);
        if (connection.state === "starting" && connection.detail === "launching") {
          controller.abort();
        }
      },
    },
    controller.signal,
  );

  expect(seen).toEqual([
    { state: "failed", message: "The Engine would not start." },
    { state: "starting", detail: "provisioning", note: null },
    { state: "starting", detail: "launching" },
  ]);
});

test("asking for a retry is one invoke and nothing else", async () => {
  const invoke = vi.fn(async () => null);
  const client = createEngineClient({ invoke });

  await client.retryEngine();

  expect(invoke).toHaveBeenCalledWith("engine_retry");
});

const json = (body: object, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

test("a Catalog reply the shell cannot read is refused, not half-rendered", async () => {
  const { client, ready } = readyClient(async () => json({}));
  await ready;

  await expect(client.models()).rejects.toThrow(
    "The Engine sent a Catalog this app cannot read.",
  );
});

test("a Catalog from an Engine that predates licence terms is refused the same way", async () => {
  const { client, ready } = readyClient(async () =>
    json({
      version: 1,
      defaultModelId: "kokoro:82m",
      models: [{ id: "kokoro:82m", name: "Kokoro", license: "Apache-2.0" }],
    }),
  );
  await ready;

  await expect(client.models()).rejects.toThrow(
    "The Engine sent a Catalog this app cannot read.",
  );
});

const licenseTerms = {
  id: "Apache-2.0",
  name: "Apache 2.0",
  bindsReader: false,
  credit: null,
  attribution: {
    creator: "Acme Audio",
    copyrightNotice: "Copyright 2026 Acme Audio",
    source: "https://huggingface.co/x",
    warrantyNotice: "No warranties are given.",
    modified: false,
  },
  text: "Apache License…",
};

const A_VOICE = {
  id: "af_heart",
  name: "Heart",
  language: "en-US",
  preview: null,
};

// A whole `GET /models` reply with one entry; `entry` replaces fields of it.
const listing = (entry: Record<string, unknown>) =>
  json({
    defaultModelId: "kokoro:82m",
    defaultFastModelId: null,
    models: [
      {
        id: "kokoro:82m",
        name: "Kokoro",
        tier: "instant",
        licenseTerms,
        referenceLicenses: [],
        parameters: {},
        presets: {},
        ramClassGb: 1,
        sampleRate: 24000,
        runsHere: true,
        defaultVoiceId: "af_heart",
        voices: [A_VOICE],
        state: { kind: "available", bytes: 1 },
        ...entry,
      },
    ],
  });

const catalogUnder = (terms: unknown) => listing({ licenseTerms: terms });

test.each([
  ["no presets", { presets: undefined }],
  ["presets that are not dial values", { presets: { steps: [8] } }],
  ["a Voice without a language", { voices: [{ ...A_VOICE, language: undefined }] }],
  ["a Voice whose preview is not a path", { voices: [{ ...A_VOICE, preview: 1 }] }],
  ["no name", { name: undefined }],
  ["a tier this build does not draw", { tier: "fast" }],
  ["no default Voice", { defaultVoiceId: undefined }],
  ["no word on whether it runs here", { runsHere: undefined }],
  ["no sample rate", { sampleRate: undefined }],
  ["no memory class", { ramClassGb: undefined }],
])("a Catalog entry with %s is refused", async (_, entry) => {
  const { client, ready } = readyClient(async () => listing(entry));
  await ready;

  await expect(client.models()).rejects.toThrow(
    "The Engine sent a Catalog this app cannot read.",
  );
});

test.each([
  ["no text", { ...licenseTerms, text: undefined }],
  ["a bindsReader that is not a boolean", { ...licenseTerms, bindsReader: "yes" }],
  ["a credit that is neither a line nor null", { ...licenseTerms, credit: 1 }],
  ["no attribution", { ...licenseTerms, attribution: undefined }],
  [
    "an attribution missing its source",
    {
      ...licenseTerms,
      attribution: {
        creator: "Acme Audio",
        copyrightNotice: "Copyright 2026 Acme Audio",
        warrantyNotice: "No warranties are given.",
        modified: false,
      },
    },
  ],
])("a Catalog whose licence terms have %s is refused the same way", async (_, terms) => {
  const { client, ready } = readyClient(async () => catalogUnder(terms));
  await ready;

  await expect(client.models()).rejects.toThrow(
    "The Engine sent a Catalog this app cannot read.",
  );
});

const REFERENCE_LICENSE = {
  id: "CC-BY-4.0",
  name: "Creative Commons Attribution 4.0",
  text: "Creative Commons Attribution 4.0 International Public License",
  warrantyNotice: "Section 5 – Disclaimer of Warranties and Limitation of Liability.",
  clips: [
    {
      voice: "Avery",
      creator: "CSTR, University of Edinburgh",
      copyrightNotice: "Copyright 2019 University of Edinburgh",
      source: "https://datashare.ed.ac.uk/handle/10283/3443",
      modified: true,
    },
  ],
};

const catalogWithClips = (referenceLicenses: unknown) => listing({ referenceLicenses });

test.each([
  ["not a list", {}],
  ["a block without text", [{ ...REFERENCE_LICENSE, text: undefined }]],
  ["a block without clips", [{ ...REFERENCE_LICENSE, clips: undefined }]],
  [
    "a clip missing its source",
    [{ ...REFERENCE_LICENSE, clips: [{ ...REFERENCE_LICENSE.clips[0], source: undefined }] }],
  ],
  [
    "a clip whose modified flag is not a boolean",
    [{ ...REFERENCE_LICENSE, clips: [{ ...REFERENCE_LICENSE.clips[0], modified: "yes" }] }],
  ],
])("a Catalog whose clip credits are %s is refused", async (_, referenceLicenses) => {
  const { client, ready } = readyClient(async () => catalogWithClips(referenceLicenses));
  await ready;

  await expect(client.models()).rejects.toThrow(
    "The Engine sent a Catalog this app cannot read.",
  );
});

test("a Catalog's clip credits are read as the Engine sent them", async () => {
  const { client, ready } = readyClient(async () => catalogWithClips([REFERENCE_LICENSE]));
  await ready;

  const catalog = await client.models();
  expect(catalog.models[0]?.referenceLicenses).toEqual([REFERENCE_LICENSE]);
});

test("a Catalog whose licence terms are whole is read", async () => {
  const { client, ready } = readyClient(async () => catalogUnder(licenseTerms));
  await ready;

  const catalog = await client.models();
  expect(catalog.models[0]?.licenseTerms).toEqual(licenseTerms);
});

test("the Catalog is read and a Voice Model deleted with a fetch that must be called on its own", async () => {
  // WebKit's window.fetch throws when it is called as a method of any other
  // object, which stopped the built app at launch on its first Catalog read.
  function windowFetch(this: unknown, _input: RequestInfo | URL, init?: RequestInit) {
    if (this !== undefined && this !== globalThis) {
      throw new TypeError("Can only call Window.fetch on instances of Window");
    }
    return Promise.resolve(
      init?.method === "DELETE" ? new Response(null, { status: 204 }) : catalogUnder(licenseTerms),
    );
  }
  const client = createEngineClient({
    invoke: async (command) =>
      command === "engine_status" ? { state: "ready", port: 51234 } : CONFIG,
    fetch: windowFetch,
    delay: async () => {},
  });
  const watching = new AbortController();
  await client.watch({ onConnection: () => watching.abort() }, watching.signal);

  expect((await client.models()).models[0]?.licenseTerms).toEqual(licenseTerms);
  await expect(client.deleteModel("kokoro:82m")).resolves.toBeUndefined();
});

const pulling = (frames: string[], aborted = new AbortController()) => {
  const opened: { url: string; method: string | undefined }[] = [];
  const client = createEngineClient({
    invoke: async (command) =>
      command === "engine_status" ? { state: "ready", port: 51234 } : CONFIG,
    delay: async () => {},
    openStream: async (url, _headers, signal, method) => {
      opened.push({ url, method });
      const encoder = new TextEncoder();
      return new ReadableStream<Uint8Array>({
        start(controller) {
          for (const frame of frames) controller.enqueue(encoder.encode(frame));
          if (frames.length > 0) controller.close();
          signal.addEventListener("abort", () => controller.error(new Error("stopped")));
        },
      });
    },
  });
  const watching = new AbortController();
  return {
    client,
    opened,
    aborted,
    ready: client.watch({ onConnection: () => watching.abort() }, watching.signal),
  };
};

const progressFrame = (received: number) =>
  `event: progress\nid: 0\ndata: {"phase":"downloading","receivedBytes":${received},"totalBytes":100}\n\n`;

test("a pull reports its progress and ends done", async () => {
  const { client, opened, ready } = pulling([
    progressFrame(10),
    progressFrame(60).slice(0, 20),
    progressFrame(60).slice(20),
    "event: done\nid: 2\ndata: {}\n\n",
  ]);
  await ready;
  const seen: number[] = [];

  const outcome = await client.pullModel(
    "kokoro:82m",
    (progress) => seen.push(progress.receivedBytes),
    new AbortController().signal,
  );

  expect(outcome).toEqual({ kind: "done" });
  expect(seen).toEqual([10, 60]);
  expect(opened).toEqual([{ url: "http://127.0.0.1:51234/models/kokoro%3A82m/pull", method: "POST" }]);
});

test("a pull that failed carries the Engine's own words", async () => {
  const { client, ready } = pulling([
    'event: failed\nid: 0\ndata: {"code":"insufficient_disk_space","message":"No room."}\n\n',
  ]);
  await ready;

  expect(await client.pullModel("kokoro:82m", () => {}, new AbortController().signal)).toEqual({
    kind: "failed",
    failure: { code: "insufficient_disk_space", message: "No room." },
  });
});

test("closing the signal cancels a pull rather than failing it", async () => {
  const { client, ready } = pulling([]);
  await ready;
  const controller = new AbortController();

  const outcome = client.pullModel("kokoro:82m", () => {}, controller.signal);
  controller.abort();

  expect(await outcome).toEqual({ kind: "cancelled" });
});

test("a pull the Engine refuses to start rejects with its sentence", async () => {
  const client = createEngineClient({
    invoke: async (command) =>
      command === "engine_status" ? { state: "ready", port: 51234 } : CONFIG,
    delay: async () => {},
    openStream: async () => {
      throw new Error("Readily downloads one Voice Model at a time.");
    },
  });
  const watching = new AbortController();
  await client.watch({ onConnection: () => watching.abort() }, watching.signal);

  await expect(
    client.pullModel("kokoro:82m", () => {}, new AbortController().signal),
  ).rejects.toThrow("Readily downloads one Voice Model at a time.");
});

test("deleting a Voice Model is a DELETE, and a refusal carries the Engine's sentence", async () => {
  const { client, fetcher, ready } = readyClient(async () =>
    json({ version: 1, error: { version: 1, code: "model_busy", message: "Busy." } }, 409),
  );
  await ready;

  await expect(client.deleteModel("kokoro:82m")).rejects.toThrow("Busy.");
  expect(fetcher).toHaveBeenCalledWith(
    "http://127.0.0.1:51234/models/kokoro%3A82m",
    expect.objectContaining({ method: "DELETE" }),
  );
});

test("a watcher that has been torn down is told nothing more", async () => {
  // React's StrictMode mounts every effect twice, so the first watcher's
  // loop is still resolving an `await` after its own cleanup ran. Anything
  // it says then lands on a consumer that is gone.
  const controller = new AbortController();
  const invoke = vi.fn(async (command: string) => {
    if (command === "engine_status") {
      controller.abort();
      return { state: "starting", attempt: 1 };
    }
    return CONFIG;
  });
  const connections: Connection[] = [];

  await createEngineClient({ invoke, fetch: async () => streamResponse(), delay: async () => {} })
    .watch({ onConnection: (connection) => connections.push(connection) }, controller.signal);

  expect(connections).toEqual([]);
});

test("two watchers each hear the same failed Engine for themselves", async () => {
  let giveUp = () => {};
  const client = createEngineClient({
    invoke: async () => ({ state: "failed", reason: "uv exited 1" }),
    fetch: async () => streamResponse(),
    delay: async () => giveUp(),
  });
  const heard = async () => {
    const controller = new AbortController();
    giveUp = () => controller.abort();
    const seen: Connection[] = [];
    await client.watch(
      {
        onConnection: (connection) => {
          seen.push(connection);
          controller.abort();
        },
      },
      controller.signal,
    );
    return seen;
  };

  expect(await heard()).toHaveLength(1);
  expect(await heard()).toHaveLength(1);
});
