import { describe, expect, it } from "vitest";
import { decodeWav } from "./wav";

/** A mono PCM WAV file of `bits` width holding the integer samples given. */
function wavOf(
  bits: 16 | 24,
  rate: number,
  values: number[],
  withList = false,
): ArrayBuffer {
  const width = bits / 8;
  const data = values.length * width;
  const list = withList ? 12 : 0;
  const buffer = new ArrayBuffer(44 + list + data);
  const view = new DataView(buffer);
  const text = (at: number, value: string) => {
    for (let i = 0; i < value.length; i += 1) {
      view.setUint8(at + i, value.charCodeAt(i));
    }
  };
  text(0, "RIFF");
  view.setUint32(4, 36 + list + data, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * width, true);
  view.setUint16(32, width, true);
  view.setUint16(34, bits, true);
  let at = 36;
  if (withList) {
    text(at, "LIST");
    view.setUint32(at + 4, 4, true);
    at += 12;
  }
  text(at, "data");
  view.setUint32(at + 4, data, true);
  values.forEach((value, i) => {
    const place = at + 8 + i * width;
    if (bits === 16) {
      view.setInt16(place, value, true);
    } else {
      view.setUint8(place, value & 0xff);
      view.setUint8(place + 1, (value >> 8) & 0xff);
      view.setUint8(place + 2, (value >> 16) & 0xff);
    }
  });
  return buffer;
}

describe("decodeWav", () => {
  it("reads 24-bit samples at the file's own rate", () => {
    const wav = decodeWav(
      wavOf(24, 44100, [0, 0x400000, -0x400000, 0x7fffff, -0x800000]),
    );
    expect(wav.sampleRate).toBe(44100);
    expect(Array.from(wav.samples)).toEqual([
      0,
      0.5,
      -0.5,
      0x7fffff / 0x800000,
      -1,
    ]);
  });

  it("reads 16-bit samples", () => {
    const wav = decodeWav(wavOf(16, 24000, [0, 16384, -16384, -32768]));
    expect(wav.sampleRate).toBe(24000);
    expect(Array.from(wav.samples)).toEqual([0, 0.5, -0.5, -1]);
  });

  it("skips a chunk it does not know before the audio", () => {
    const wav = decodeWav(wavOf(24, 24000, [0x400000], true));
    expect(Array.from(wav.samples)).toEqual([0.5]);
  });

  it("refuses bytes that are not a WAV file", () => {
    expect(() => decodeWav(new ArrayBuffer(64))).toThrow("not a WAV");
  });
});
