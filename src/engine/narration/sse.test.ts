import { describe, expect, it } from "vitest";
import { FrameParser, type Frame } from "./sse";

const encoder = new TextEncoder();

const stream =
  'event: snapshot\nid: 1\ndata: {"blocks":[]}\n\n' +
  'event: block\nid: 2\ndata: {"n":0}\n\n' +
  ": keep-alive\n\n" +
  'event: done\nid: 3\ndata: {"ok":true}\n\n';

const frames: Frame[] = [
  { event: "snapshot", id: "1", data: '{"blocks":[]}' },
  { event: "block", id: "2", data: '{"n":0}' },
  { event: "done", id: "3", data: '{"ok":true}' },
];

function parseAll(chunks: Uint8Array[]): Frame[] {
  const parser = new FrameParser();
  return chunks.flatMap((chunk) => parser.push(chunk));
}

describe("FrameParser", () => {
  it("reads a snapshot, Block changes and done from one chunk", () => {
    expect(parseAll([encoder.encode(stream)])).toEqual(frames);
  });

  it("reads the same frames however the bytes are cut", () => {
    const all = encoder.encode(stream);
    for (let cut = 1; cut < all.length; cut += 1) {
      expect(parseAll([all.slice(0, cut), all.slice(cut)])).toEqual(frames);
    }
  });

  it("reads one byte at a time", () => {
    const all = encoder.encode(stream);
    expect(parseAll(Array.from(all, (byte) => Uint8Array.of(byte)))).toEqual(
      frames,
    );
  });

  it("reads CRLF line ends", () => {
    expect(parseAll([encoder.encode(stream.replaceAll("\n", "\r\n"))])).toEqual(
      frames,
    );
  });

  it("reads a CRLF that a chunk boundary splits", () => {
    const all = encoder.encode(stream.replaceAll("\n", "\r\n"));
    for (let cut = 1; cut < all.length; cut += 1) {
      expect(parseAll([all.slice(0, cut), all.slice(cut)])).toEqual(frames);
    }
  });

  it("holds a frame until its blank line arrives", () => {
    const parser = new FrameParser();
    expect(parser.push(encoder.encode("event: done\ndata: {}\n"))).toEqual([]);
    expect(parser.push(encoder.encode("\n"))).toEqual([
      { event: "done", id: null, data: "{}" },
    ]);
  });

  it("keeps a multi-byte character that a chunk boundary splits", () => {
    const all = encoder.encode("event: block\ndata: café 🔊\n\n");
    for (let cut = 1; cut < all.length; cut += 1) {
      expect(parseAll([all.slice(0, cut), all.slice(cut)])).toEqual([
        { event: "block", id: null, data: "café 🔊" },
      ]);
    }
  });

  it("joins data lines and names a frame without an event message", () => {
    expect(parseAll([encoder.encode("data: a\ndata: b\n\n")])).toEqual([
      { event: "message", id: null, data: "a\nb" },
    ]);
  });
});
