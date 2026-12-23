import { describe, expect, it } from "vitest";
import type { PlayerLog } from "./player";
import { createWebAudioOutput, type ContextLike } from "./webAudioOutput";

/** An AudioContext whose clock moves only when the test says so. */
function fakeContext(sampleRate: number) {
  const started: { at: number; length: number; rate: number }[] = [];
  const sources: {
    onended: ((event: Event) => void) | null;
    stopped: boolean;
  }[] = [];
  const state = { closed: false, rms: 0 };
  const context: ContextLike & { clock: number; outputLatency?: number } = {
    clock: 0,
    get currentTime() {
      return this.clock;
    },
    baseLatency: 0.01,
    destination: {},
    onstatechange: null,
    state: "running",
    createBuffer: (_channels, length, rate) => ({
      copyToChannel: () => {
        started.push({ at: NaN, length, rate });
      },
    }),
    createBufferSource() {
      const source = {
        buffer: null,
        onended: null,
        stopped: false,
        connect: () => undefined,
        start(at: number) {
          const entry = started.at(-1);
          if (entry) {
            entry.at = at;
          }
        },
        stop() {
          this.stopped = true;
        },
      };
      sources.push(source);
      return source;
    },
    createAnalyser: () => ({
      fftSize: 0,
      connect: () => undefined,
      getFloatTimeDomainData: (into) => {
        into.fill(state.rms);
      },
    }),
    resume: () => Promise.resolve(),
    suspend: () => Promise.resolve(),
    close() {
      state.closed = true;
      return Promise.resolve();
    },
  };
  return { context, started, sources, state, sampleRate };
}

describe("createWebAudioOutput", () => {
  it("makes the context at the Narration's rate and hands each Block over at its start time", () => {
    const fake = fakeContext(44100);
    let rate = 0;
    const output = createWebAudioOutput(44100, undefined, (requested) => {
      rate = requested;
      return fake.context;
    });
    output.schedule(
      { samples: new Float32Array(44100), sampleRate: 44100 },
      1.25,
      () => undefined,
    );
    expect(rate).toBe(44100);
    expect(fake.started).toEqual([{ at: 1.25, length: 44100, rate: 44100 }]);
  });

  it("refuses a Block at another rate rather than let the browser resample it", () => {
    const fake = fakeContext(44100);
    const output = createWebAudioOutput(44100, undefined, () => fake.context);
    expect(() =>
      output.schedule(
        { samples: new Float32Array(10), sampleRate: 24000 },
        0,
        () => undefined,
      ),
    ).toThrow("24000 Hz");
    expect(fake.started).toEqual([]);
  });

  it("reports a Block ended through the callback and none after it was stopped", () => {
    const fake = fakeContext(24000);
    const output = createWebAudioOutput(24000, undefined, () => fake.context);
    let ended = 0;
    const handle = output.schedule(
      { samples: new Float32Array(10), sampleRate: 24000 },
      0,
      () => {
        ended += 1;
      },
    );
    handle.stop();
    expect(fake.sources[0]?.stopped).toBe(true);
    expect(fake.sources[0]?.onended).toBeNull();
    expect(ended).toBe(0);
  });

  it("logs a start asked for in the past and a change of the context's state", () => {
    const fake = fakeContext(24000);
    const log: PlayerLog[] = [];
    const output = createWebAudioOutput(
      24000,
      (record) => log.push(record),
      () => fake.context,
    );
    fake.context.clock = 5;
    output.schedule(
      { samples: new Float32Array(10), sampleRate: 24000 },
      4,
      () => undefined,
    );
    fake.context.onstatechange?.(new Event("statechange"));
    expect(log).toEqual([
      { kind: "late", at: 4, clock: 5 },
      { kind: "context", state: "running", clock: 5 },
    ]);
  });

  it("logs the context's output timestamp pair beside each start, when the context has one", () => {
    const fake = fakeContext(24000);
    const log: PlayerLog[] = [];
    const output = createWebAudioOutput(
      24000,
      (record) => log.push(record),
      () => fake.context,
    );
    const block = { samples: new Float32Array(10), sampleRate: 24000 };
    output.schedule(block, 1, () => undefined);
    fake.context.getOutputTimestamp = () => ({
      contextTime: 0.9,
      performanceTime: 1234.5,
    });
    output.schedule(block, 2, () => undefined);
    expect(log).toEqual([
      { kind: "output", at: 2, contextTime: 0.9, performanceTime: 1234.5 },
    ]);
  });

  it("answers the speaker's moment from the context's timestamp pair, or from the two clocks when it has none", () => {
    const fake = fakeContext(24000);
    const output = createWebAudioOutput(24000, undefined, () => fake.context);
    expect(output.outputTimestamp().contextTime).toBe(fake.context.currentTime);

    fake.context.getOutputTimestamp = () => ({ contextTime: 0.9, performanceTime: 1234.5 });
    expect(output.outputTimestamp()).toEqual({ contextTime: 0.9, performanceTime: 1234.5 });

    fake.context.getOutputTimestamp = () => ({ contextTime: 0, performanceTime: 0 });
    expect(output.outputTimestamp().performanceTime).toBeGreaterThan(0);
  });

  it("reads the clock and the output delay from the context, falling back to the base latency", () => {
    const fake = fakeContext(24000);
    const output = createWebAudioOutput(24000, undefined, () => fake.context);
    fake.context.clock = 3.5;
    expect(output.currentTime).toBe(3.5);
    expect(output.outputLatency).toBe(0.01);
    fake.context.outputLatency = 0.04;
    expect(output.outputLatency).toBe(0.04);
  });

  it("reads silence as 0 and a loud signal on the 50 dB scale, and releases the device on close", () => {
    const fake = fakeContext(24000);
    const output = createWebAudioOutput(24000, undefined, () => fake.context);
    expect(output.level()).toBe(0);
    fake.state.rms = 0.5;
    expect(output.level()).toBeCloseTo(0.88, 2);
    output.close();
    expect(fake.state.closed).toBe(true);
  });
});
