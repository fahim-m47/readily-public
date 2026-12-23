import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { NarrationClient } from "../engine/narration/client";
import type { StreamMessage } from "../engine/wire";
import { FakeOutput } from "../player/harness.testing";
import { useNarration } from "./useNarration";

afterEach(cleanup);

const VOICE = { modelId: "kokoro:82m", voiceId: "af_heart" };

const SNAPSHOT: StreamMessage = {
  event: "snapshot",
  data: {
    narration: {
      id: "n-1",
      source: "The sea.",
      model: VOICE.modelId,
      voice: VOICE.voiceId,
      controls: {},
      createdAt: "2026-01-01T00:00:00Z",
      cursor: { block: 0, offsetSec: 0 },
    },
    blocks: [{ n: 0, start: 0, end: 8, boundary: "paragraph", state: { kind: "pending" } }],
  },
};

// A Narration client whose event stream the test writes to and can fail.
const bench = (reconnectDelaysMs: number[] | "default" = []) => {
  const output = new FakeOutput();
  const messages: (StreamMessage | Error)[] = [];
  const reads: AbortSignal[] = [];
  let wake: () => void = () => undefined;
  const narrations: NarrationClient = {
    async *events(_id, signal) {
      reads.push(signal);
      signal.addEventListener("abort", () => {
        wake();
      });
      while (!signal.aborted) {
        const next = messages.shift();
        if (next instanceof Error) throw next;
        if (next === undefined) {
          await new Promise<void>((resolve) => {
            wake = resolve;
          });
        } else {
          yield next;
        }
      }
    },
    api: () => ({
      fetchBlock: () => new Promise(() => undefined),
      moveCursor: () => Promise.resolve(),
    }),
    list: () => Promise.resolve([]),
    remove: () => Promise.resolve(),
    exportNarration: () => Promise.resolve("/x.wav"),
  };
  const createNarration = vi.fn(() => Promise.resolve("n-1"));
  const hook = renderHook(() =>
    useNarration(
      { endpoint: () => ({ port: 1, token: "t" }), createNarration },
      { createOutput: () => output, narrations: () => narrations, ...(reconnectDelaysMs === "default" ? {} : { reconnectDelaysMs }) },
    ),
  );
  return {
    output,
    reads,
    createNarration,
    hook,
    send: (message: StreamMessage | Error) => {
      messages.push(message);
      wake();
    },
  };
};

test("starting opens the output in the click, asks the Engine, and follows its stream", async () => {
  const t = bench();

  act(() => {
    t.hook.result.current.start("The sea.", VOICE, 24000);
  });
  expect(t.hook.result.current.live?.source).toBe("The sea.");
  await waitFor(() => expect(t.reads).toHaveLength(1));
  act(() => {
    t.send(SNAPSHOT);
  });

  await waitFor(() => expect(t.hook.result.current.live?.stream?.blocks).toHaveLength(1));
  expect(t.hook.result.current.live?.narrationId).toBe("n-1");
  expect(t.createNarration).toHaveBeenCalledWith("The sea.", VOICE);
});

test("closing before the stream is read leaves nothing open and nothing read", async () => {
  const t = bench();
  act(() => {
    t.hook.result.current.start("The sea.", VOICE, 24000);
  });

  act(() => {
    t.hook.result.current.close();
  });

  expect(t.hook.result.current.live).toBeNull();
  expect(t.output.closed).toBe(true);
  await new Promise((resolve) => setTimeout(resolve, 10));
  expect(t.reads.every((signal) => signal.aborted)).toBe(true);
});

test("a stream that fails says so in the Engine's words and keeps what was made", async () => {
  const t = bench();
  act(() => {
    t.hook.result.current.start("The sea.", VOICE, 24000);
  });
  await waitFor(() => expect(t.reads).toHaveLength(1));
  act(() => {
    t.send(SNAPSHOT);
    t.send(new Error("The Engine stopped."));
  });

  await waitFor(() =>
    expect(t.hook.result.current.live?.failure).toBe(
      "The Engine stopped. The rest of this Narration was not made.",
    ),
  );
  expect(t.hook.result.current.live?.stream?.blocks).toHaveLength(1);
});

test("an Engine that refuses the Narration leaves only its sentence", async () => {
  const t = bench();
  t.createNarration.mockRejectedValueOnce(new Error("No Voice Model is installed."));

  act(() => {
    t.hook.result.current.start("The sea.", VOICE, 24000);
  });

  await waitFor(() => expect(t.hook.result.current.refusal).toBe("No Voice Model is installed."));
  expect(t.hook.result.current.live).toBeNull();
  expect(t.output.closed).toBe(true);
});

// The supervisor may still be starting a replacement Engine for about 30
// seconds after the old one died, and the default schedule asks again about
// once a second for that long.
test("a stream that dropped is asked for every second for 30 seconds, then the reader is told", async () => {
  vi.useFakeTimers();
  try {
    const t = bench("default");
    act(() => {
      t.hook.result.current.start("The sea.", VOICE, 24000);
    });
    await act(() => vi.advanceTimersByTimeAsync(0));
    t.send(SNAPSHOT);
    for (let i = 0; i < 40; i += 1) t.send(new Error("The Engine stopped."));

    await act(() => vi.advanceTimersByTimeAsync(20_000));
    expect(t.reads.length).toBeGreaterThanOrEqual(20);
    expect(t.hook.result.current.live?.failure).toBeNull();

    await act(() => vi.advanceTimersByTimeAsync(9_000));
    expect(t.hook.result.current.live?.failure).toBeNull();

    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(t.hook.result.current.live?.failure).toBe(
      "The Engine stopped. The rest of this Narration was not made.",
    );
  } finally {
    vi.useRealTimers();
  }
});

test("a stream that comes back after 20 seconds carries the Narration on without a word of failure", async () => {
  vi.useFakeTimers();
  try {
    const t = bench("default");
    act(() => {
      t.hook.result.current.start("The sea.", VOICE, 24000);
    });
    await act(() => vi.advanceTimersByTimeAsync(0));
    t.send(SNAPSHOT);
    for (let i = 0; i < 20; i += 1) t.send(new Error("The Engine stopped."));

    await act(() => vi.advanceTimersByTimeAsync(20_500));
    t.send(SNAPSHOT);
    await act(() => vi.advanceTimersByTimeAsync(1_000));

    expect(t.hook.result.current.live?.failure).toBeNull();
    expect(t.hook.result.current.live?.stream?.blocks).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
});
