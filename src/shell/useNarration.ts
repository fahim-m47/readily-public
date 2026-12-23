import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type { EngineClient, VoiceSelection } from "../engine/types";
import { createNarrationClient } from "../engine/narration/client";
import type { NarrationSummary } from "../engine/wire";
import {
  createPlayer,
  type AudioOutput,
  type Highlight,
  type NarrationApi,
  type Player,
  type PlayerLog,
  type PlayerState,
} from "../player/player";
import { createWebAudioOutput } from "../player/webAudioOutput";
import { logToObserver } from "./playerLog";
import { applyMessage, type Stream } from "./narrationView";

// The data shape of a Narration the shell is playing.
//
// A session is the handle the reader's click made: the player, its audio
// output, and the abort that closes the Engine's event stream. React holds
// that handle and, beside it, only what has no other home: the Engine's
// stream view (the Blocks' text and word times, which the player keeps
// private), the highlight and level sampled on animation frames, the speed
// the reader chose, and the click-to-first-audio time. The player's state is
// read from the player itself and never copied; the phase, position,
// readout and every label are derived from these in `narrationView`.
interface Session {
  player: Player;
  output: AudioOutput;
  abort: AbortController;
  // performance.now() at the reader's click.
  clickedAt: number;
}

export interface NarrationDeps {
  // Opens the audio output at the model's rate. Called inside the click.
  createOutput?: (sampleRate: number, log?: (record: PlayerLog) => void) => AudioOutput;
  // Where the Engine's narration routes are read from.
  narrations?: (client: NarrationHost) => ReturnType<typeof createNarrationClient>;
  // How long to wait before each try at reattaching a dropped event stream.
  reconnectDelaysMs?: number[];
}

// A dropped stream is asked for once a second for as long as the supervisor
// may still be starting a replacement Engine (its 30 second start deadline),
// so sound returns as soon as the Engine is ready and not at the next of a few
// widening retries.
const RECONNECT_DELAYS_MS = Array.from({ length: 30 }, () => 1000);

const wait = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done);
  });

const IDLE: PlayerState = { kind: "idle" };
const noUnsubscribe = () => undefined;

// The two things the hook needs of the Engine client: where it is, and how to
// ask it for a new Narration.
export type NarrationHost = Pick<EngineClient, "endpoint" | "createNarration">;

const defaultNarrations = (client: NarrationHost) =>
  createNarrationClient({ endpoint: client.endpoint });

interface Live {
  // The Engine's id for it, once the Engine has answered.
  narrationId: string | null;
  // The Source as far as it is known: its preview for a stored Narration,
  // until the stream's snapshot brings the whole of it.
  source: string;
  voice: VoiceSelection;
  stream: Stream | null;
  player: Player;
  state: PlayerState;
  highlight: Highlight | null;
  level: number;
  speed: number;
  firstAudioSec: number | null;
  // The Engine's refusal or the stream's failure, in a sentence.
  failure: string | null;
  // Whether the reader has asked to hear it: false for a stored Narration
  // opened paused and not yet played.
  played: boolean;
}

export interface NarrationBinding {
  live: Live | null;
  // The sentence for a Narration that never started, since there is no live
  // session to carry it: the Engine's refusal of the model, say.
  refusal: string | null;
  // Must run inside the reader's click: it opens the audio output and starts
  // the player there, and only then asks the Engine for the Narration.
  start: (source: string, voice: VoiceSelection, sampleRate: number) => void;
  // Opens a stored Narration paused at the place the reader left it. Also
  // inside the click, for the same reason.
  open: (narration: NarrationSummary, sampleRate: number) => void;
  // The narration routes: History reads, deletes and exports through them.
  narrations: ReturnType<typeof createNarrationClient>;
  // Plays the live Narration, and notes the reader has asked to hear it.
  play: () => void;
  close: () => void;
  setSpeed: (speed: number) => void;
}

// The speed the reader keeps across Narrations: what the Engine holds, and how
// to change it.
export interface SavedSpeed { value: number; save: (speed: number) => void }

// What starting a Narration and opening a stored one have in common: the
// output the click opened, the speed, whether to wait for Play, and the id the
// Engine will answer with (a new Narration's arrives after the click).
interface Attach {
  output: AudioOutput;
  id: Promise<string>;
  startPaused: boolean;
  source: string;
  voice: VoiceSelection;
  clickedAt: number;
}

// Wraps the player for one Narration the reader started or opened, and tears it
// down on close, on a new start, and on unmount.
export const useNarration = (
  client: NarrationHost,
  deps: NarrationDeps = {},
  saved: SavedSpeed = { value: 1, save: () => undefined },
): NarrationBinding => {
  const makeOutput = deps.createOutput ?? createWebAudioOutput;
  const narrationsOf = deps.narrations ?? defaultNarrations;
  const delays = deps.reconnectDelaysMs ?? RECONNECT_DELAYS_MS;
  const narrations = useMemo(() => narrationsOf(client), [client, narrationsOf]);
  const [session, setSession] = useState<Session | null>(null);
  const [source, setSource] = useState("");
  const [voiceUsed, setVoiceUsed] = useState<VoiceSelection | null>(null);
  const [stream, setStream] = useState<Stream | null>(null);
  const [frame, setFrame] = useState<{ highlight: Highlight | null; level: number }>({
    highlight: null,
    level: 0,
  });
  const [chosenSpeed, setChosenSpeed] = useState<number | null>(null);
  const speed = chosenSpeed ?? saved.value;
  const [firstAudioSec, setFirstAudioSec] = useState<number | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [narrationId, setNarrationId] = useState<string | null>(null);
  const [played, setPlayed] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const current = useRef<Session | null>(null);

  const player = session?.player;
  const subscribe = useCallback(
    (listener: () => void) => player?.subscribe(listener) ?? noUnsubscribe,
    [player],
  );
  const state = useSyncExternalStore(subscribe, () => player?.state() ?? IDLE);

  const end = useCallback(() => {
    const open = current.current;
    current.current = null;
    if (open === null) return;
    open.abort.abort();
    open.player.close();
    setSession(null);
    setStream(null);
    setFrame({ highlight: null, level: 0 });
    setFirstAudioSec(null);
    setFailure(null);
    setNarrationId(null);
    setPlayed(false);
  }, []);

  useEffect(() => end, [end]);

  // The highlight and the Orb's level are read off the player and the output
  // on animation frames, and set only when they moved. The same frames notice
  // the player has placed its first Block: the time to first audio is from the
  // click to the moment that Block's first sample reaches the speaker, which
  // is its start on the audio clock plus the output latency, mapped to wall
  // time through the output's timestamp pair.
  useEffect(() => {
    if (session === null) return;
    let heard = false;
    let handle = requestAnimationFrame(function sample() {
      const firstSound = heard ? null : session.player.firstSoundAt();
      if (firstSound !== null) {
        heard = true;
        const { contextTime, performanceTime } = session.output.outputTimestamp();
        const wall = performanceTime + (firstSound - contextTime) * 1000;
        setFirstAudioSec((wall - session.clickedAt) / 1000);
      }
      const highlight = session.player.highlight();
      const level = Math.round(session.output.level() * 20) / 20;
      // The player has no highlight while it prepares or buffers; the last
      // word stays so the clock and the text do not snap back to the start.
      setFrame((previous) => {
        const shown = highlight ?? previous.highlight;
        return previous.level === level &&
          previous.highlight?.block === shown?.block &&
          previous.highlight?.word === shown?.word
          ? previous
          : { highlight: shown, level };
      });
      handle = requestAnimationFrame(sample);
    });
    return () => { cancelAnimationFrame(handle); };
  }, [session]);

  // Reads the Narration's event stream into the player until it is done. A
  // stream that drops after the Narration exists is asked for again, since
  // the Engine goes on making a Narration while its stream is open; only when
  // that fails too is the reader told it stopped, and nothing is promised.
  const follow = useCallback(
    async (opened: Session, id: string) => {
      const signal = opened.abort.signal;
      for (let tries = 0; ; tries += 1) {
        try {
          for await (const message of narrations.events(id, signal)) {
            if (current.current !== opened) return;
            tries = 0;
            opened.player.receive(message);
            setStream((previous) => applyMessage(previous, message));
          }
          return;
        } catch (error) {
          if (current.current !== opened) return;
          const delay = delays[tries];
          if (delay === undefined) {
            const reason = error instanceof Error ? error.message : "The Engine stopped.";
            setFailure(`${reason} The rest of this Narration was not made.`);
            return;
          }
          await wait(delay, signal);
          if (current.current !== opened) return;
        }
      }
    },
    [delays, narrations],
  );

  const attach = useCallback(
    (how: Attach) => {
      end();
      setRefusal(null);
      setSource(how.source);
      setVoiceUsed(how.voice);
      // The player must exist inside the click, before the Engine has answered
      // with the Narration's id, so its calls wait on it.
      const api: NarrationApi = {
        fetchBlock: async (block, at) =>
          narrations.api(await how.id).fetchBlock(block, at),
        moveCursor: async (cursor) => narrations.api(await how.id).moveCursor(cursor),
      };
      const opened: Session = {
        player: createPlayer({
          output: how.output,
          api,
          speed,
          startPaused: how.startPaused,
          log: logToObserver,
        }),
        output: how.output,
        abort: new AbortController(),
        clickedAt: how.clickedAt,
      };
      current.current = opened;
      setSession(opened);
      setPlayed(!how.startPaused);
      if (!how.startPaused) opened.player.play();
      void (async () => {
        let id: string;
        try {
          id = await how.id;
        } catch (error) {
          if (current.current !== opened) return;
          // A refused start leaves nothing to show but the sentence.
          end();
          setRefusal(error instanceof Error ? error.message : "The Narration failed.");
          return;
        }
        if (current.current !== opened) return;
        setNarrationId(id);
        await follow(opened, id);
      })();
    },
    [end, follow, narrations, speed],
  );

  const start = useCallback<NarrationBinding["start"]>(
    (text, voice, sampleRate) => {
      const clickedAt = performance.now();
      attach({
        output: makeOutput(sampleRate, logToObserver),
        id: client.createNarration(text, voice),
        startPaused: false,
        source: text,
        voice,
        clickedAt,
      });
    },
    [attach, client, makeOutput],
  );

  const open = useCallback<NarrationBinding["open"]>(
    (narration, sampleRate) => {
      attach({
        output: makeOutput(sampleRate, logToObserver),
        id: Promise.resolve(narration.id),
        startPaused: true,
        source: narration.sourcePreview,
        voice: { modelId: narration.model, voiceId: narration.voice },
        clickedAt: performance.now(),
      });
    },
    [attach, makeOutput],
  );

  const play = useCallback(() => {
    setPlayed(true);
    current.current?.player.play();
  }, []);

  const setSpeed = useCallback(
    (next: number) => {
      setChosenSpeed(next);
      current.current?.player.setSpeed(next);
      saved.save(next);
    },
    [saved],
  );

  const live: Live | null =
    session === null || voiceUsed === null
      ? null
      : {
          narrationId,
          source: stream?.source ?? source,
          voice: voiceUsed,
          stream,
          player: session.player,
          state,
          highlight: frame.highlight,
          level: frame.level,
          speed,
          firstAudioSec,
          failure,
          played,
        };

  return { live, refusal, start, open, narrations, play, close: end, setSpeed };
};
