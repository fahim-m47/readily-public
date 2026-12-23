// The page the Mac check opens in a WKWebView, the engine Readily's own window
// uses. It starts one Narration the way src/shell/useNarration.ts does, with the
// app's own player, audio output and Narration client, and posts what happened
// to the script that opened it. It plays nothing of its own. Built by
// scripts/mac-check/check.py with `bun build`.
import { createNarrationClient } from "../../src/engine/narration/client";
import { createPlayer, type PlayerLog } from "../../src/player/player";
import { createWebAudioOutput } from "../../src/player/webAudioOutput";

interface Config {
  port: number;
  token: string;
  model: string;
  voice: string;
  sampleRate: number;
  cell: string;
}

// The script serves its config as JSON; a page told something else cannot run.
const isConfig = (value: unknown): value is Config =>
  typeof value === "object" &&
  value !== null &&
  "port" in value && typeof value.port === "number" &&
  "token" in value && typeof value.token === "string" &&
  "model" in value && typeof value.model === "string" &&
  "voice" in value && typeof value.voice === "string" &&
  "sampleRate" in value && typeof value.sampleRate === "number" &&
  "cell" in value && typeof value.cell === "string";

// The id of the Narration the Engine made, from its reply to POST /narrations.
const narrationId = (reply: unknown): string => {
  if (typeof reply === "object" && reply !== null && "id" in reply && typeof reply.id === "string") return reply.id;
  throw new Error("POST /narrations did not return an id");
};

type Row = Record<string, unknown>;

const rows: Row[] = [];
// The script's per-run secret, handed over in the page's URL. Every /rd request carries it.
const nonce = new URLSearchParams(location.search).get("n") ?? "";
const rd = (path: string, init: RequestInit = {}) =>
  fetch(path, { ...init, headers: { "X-Rd-Nonce": nonce } });
const wall = () => performance.timeOrigin + performance.now();
const note = (row: Row) => rows.push({ t: wall(), ...row });

// Rows go to the script once a second. A failed post is kept for the next one.
async function flush(): Promise<void> {
  if (rows.length === 0) return;
  const batch = rows.splice(0);
  try {
    await rd("/rd/log", { method: "POST", body: JSON.stringify(batch) });
  } catch {
    rows.unshift(...batch);
  }
}

async function run(config: Config, source: string): Promise<void> {
  const clickedAt = performance.now();
  note({ k: "click" });
  const output = createWebAudioOutput(config.sampleRate, (record: PlayerLog) =>
    note({ k: "player", ...record }),
  );
  const client = createNarrationClient({
    endpoint: () => ({ port: config.port, token: config.token }),
  });
  const created = fetch(`http://127.0.0.1:${String(config.port)}/narrations`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${config.token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      source,
      model: config.model,
      voice: config.voice,
    }),
  }).then(async (response) => {
    if (!response.ok) throw new Error(`POST /narrations ${String(response.status)} ${await response.text()}`);
    return narrationId(await response.json());
  });
  const player = createPlayer({
    output,
    speed: 1,
    log: (record) => note({ k: "player", ...record }),
    api: {
      fetchBlock: async (block, speed) => client.api(await created).fetchBlock(block, speed),
      moveCursor: async (cursor) => client.api(await created).moveCursor(cursor),
    },
  });
  player.play();
  note({ k: "output", sampleRate: config.sampleRate, latency: output.outputLatency });

  let lastKind = "";
  let heard = false;
  const sample = setInterval(() => {
    const state = player.state();
    if (state.kind !== lastKind) {
      lastKind = state.kind;
      note({ k: "state", kind: state.kind });
    }
    const first = heard ? null : player.firstSoundAt();
    if (first !== null) {
      heard = true;
      const reachesSpeaker = performance.now() + (first - output.currentTime) * 1000;
      note({ k: "firstSound", sec: (reachesSpeaker - clickedAt) / 1000 });
    }
    note({ k: "clock", audio: output.currentTime, perf: performance.now(), latency: output.outputLatency });
  }, 100);

  const id = await created;
  const ended = new Promise<void>((resolve) => {
    player.subscribe((state) => {
      if (state.kind === "ended" || state.kind === "failed") resolve();
    });
  });
  const stream = (async () => {
    for await (const message of client.events(id, new AbortController().signal)) {
      player.receive(message);
      if (message.event === "block") {
        note({ k: "block", n: message.data.n, state: message.data.state });
      } else if (message.event === "snapshot") {
        note({ k: "snapshot", blocks: message.data.blocks.length });
      } else {
        note({ k: message.event });
      }
    }
  })();
  await Promise.race([ended, stream.then(() => ended)]);
  note({ k: "finished", state: player.state().kind });
  clearInterval(sample);
  player.close();
}

async function main(): Promise<void> {
  const config: unknown = await (await rd("/rd/config")).json();
  if (!isConfig(config)) throw new Error("/rd/config is not a Config");
  const source = await (await rd("/rd/source")).text();
  setInterval(() => void flush(), 1000);
  addEventListener("error", (event) => note({ k: "error", message: event.message }));
  addEventListener("unhandledrejection", (event) => note({ k: "error", message: String(event.reason) }));

  // A click inside the window is what lets the audio context start. The
  // host program sends one when the title says "ready".
  const button = document.createElement("button");
  button.textContent = `Readily check: ${config.cell}`;
  button.style.cssText = "position:fixed;inset:0;font:20px sans-serif";
  document.body.append(button);
  document.title = "ready";
  await new Promise<void>((resolve) => { button.addEventListener("click", () => { resolve(); }, { once: true }); });
  button.textContent = `Readily check: ${config.cell}, playing. Leave this window visible.`;
  document.title = "started";
  try {
    await run(config, source);
  } catch (error) {
    note({ k: "error", message: error instanceof Error ? error.message : String(error) });
  }
  await flush();
  await rd("/rd/done", { method: "POST", body: "{}" });
}

void main();
