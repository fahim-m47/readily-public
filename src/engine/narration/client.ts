import type { Cursor, ExportFormat, NarrationSummary, StreamMessage } from "../wire";
import type { FetchedBlock, NarrationApi } from "../../player/player";
import { FrameParser } from "./sse";
import { decodeWav } from "./wav";
import { openStream, refusalError } from "./xhrStream";

/** The launch token and port the shell holds, as `src/engine/client.ts` reads them. */
interface Endpoint {
  port: number;
  token: string;
}

export interface NarrationClientDeps {
  /** Throws when the Engine is not ready. */
  endpoint: () => Endpoint;
  fetch?: typeof fetch;
  /** Opens the event stream; `openStream` unless a test stands in for it. */
  openStream?: typeof openStream;
}

export interface NarrationClient {
  /** The Narration's event stream: a snapshot, then every Block change, then done. */
  events(id: string, signal: AbortSignal): AsyncGenerator<StreamMessage>;
  /** The two calls the player makes on one Narration. */
  api(id: string): NarrationApi;
  /** Every stored Narration, newest first as the Engine orders them. */
  list(): Promise<NarrationSummary[]>;
  /** Deletes a Narration and its audio. */
  remove(id: string): Promise<void>;
  /** Writes the Narration to a file and returns where; refused while any Block is not made. */
  exportNarration(id: string, format: ExportFormat): Promise<string>;
}

const SPEECH_HEADER = "X-Readily-Speech-Seconds";

type Data<E extends StreamMessage["event"]> = Extract<
  StreamMessage,
  { event: E }
>["data"];

function isRecord(value: unknown): value is object {
  return typeof value === "object" && value !== null;
}

function isCursor(
  value: unknown,
): value is Data<"snapshot">["narration"]["cursor"] {
  return (
    isRecord(value) &&
    "block" in value &&
    typeof value.block === "number" &&
    "offsetSec" in value &&
    typeof value.offsetSec === "number"
  );
}

function isSnapshot(data: unknown): data is Data<"snapshot"> {
  return (
    isRecord(data) &&
    "blocks" in data &&
    Array.isArray(data.blocks) &&
    "narration" in data &&
    isRecord(data.narration) &&
    "cursor" in data.narration &&
    isCursor(data.narration.cursor)
  );
}

function isBlock(data: unknown): data is Data<"block"> {
  return (
    isRecord(data) &&
    "n" in data &&
    typeof data.n === "number" &&
    "state" in data &&
    isRecord(data.state) &&
    "kind" in data.state &&
    typeof data.state.kind === "string"
  );
}

function isDone(data: unknown): data is Data<"done"> {
  return isRecord(data);
}

/**
 * Reads a frame as the message it names, checking the parts the player reads.
 * The Engine's types come from the same schema, so a mismatch means the two
 * are out of step, and the stream fails rather than feed the player a shape it
 * cannot read.
 */
function messageOf(event: string, text: string): StreamMessage {
  const data: unknown = JSON.parse(text);
  if (event === "snapshot" && isSnapshot(data)) {
    return { event, data };
  }
  if (event === "block" && isBlock(data)) {
    return { event, data };
  }
  if (event === "done" && isDone(data)) {
    return { event, data };
  }
  throw new Error(`The Engine sent a malformed ${event} event.`);
}

/** What a call to the Engine can carry besides the launch token. */
interface Call {
  method?: string;
  headers?: Record<string, string>;
  body?: string;
}

/** A body that did not come back OK, as the Engine's own message when it sent one. */
async function refusal(response: Response): Promise<Error> {
  const body = await response.text().catch(() => "");
  return refusalError(response.status, body);
}

/** The messages of one event stream up to `done`; a stream that closes before it is an error. */
async function* messagesOf(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<StreamMessage> {
  const parser = new FrameParser();
  const reader = body.getReader();
  try {
    for (
      let next = await reader.read();
      !next.done;
      next = await reader.read()
    ) {
      for (const frame of parser.push(next.value)) {
        yield messageOf(frame.event, frame.data);
        if (frame.event === "done") {
          return;
        }
      }
    }
    throw new Error("The Engine closed the event stream before it was done.");
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}

function isList(data: unknown): data is { narrations: NarrationSummary[] } {
  return isRecord(data) && "narrations" in data && Array.isArray(data.narrations);
}

function isExport(data: unknown): data is { path: string } {
  return isRecord(data) && "path" in data && typeof data.path === "string";
}

/** The calls on the stored Narrations, over `call`, the one that carries the launch token. */
function managementOf(
  call: (path: string, init: Call) => Promise<Response>,
): Pick<NarrationClient, "list" | "remove" | "exportNarration"> {
  return {
    async list() {
      const body: unknown = await (await call("", {})).json();
      if (!isList(body)) throw new Error("The Engine sent a History this app cannot read.");
      return body.narrations;
    },
    async remove(id) {
      await call(`/${id}`, { method: "DELETE" });
    },
    async exportNarration(id, format) {
      const response = await call(`/${id}/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ format }),
      });
      const body: unknown = await response.json();
      if (!isExport(body)) throw new Error("The Engine sent an Export this app cannot read.");
      return body.path;
    },
  };
}

/**
 * The client for the narration routes. The stream is read with
 * XMLHttpRequest (see `openStream`): EventSource cannot send the launch token
 * as a header, and WebKitGTK's fetch holds messages back. Block files are
 * fetched whole and decoded here (see `decodeWav`).
 */
export function createNarrationClient({
  endpoint,
  fetch: request = fetch,
  openStream: open = openStream,
}: NarrationClientDeps): NarrationClient {
  // The route's URL and the launch token's header, for every call.
  const route = (path: string) => {
    const { port, token } = endpoint();
    return {
      url: `http://127.0.0.1:${String(port)}/narrations${path}`,
      auth: { Authorization: `Bearer ${token}` },
    };
  };

  const call = async (path: string, init: Call): Promise<Response> => {
    const { url, auth } = route(path);
    const response = await request(url, {
      ...init,
      headers: { ...init.headers, ...auth },
    });
    if (!response.ok) {
      throw await refusal(response);
    }
    return response;
  };

  async function* events(
    id: string,
    signal: AbortSignal,
  ): AsyncGenerator<StreamMessage> {
    const { url, auth } = route(`/${id}/events`);
    const body = await open(
      url,
      { ...auth, Accept: "text/event-stream" },
      signal,
    );
    yield* messagesOf(body);
  }

  const api = (id: string): NarrationApi => ({
    async fetchBlock(block: number, speed: number): Promise<FetchedBlock> {
      const response = await call(
        `/${id}/blocks/${String(block)}?speed=${String(speed)}`,
        {},
      );
      const header = response.headers.get(SPEECH_HEADER);
      const speechSeconds = header === null ? NaN : Number(header);
      if (!Number.isFinite(speechSeconds) || speechSeconds < 0) {
        throw new Error(
          `Block ${String(block)} came without its speech length.`,
        );
      }
      return { ...decodeWav(await response.arrayBuffer()), speechSeconds };
    },
    async moveCursor(cursor: Cursor): Promise<void> {
      await call(`/${id}/cursor`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cursor),
      });
    },
  });

  return { events, api, ...managementOf(call) };
}
