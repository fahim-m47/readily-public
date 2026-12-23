import { FrameParser } from "./narration/sse";
import type { Frame } from "./narration/sse";
import { openStream } from "./narration/xhrStream";
import {
  isCatalog,
  isEngineConfig,
  isEngineStatus,
  isObject,
  isPullFailure,
  isPullProgress,
  isSettings,
  isSettingsApplied,
  isUpdateStatus,
  readVersioned,
  responseError,
  SettingsChanged,
  starting,
} from "./replies";
import type {
  Connection,
  EngineClient,
  EngineConfig,
  PullOutcome,
  WatchHandlers,
} from "./types";
import type { PullProgress } from "./wire";

interface Dependencies {
  invoke: (command: string) => Promise<unknown>;
  fetch?: typeof fetch;
  delay?: (milliseconds: number, signal: AbortSignal) => Promise<void>;
  // Opens a streamed request; `openStream` unless a test stands in for it.
  openStream?: typeof openStream;
}

// The signal outlives every individual delay — it is the watch loop's, and
// the loop delays several times a second while the Engine provisions — so
// the listener has to come off on the timer's path too, not only on abort.
const defaultDelay = (milliseconds: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    if (signal.aborted) { resolve(); return; }
    const settle = () => {
      window.clearTimeout(handle);
      signal.removeEventListener("abort", settle);
      resolve();
    };
    const handle = window.setTimeout(settle, milliseconds);
    signal.addEventListener("abort", settle);
  });

const ANSWER_TIMEOUT_MS = 10_000;
// A page fetch waits on someone else's server, not just the Engine. The
// Engine gives up on a fetch after 30 seconds, checked between socket steps
// that may each stall for 15 more (`download/link.py`), so 60 outlasts it.
const PAGE_TIMEOUT_MS = 60_000;

// Where the Engine is and the requests made of it. `config` is null until the
// watch loop has seen a ready Engine, and every request before then throws.
const createHttp = (fetcher: typeof fetch) => {
  let config: EngineConfig | null = null;

  // StrictMode mounts the watch loop twice. The first loop keeps running
  // until its in-flight fetch unwinds, and its parting `config = null`
  // would otherwise strand the live loop's narrate and stop calls against
  // an Engine that is up. An aborted loop publishes nothing.
  const publish = (next: EngineConfig | null, signal: AbortSignal) => {
    if (!signal.aborted) config = next;
  };

  const ready = () => {
    if (!config) throw new Error("The Engine is not ready.");
    return config;
  };

  const target = () => {
    const { port, token } = ready();
    return {
      url: `http://127.0.0.1:${String(port)}`,
      headers: { Authorization: `Bearer ${token}` },
    };
  };

  // A request that fails unless answered in `timeoutMs`, and that throws the
  // Engine's refusal. Every request sent this way but a page fetch is one the
  // Engine answers at once, so one that has not answered in `ANSWER_TIMEOUT_MS`
  // is wedged.
  const send = async (
    method: "GET" | "POST" | "PATCH",
    path: string,
    body: object | undefined,
    timeoutMs: number,
  ) => {
    const engine = target();
    const deadline = new AbortController();
    const timer = setTimeout(() => { deadline.abort(); }, timeoutMs);
    try {
      const init = body
        ? {
            method,
            headers: { ...engine.headers, "Content-Type": "application/json" },
            body: JSON.stringify(body),
            signal: deadline.signal,
          }
        : { method, headers: engine.headers, signal: deadline.signal };
      const response = await fetcher(`${engine.url}${path}`, init).catch((error: unknown) => {
        if (deadline.signal.aborted) throw new Error("The Engine did not answer.");
        throw error;
      });
      if (!response.ok) throw await responseError(response);
      return response;
    } finally {
      clearTimeout(timer);
    }
  };

  // A GET or DELETE that throws the Engine's refusal. `fetcher` stays inside
  // this closure and is always called on its own: WebKit's window.fetch
  // throws when it is called as a method of another object.
  const call = async (path: string, method: "GET" | "DELETE") => {
    const engine = target();
    const response = await fetcher(`${engine.url}${path}`, { method, headers: engine.headers });
    if (!response.ok) throw await responseError(response);
    return response;
  };

  return { publish, ready, target, send, call };
};

type Http = ReturnType<typeof createHttp>;

// What one look at the supervisor says to tell the handlers: the connection,
// a key that is the same while nothing has changed, and how long to wait
// before looking again. A live Engine is checked less often than one on its
// way up.
interface Sighting {
  key: string;
  connection: Connection;
  wait: number;
}

// The supervisor is the only thing that knows whether the Engine is alive,
// so it is asked rather than inferred from a stream dropping.
const lookAtEngine = async (
  invoke: Dependencies["invoke"],
  publish: Http["publish"],
  signal: AbortSignal,
): Promise<Sighting> => {
  const status = await invoke("engine_status");
  if (!isEngineStatus(status)) throw new Error("The Engine reported a status this app cannot read.");
  if (status.state === "failed") {
    publish(null, signal);
    return {
      key: `failed:${status.reason}`,
      connection: { state: "failed", message: status.reason },
      wait: 250,
    };
  }
  if (status.state !== "ready") {
    publish(null, signal);
    const connection = starting(status);
    return { key: `starting:${JSON.stringify(connection)}`, connection, wait: 250 };
  }
  const reply = await invoke("engine_config");
  const config = isEngineConfig(reply) ? reply : null;
  publish(config, signal);
  if (!config) {
    return { key: "starting:launching", connection: { state: "starting", detail: "launching" }, wait: 250 };
  }
  return {
    key: `ready:${String(config.port)}:${config.token}`,
    connection: { state: "ready" },
    wait: 1000,
  };
};

// Tells `handlers` what the supervisor says until `signal` aborts. Nothing
// reaches a watcher whose signal has aborted. Every branch below tells the
// handlers something after an `await`, and the one that resolves last on a
// torn-down effect is React's StrictMode double-mount handing a dead
// consumer a connection state.
const watchEngine = async (
  { invoke, delay, publish }: Pick<Dependencies, "invoke"> & Pick<Http, "publish"> & Required<Pick<Dependencies, "delay">>,
  handlers: WatchHandlers,
  signal: AbortSignal,
) => {
  // What has been passed on, so a poll that finds the same thing says
  // nothing. A failed Engine can be retried and the way back up arrives
  // as an ordinary status, so the poll carries on; announcing the same
  // state four times a second would re-render every screen watching it.
  //
  // Per watcher rather than per client: two watchers are two loops with
  // two consumers, and one of them having already said this tells the
  // other nothing.
  let announced: string | null = null;
  const announce = (key: string, connection: Connection) => {
    if (announced === key || signal.aborted) return;
    announced = key;
    handlers.onConnection?.(connection);
  };

  // A function, so the compiler does not carry "not aborted" across an await.
  const aborted = () => signal.aborted;
  while (!aborted()) {
    let wait = 250;
    try {
      const seen = await lookAtEngine(invoke, publish, signal);
      wait = seen.wait;
      announce(seen.key, seen.connection);
    } catch (error) {
      if (aborted()) return;
      publish(null, signal);
      const message = error instanceof Error ? error.message : "The Engine disconnected.";
      announce(`failed:${message}`, { state: "failed", message });
    }
    await delay(wait, signal);
  }
};

// The commands the supervisor answers over Tauri's `invoke`, none of which
// carries an argument.
const supervisorCommands = (
  invoke: Dependencies["invoke"],
): Pick<
  EngineClient,
  | "retryEngine"
  | "openAudioFolder"
  | "openDataFolder"
  | "revealLogs"
  | "updateStatus"
  | "installUpdate"
  | "openDownloadPage"
> => ({
  async retryEngine() {
    await invoke("engine_retry");
  },
  async openAudioFolder() {
    await invoke("open_audio_folder");
  },
  async openDataFolder() {
    await invoke("open_data_folder");
  },
  async revealLogs() {
    await invoke("reveal_logs");
  },
  async updateStatus() {
    const status = await invoke("update_status");
    if (!isUpdateStatus(status)) {
      throw new Error("The update check answered with a shape this app cannot read.");
    }
    return status;
  },
  async installUpdate() {
    await invoke("update_install");
  },
  async openDownloadPage() {
    await invoke("open_download_page");
  },
});

// `/settings`, the one resource that holds everything the reader has chosen.
// `measure` asks the Engine for `diskUsage`, which it otherwise leaves `null`:
// measuring walks every downloaded model and Block file, so only the view
// that shows the figures asks.
const settingsRoutes = ({ send }: Http): Pick<EngineClient, "settings" | "changeSettings"> => ({
  async settings(measure = false) {
    const path = measure ? "/settings?diskUsage=true" : "/settings";
    const body = await readVersioned(await send("GET", path, undefined, ANSWER_TIMEOUT_MS));
    if (!isSettings(body)) throw new Error("The Engine sent settings this app cannot read.");
    return body;
  },

  async changeSettings(change, revision, measure = false) {
    const path = measure ? "/settings?diskUsage=true" : "/settings";
    let response;
    try {
      response = await send("PATCH", path, { ...change, revision }, ANSWER_TIMEOUT_MS);
    } catch (error) {
      if (error instanceof SettingsChanged) return "stale";
      throw error;
    }
    const body = await readVersioned(response);
    if (!isSettingsApplied(body)) throw new Error("The Engine sent settings this app cannot read.");
    return body;
  },
});

// What a frame of the model pull stream settles: the outcome when it is the
// last one, or null to read on. Progress is reported along the way.
const settlePull = (frame: Frame, onProgress: (progress: PullProgress) => void): PullOutcome | null => {
  const data: unknown = JSON.parse(frame.data);
  if (frame.event === "progress" && isPullProgress(data)) onProgress(data);
  if (frame.event === "done") return { kind: "done" };
  if (frame.event === "failed" && isPullFailure(data)) return { kind: "failed", failure: data };
  return null;
};

// Reads a model pull to its end. Rejects only with the Engine's refusal to
// start; a download the reader cancels resolves as `cancelled`.
const pullModel = async (
  { target }: Http,
  opener: typeof openStream,
  modelId: string,
  onProgress: (progress: PullProgress) => void,
  signal: AbortSignal,
): Promise<PullOutcome> => {
  const engine = target();
  const body = await opener(
    `${engine.url}/models/${encodeURIComponent(modelId)}/pull`,
    engine.headers,
    signal,
    "POST",
  ).catch((error: unknown) => {
    if (signal.aborted) return null;
    throw error;
  });
  if (body === null) return { kind: "cancelled" };
  const parser = new FrameParser();
  const reader = body.getReader();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) throw new Error("The download stopped before it finished.");
      for (const frame of parser.push(value)) {
        const outcome = settlePull(frame, onProgress);
        if (outcome) return outcome;
      }
    }
  } catch (error) {
    if (signal.aborted) return { kind: "cancelled" };
    throw error;
  } finally {
    await reader.cancel().catch(() => undefined);
  }
};

// The Catalog, the Voice Models on disk, Narrations and fetched pages.
const engineRoutes = (
  http: Http,
  opener: typeof openStream,
): Pick<EngineClient, "models" | "pullModel" | "deleteModel" | "createNarration" | "fetchPage"> => ({
  async models() {
    const body: unknown = await (await http.call("/models", "GET")).json();
    if (!isCatalog(body)) throw new Error("The Engine sent a Catalog this app cannot read.");
    return body;
  },

  pullModel: (modelId, onProgress, signal) => pullModel(http, opener, modelId, onProgress, signal),

  async deleteModel(modelId) {
    await http.call(`/models/${encodeURIComponent(modelId)}`, "DELETE");
  },

  async createNarration(source, voice) {
    const response = await http.send(
      "POST",
      "/narrations",
      { source, model: voice.modelId, voice: voice.voiceId },
      ANSWER_TIMEOUT_MS,
    );
    const created: unknown = await response.json();
    if (!isObject(created) || typeof created["id"] !== "string") {
      throw new Error("The Engine sent a Narration this app cannot read.");
    }
    return created["id"];
  },

  async fetchPage(url) {
    const response = await http.send("POST", "/v1/sources/fetch", { url }, PAGE_TIMEOUT_MS);
    return {
      bytes: new Uint8Array(await response.arrayBuffer()),
      contentType: response.headers.get("Content-Type") ?? "",
    };
  },
});

export const createEngineClient = ({
  invoke,
  fetch: fetcher = fetch,
  delay = defaultDelay,
  openStream: opener = openStream,
}: Dependencies): EngineClient => {
  const http = createHttp(fetcher);
  return {
    watch: (handlers, signal) => watchEngine({ invoke, delay, publish: http.publish }, handlers, signal),
    endpoint: http.ready,
    ...supervisorCommands(invoke),
    ...settingsRoutes(http),
    ...engineRoutes(http, opener),
  };
};
