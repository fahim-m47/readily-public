/** One server-sent event frame: its `event:` name, `id:` and joined `data:` lines. */
export interface Frame {
  event: string;
  id: string | null;
  data: string;
}

/** Splits one line into its field and value, dropping the single space after the colon. */
function fieldOf(line: string): [string, string] {
  const colon = line.indexOf(":");
  if (colon === -1) {
    return [line, ""];
  }
  const value = line.slice(colon + 1);
  return [line.slice(0, colon), value.startsWith(" ") ? value.slice(1) : value];
}

/** The frame a block of lines makes; null when it carries no data. */
function frameOf(block: string): Frame | null {
  const fields = block
    .split("\n")
    .filter((line) => line !== "" && !line.startsWith(":"))
    .map(fieldOf);
  const data = fields
    .filter(([field]) => field === "data")
    .map(([, value]) => value);
  if (data.length === 0) {
    return null;
  }
  const last = (name: string): string | null =>
    fields.filter(([field]) => field === name).at(-1)?.[1] ?? null;
  return {
    event: last("event") ?? "message",
    id: last("id"),
    data: data.join("\n"),
  };
}

/**
 * Turns the stream's bytes into frames, whatever way the network cut them. Feed
 * each chunk to `push`; a frame comes out when its blank line has arrived. A
 * multi-byte character split across chunks is held until it is whole. Comment
 * lines and frames with no data are dropped.
 */
export class FrameParser {
  private readonly decoder = new TextDecoder();
  private pending = "";

  push(chunk: Uint8Array): Frame[] {
    const text = this.pending + this.decoder.decode(chunk, { stream: true });
    // A chunk may end between the \r and \n of one line end, so that \r waits.
    const held = text.endsWith("\r") ? "\r" : "";
    const blocks = text
      .slice(0, text.length - held.length)
      .replaceAll("\r\n", "\n")
      .split("\n\n");
    this.pending = (blocks.pop() ?? "") + held;
    return blocks.flatMap((block) => frameOf(block) ?? []);
  }
}
