import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { openStream } from "./xhrStream";

// Stands in for the page's XMLHttpRequest: the test plays the Engine with
// `arrive`, `finish` and `fail`, and each fires the events WebKit fires.
class FakeXhr {
  static readonly HEADERS_RECEIVED = 2;
  static readonly LOADING = 3;
  static readonly DONE = 4;
  static last: FakeXhr | null = null;

  readyState = 0;
  status = 0;
  responseText = "";
  url = "";
  sent = false;
  aborted = false;
  readonly headers: Record<string, string> = {};
  onreadystatechange: (() => void) | null = null;
  onprogress: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onloadend: (() => void) | null = null;

  constructor() {
    FakeXhr.last = this;
  }

  open(_method: string, url: string): void {
    this.url = url;
  }

  setRequestHeader(name: string, value: string): void {
    this.headers[name] = value;
  }

  send(): void {
    this.sent = true;
  }

  respond(status: number): void {
    this.status = status;
    this.readyState = FakeXhr.HEADERS_RECEIVED;
    this.onreadystatechange?.();
  }

  arrive(text: string): void {
    this.responseText += text;
    this.readyState = FakeXhr.LOADING;
    this.onreadystatechange?.();
  }

  finish(): void {
    this.readyState = FakeXhr.DONE;
    this.onreadystatechange?.();
    this.onloadend?.();
  }

  fail(): void {
    this.end();
    this.onerror?.();
    this.onloadend?.();
  }

  abort(): void {
    this.aborted = true;
    this.end();
    this.onloadend?.();
  }

  private end(): void {
    this.status = 0;
    this.readyState = FakeXhr.DONE;
    this.onreadystatechange?.();
  }
}

function xhr(): FakeXhr {
  if (FakeXhr.last === null) {
    throw new Error("no request was made");
  }
  return FakeXhr.last;
}

const text = (part: Uint8Array | undefined) => new TextDecoder().decode(part);

beforeEach(() => {
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
});

afterEach(() => {
  vi.unstubAllGlobals();
  FakeXhr.last = null;
});

describe("openStream", () => {
  it("sends the headers and hands over each arrival while the response is still open", async () => {
    const opening = openStream(
      "http://127.0.0.1:1/events",
      { Authorization: "Bearer secret" },
      new AbortController().signal,
    );
    expect(xhr()).toMatchObject({ sent: true, headers: { Authorization: "Bearer secret" } });
    xhr().respond(200);
    const reader = (await opening).getReader();
    xhr().arrive("event: block\ndata: {}\n\n");
    expect(text((await reader.read()).value)).toBe("event: block\ndata: {}\n\n");
    xhr().arrive("event: done\n");
    expect(text((await reader.read()).value)).toBe("event: done\n");
    xhr().finish();
    expect((await reader.read()).done).toBe(true);
  });

  it("rejects with the Engine's message when the response is not OK", async () => {
    const opening = openStream("u", {}, new AbortController().signal);
    xhr().respond(401);
    xhr().arrive("The launch token is wrong.");
    xhr().finish();
    await expect(opening).rejects.toThrow("The launch token is wrong.");
  });

  it("errors the body when the connection drops mid-stream", async () => {
    const opening = openStream("u", {}, new AbortController().signal);
    xhr().respond(200);
    const reader = (await opening).getReader();
    xhr().fail();
    await expect(reader.read()).rejects.toThrow("could not be reached");
  });

  it("ends the request when aborted or when the body is cancelled", async () => {
    const abort = new AbortController();
    const opening = openStream("u", {}, abort.signal);
    xhr().respond(200);
    const reader = (await opening).getReader();
    abort.abort(new Error("stopped"));
    expect(xhr().aborted).toBe(true);
    await expect(reader.read()).rejects.toThrow("stopped");

    const next = openStream("u", {}, new AbortController().signal);
    xhr().respond(200);
    await (await next).cancel();
    expect(xhr().aborted).toBe(true);
  });
});
