import { describe, expect, it } from "vitest";
import { createNarrationClient } from "./client";

const endpoint = () => ({ port: 4321, token: "secret" });

function urlOf(input: string | URL | Request): string {
  if (typeof input === "string") {
    return input;
  }
  return input instanceof URL ? input.href : input.url;
}

function writeText(view: DataView, at: number, text: string): void {
  for (let i = 0; i < text.length; i += 1) {
    view.setUint8(at + i, text.charCodeAt(i));
  }
}

/** A WAV with no samples: valid to decode, so a test of what surrounds it is not a test of the decoder. */
function emptyWav(): ArrayBuffer {
  const wav = new ArrayBuffer(44);
  const view = new DataView(wav);
  writeText(view, 0, "RIFF");
  writeText(view, 8, "WAVEfmt ");
  writeText(view, 36, "data");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 24000, true);
  view.setUint16(34, 16, true);
  return wav;
}

function streamOf(parts: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const part of parts) {
        controller.enqueue(encoder.encode(part));
      }
      controller.close();
    },
  });
}

describe("createNarrationClient", () => {
  it("reads the event stream with the launch token and yields each message", async () => {
    const seen: { url: string; headers: Record<string, string> }[] = [];
    const client = createNarrationClient({
      endpoint,
      openStream: (url, headers) => {
        seen.push({ url, headers });
        return Promise.resolve(
          streamOf([
            'event: snapshot\ndata: {"blocks":[],"narration":{"cursor":{"block":0,"offsetSec":0}}}\n\nevent: bl',
            'ock\ndata: {"n":1,"state":{"kind":"pending"}}\n\nevent: done\ndata: {}\n\n',
          ]),
        );
      },
    });
    const events: string[] = [];
    for await (const message of client.events(
      "abc",
      new AbortController().signal,
    )) {
      events.push(message.event);
    }
    expect(events).toEqual(["snapshot", "block", "done"]);
    expect(seen).toEqual([
      {
        url: "http://127.0.0.1:4321/narrations/abc/events",
        headers: {
          Authorization: "Bearer secret",
          Accept: "text/event-stream",
        },
      },
    ]);
  });

  it("fails the stream on an event that is not what the Engine's types say", async () => {
    const client = createNarrationClient({
      endpoint,
      openStream: () =>
        Promise.resolve(streamOf(['event: block\ndata: {"n":"one"}\n\n'])),
    });
    const read = async () => {
      for await (const message of client.events(
        "abc",
        new AbortController().signal,
      )) {
        void message;
      }
    };
    await expect(read()).rejects.toThrow("malformed block");
  });

  it("fails the stream that closes before it is done", async () => {
    const client = createNarrationClient({
      endpoint,
      openStream: () =>
        Promise.resolve(
          streamOf([
            'event: block\ndata: {"n":1,"state":{"kind":"pending"}}\n\n',
          ]),
        ),
    });
    const read = async () => {
      for await (const message of client.events(
        "abc",
        new AbortController().signal,
      )) {
        void message;
      }
    };
    await expect(read()).rejects.toThrow("before it was done");
  });

  it("asks for a Block at a speed and pairs its samples with the speech length in the header", async () => {
    const urls: string[] = [];
    const client = createNarrationClient({
      endpoint,
      fetch: (input) => {
        urls.push(urlOf(input));
        return Promise.resolve(
          new Response(emptyWav(), { headers: { "X-Readily-Speech-Seconds": "2.5" } }),
        );
      },
    });
    const block = await client.api("abc").fetchBlock(3, 1.5);
    expect(urls).toEqual([
      "http://127.0.0.1:4321/narrations/abc/blocks/3?speed=1.5",
    ]);
    expect(block.speechSeconds).toBe(2.5);
    expect(block.sampleRate).toBe(24000);
  });

  it("fails a Block that comes without its speech length rather than reading it as zero", async () => {
    const client = createNarrationClient({
      endpoint,
      fetch: () => Promise.resolve(new Response(emptyWav())),
    });
    await expect(client.api("abc").fetchBlock(3, 1)).rejects.toThrow(
      "without its speech length",
    );
  });

  it("sends the cursor as a PATCH and throws the Engine's refusal", async () => {
    const sent: { method: string | undefined; body: unknown }[] = [];
    let refuse = false;
    const client = createNarrationClient({
      endpoint,
      fetch: (_input, init) => {
        sent.push({ method: init?.method, body: init?.body });
        return Promise.resolve(
          refuse
            ? new Response("no such Narration", { status: 404 })
            : new Response(null, { status: 204 }),
        );
      },
    });
    await client.api("abc").moveCursor({ block: 2, offsetSec: 1.5 });
    expect(sent).toEqual([
      { method: "PATCH", body: '{"block":2,"offsetSec":1.5}' },
    ]);
    refuse = true;
    await expect(
      client.api("abc").moveCursor({ block: 0, offsetSec: 0 }),
    ).rejects.toThrow("no such Narration");
  });

  it("lists the Narrations, deletes one, and exports one in the format asked for", async () => {
    const sent: { url: string; method: string | undefined; body: unknown }[] = [];
    const client = createNarrationClient({
      endpoint,
      fetch: (input, init) => {
        sent.push({ url: urlOf(input), method: init?.method, body: init?.body });
        if (init?.method === "DELETE") return Promise.resolve(new Response(null, { status: 204 }));
        return Promise.resolve(
          Response.json(init?.method === "POST" ? { path: "/exports/a.m4a" } : { narrations: [] }),
        );
      },
    });
    expect(await client.list()).toEqual([]);
    await client.remove("abc");
    expect(await client.exportNarration("abc", "m4a")).toBe("/exports/a.m4a");
    expect(sent).toEqual([
      { url: "http://127.0.0.1:4321/narrations", method: undefined, body: undefined },
      { url: "http://127.0.0.1:4321/narrations/abc", method: "DELETE", body: undefined },
      { url: "http://127.0.0.1:4321/narrations/abc/export", method: "POST", body: '{"format":"m4a"}' },
    ]);
  });

  it("says what the Engine said in words when it refuses, not the envelope it came in", async () => {
    const client = createNarrationClient({
      endpoint,
      fetch: () =>
        Promise.resolve(
          Response.json(
            { error: { version: 1, code: "export_not_ready", message: "Every part must be made first." } },
            { status: 409 },
          ),
        ),
    });
    await expect(client.exportNarration("abc", "wav")).rejects.toThrow(
      new Error("Every part must be made first."),
    );
  });
});
