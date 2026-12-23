/** A decoded Block file: mono samples in -1 to 1 at the file's own rate. */
export interface Wav {
  samples: Float32Array;
  sampleRate: number;
}

interface Format {
  tag: number;
  channels: number;
  sampleRate: number;
  bits: number;
}

const PCM = 1;
const FLOAT = 3;
const EXTENSIBLE = 0xfffe;

function tagAt(view: DataView, at: number): string {
  return String.fromCharCode(
    view.getUint8(at),
    view.getUint8(at + 1),
    view.getUint8(at + 2),
    view.getUint8(at + 3),
  );
}

/** The format code, read from the sub-format of an extensible header. */
function tagOf(view: DataView, at: number): number {
  const tag = view.getUint16(at, true);
  return tag === EXTENSIBLE && view.byteLength >= at + 26
    ? view.getUint16(at + 24, true)
    : tag;
}

function formatAt(view: DataView, at: number): Format {
  return {
    tag: tagOf(view, at),
    channels: view.getUint16(at + 2, true),
    sampleRate: view.getUint32(at + 4, true),
    bits: view.getUint16(at + 14, true),
  };
}

/** One sample of `bits` width at `at`, as -1 to 1. */
function sampleAt(view: DataView, at: number, format: Format): number {
  if (format.tag === FLOAT) {
    return view.getFloat32(at, true);
  }
  switch (format.bits) {
    case 16:
      return view.getInt16(at, true) / 0x8000;
    case 24:
      return (view.getInt16(at + 1, true) * 256 + view.getUint8(at)) / 0x800000;
    case 32:
      return view.getInt32(at, true) / 0x80000000;
    default:
      throw new Error(
        `Unsupported WAV sample width: ${String(format.bits)} bits.`,
      );
  }
}

/**
 * Decodes a RIFF/WAVE file of 16-, 24- or 32-bit PCM (or 32-bit float). Only
 * the first channel is kept: the Engine writes mono. The context runs at the
 * file's rate, so decodeAudioData would not resample either; this decoder stays
 * until the VM shows whether the browser's own reads these formats.
 */
export function decodeWav(bytes: ArrayBuffer): Wav {
  const view = new DataView(bytes);
  if (
    view.byteLength < 12 ||
    tagAt(view, 0) !== "RIFF" ||
    tagAt(view, 8) !== "WAVE"
  ) {
    throw new Error("The Block is not a WAV file.");
  }
  let format: Format | null = null;
  let at = 12;
  while (at + 8 <= view.byteLength) {
    const size = view.getUint32(at + 4, true);
    const body = at + 8;
    const tag = tagAt(view, at);
    if (tag === "fmt ") {
      format = formatAt(view, body);
    } else if (tag === "data" && format !== null) {
      return readData(
        view,
        body,
        Math.min(size, view.byteLength - body),
        format,
      );
    }
    at = body + size + (size % 2);
  }
  throw new Error("The Block's WAV file has no audio.");
}

function readData(
  view: DataView,
  start: number,
  length: number,
  format: Format,
): Wav {
  if (format.tag !== PCM && format.tag !== FLOAT) {
    throw new Error(`Unsupported WAV format ${String(format.tag)}.`);
  }
  if (format.channels < 1 || ![16, 24, 32].includes(format.bits)) {
    throw new Error("The Block's WAV file has an unusable format.");
  }
  const width = format.bits / 8;
  const stride = width * format.channels;
  const samples = new Float32Array(Math.floor(length / stride));
  for (let i = 0; i < samples.length; i += 1) {
    samples[i] = sampleAt(view, start + i * stride, format);
  }
  return { samples, sampleRate: format.sampleRate };
}
