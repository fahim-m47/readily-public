import { vi } from "vitest";
import type { components } from "./api.gen";
import { isObject } from "./replies";
import { createEngineClient } from "./client";

type Schemas = components["schemas"];

// The port and token the supervisor hands a test client.
export const CONFIG = { port: 51234, token: "secret-token" };

// A real client over a ready Engine whose HTTP is `handle`, with the watch
// loop stopped once it has said so: what is left is a client holding the
// launch port and token. Await `ready` before the first request.
export const readyClient = (
  handle: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>,
) => {
  const invoke = vi.fn((command: string) =>
    Promise.resolve(command === "engine_status" ? { state: "ready", port: CONFIG.port } : CONFIG),
  );
  const controller = new AbortController();
  const fetcher = vi.fn(handle);
  const client = createEngineClient({ invoke, fetch: fetcher, delay: () => Promise.resolve() });
  return {
    client,
    fetcher,
    ready: client.watch({ onConnection: () => { controller.abort(); } }, controller.signal),
  };
};

const CONTRACT = "The request body does not match the v1 speech contract.";
const refusal = (code: "invalid_request" | "invalid_control" | "settings_changed", message: string) =>
  Response.json({ error: { version: 1, code, message } }, { status: code === "settings_changed" ? 409 : 422 });

// The entries of `record` that hold something, as the Engine keeps overrides.
const nonEmpty = (record: Record<string, unknown>) =>
  Object.fromEntries(Object.entries(record).filter(([, value]) => isObject(value) && Object.keys(value).length > 0));

// The Engine's `/settings` as `docs/wire.md` describes it, for driving the
// shell through a real client: `diskUsage` is measured only when the query
// asks for it, a PATCH may name `null` for `keepAudioDays` alone, and
// `overrides` replaces the record of each Voice it names, an empty record
// dropping that Voice and a Voice Model left with none. `refuse` stands in
// for the Engine's checks of a dial: the sentence it answers
// `422 invalid_control` with, or `null` to take the change. A PATCH whose
// `revision` is not the one the settings have now is `409 settings_changed`.
// `gets` counts the reads and `patches` keeps every body that was sent,
// without its `revision`.
export const settingsEngine = (
  stored: Omit<Schemas["Settings"], "version" | "diskUsage" | "revision">,
  refuse: (patch: Record<string, unknown>) => string | null = () => null,
) => {
  let settings: Record<string, unknown> = stored;
  const disk: Schemas["DiskUsage"] = { modelsBytes: 353_746_785, audioBytes: 1_048_576 };
  const patches: Record<string, unknown>[] = [];
  const record = { gets: 0, patches };

  // Like the Engine's, the same for the same settings.
  const revision = () => JSON.stringify(settings);

  const reply = (url: URL, extra: object = {}) =>
    Response.json({
      version: 1,
      revision: revision(),
      ...settings,
      diskUsage: url.searchParams.get("diskUsage") === "true" ? disk : null,
      ...extra,
    });

  const change = (url: URL, body: string) => {
    const patch: unknown = JSON.parse(body);
    if (!isObject(patch)) return refusal("invalid_request", CONTRACT);
    const { revision: builtOn, ...sent } = patch;
    patches.push(sent);
    if (builtOn !== revision()) {
      return refusal("settings_changed", "The settings changed after this change was made. Read them again.");
    }
    if (Object.entries(sent).some(([key, value]) => value === null && key !== "keepAudioDays")) {
      return refusal("invalid_request", CONTRACT);
    }
    const refused = refuse(sent);
    if (refused !== null) return refusal("invalid_control", refused);
    const { overrides, ...rest } = sent;
    const byModel = isObject(settings["overrides"]) ? { ...settings["overrides"] } : {};
    if (isObject(overrides)) {
      for (const [modelId, byVoice] of Object.entries(overrides)) {
        const before = byModel[modelId];
        byModel[modelId] = nonEmpty({ ...(isObject(before) ? before : {}), ...(isObject(byVoice) ? byVoice : {}) });
      }
    }
    settings = { ...settings, ...rest, overrides: nonEmpty(byModel) };
    return reply(url, { evictedBytes: 0 });
  };

  const handle = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(input instanceof Request ? input.url : input);
    if (url.pathname !== "/settings") return Promise.resolve(new Response(null, { status: 404 }));
    if (init?.method === "PATCH") {
      return Promise.resolve(change(url, typeof init.body === "string" ? init.body : ""));
    }
    record.gets += 1;
    return Promise.resolve(reply(url));
  };

  return { ...readyClient(handle), record };
};
