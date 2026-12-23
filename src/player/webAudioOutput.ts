import type {
  AudioOutput,
  BlockSamples,
  OutputTimestamp,
  PlayerLog,
  Scheduled,
} from "./player";

/** The part of an AudioBuffer the output fills. */
interface BufferLike {
  copyToChannel(source: Float32Array, channel: number): void;
}

/** The part of an AudioBufferSourceNode the output drives. */
interface SourceLike {
  buffer: BufferLike | null;
  onended: ((event: Event) => void) | null;
  connect(destination: unknown): unknown;
  start(when: number): void;
  stop(): void;
}

/** The part of an AnalyserNode the output reads its level from. */
interface AnalyserLike {
  fftSize: number;
  connect(destination: unknown): unknown;
  getFloatTimeDomainData(into: Float32Array<ArrayBuffer>): void;
}

/**
 * The part of an AudioContext the output uses. A real AudioContext fits it, and
 * the output's test drives a fake whose clock moves only when told to.
 */
export interface ContextLike {
  readonly currentTime: number;
  readonly baseLatency: number;
  readonly destination: unknown;
  onstatechange: ((event: Event) => void) | null;
  readonly state: string;
  createBuffer(
    channels: number,
    length: number,
    sampleRate: number,
  ): BufferLike;
  createBufferSource(): SourceLike;
  createAnalyser(): AnalyserLike;
  resume(): Promise<void>;
  suspend(): Promise<void>;
  close(): Promise<void>;
  /** Not every WebKit offers it. */
  getOutputTimestamp?(): { contextTime?: number; performanceTime?: number };
}

// Silence at -50 dB, as the audition's orb reads it, so both orbs share a scale.
const LEVEL_FLOOR_DB = -50;

function loudness(rms: number): number {
  return rms <= 0
    ? 0
    : Math.min(1, Math.max(0, 1 - (20 * Math.log10(rms)) / LEVEL_FLOOR_DB));
}

function contextAt(sampleRate: number): ContextLike {
  return new AudioContext({ sampleRate });
}

/**
 * How far the sound the clock has reached is from the speaker, in seconds.
 * WebKit may not offer `outputLatency`, so `baseLatency` stands in.
 */
function latencyOf(context: ContextLike): number {
  const reported: unknown = Reflect.get(context, "outputLatency");
  return typeof reported === "number" && reported > 0
    ? reported
    : context.baseLatency;
}

/**
 * One reading of the audio clock against the page's own: the context time that
 * is at the speaker at that `performance.now()` moment. Taken from the
 * context's output timestamp pair where it reports one, and from the two clocks
 * read together where it does not (WebKit answers zeros until audio has run).
 */
function timestampOf(context: ContextLike): OutputTimestamp {
  const reported = context.getOutputTimestamp?.();
  const { contextTime, performanceTime } = reported ?? {};
  return typeof contextTime === "number" &&
    typeof performanceTime === "number" &&
    performanceTime > 0
    ? { contextTime, performanceTime }
    : { contextTime: context.currentTime, performanceTime: performance.now() };
}

/**
 * Hands one Block to the context to start at `at` on its clock. The Block must
 * be at the context's own rate, which the caller has checked.
 */
function scheduleOn(
  context: ContextLike,
  analyser: AnalyserLike,
  block: BlockSamples,
  at: number,
  onEnded: () => void,
  log: ((record: PlayerLog) => void) | undefined,
): Scheduled {
  const buffer = context.createBuffer(
    1,
    block.samples.length,
    block.sampleRate,
  );
  buffer.copyToChannel(block.samples, 0);
  const source = context.createBufferSource();
  source.buffer = buffer;
  source.connect(analyser);
  source.onended = () => {
    onEnded();
  };
  if (at < context.currentTime) {
    log?.({ kind: "late", at, clock: context.currentTime });
  }
  const stamp = context.getOutputTimestamp?.();
  if (stamp?.contextTime !== undefined && stamp.performanceTime !== undefined) {
    log?.({
      kind: "output",
      at,
      contextTime: stamp.contextTime,
      performanceTime: stamp.performanceTime,
    });
  }
  source.start(at);
  return {
    stop() {
      source.onended = null;
      source.stop();
    },
  };
}

/**
 * The player's audio output on Web Audio. The context is made at the Narration's
 * own model rate and every Block is a buffer at that same rate, so WebKit never
 * resamples (its own conversion cost about 3.4 dB at 6 to 16 kHz). Make it
 * inside the click that starts playback: that is what lets the context run.
 * `log` hears each late start, the context's output timestamp pair beside
 * each start (to line the schedule up with a recording), and each change of
 * the context's state.
 */
export function createWebAudioOutput(
  sampleRate: number,
  log?: (record: PlayerLog) => void,
  makeContext: (sampleRate: number) => ContextLike = contextAt,
): AudioOutput {
  const context = makeContext(sampleRate);
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  analyser.connect(context.destination);
  const frame = new Float32Array(analyser.fftSize);
  context.onstatechange = () => {
    log?.({
      kind: "context",
      state: context.state,
      clock: context.currentTime,
    });
  };

  return {
    get currentTime() {
      return context.currentTime;
    },
    get outputLatency() {
      return latencyOf(context);
    },
    outputTimestamp() {
      return timestampOf(context);
    },
    level() {
      analyser.getFloatTimeDomainData(frame);
      let sum = 0;
      for (const sample of frame) {
        sum += sample * sample;
      }
      return loudness(Math.sqrt(sum / frame.length));
    },
    schedule(block, at, onEnded) {
      if (block.sampleRate !== sampleRate) {
        throw new Error(
          `A ${String(block.sampleRate)} Hz Block cannot join a ${String(sampleRate)} Hz Narration.`,
        );
      }
      return scheduleOn(context, analyser, block, at, onEnded, log);
    },
    suspend: () => context.suspend(),
    resume: () => context.resume(),
    close() {
      context.onstatechange = null;
      context.close().catch(() => undefined);
    },
  };
}
