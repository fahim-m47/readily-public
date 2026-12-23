import type { Cursor, StreamMessage } from "../engine/wire";
import { Blocks } from "./blocks";
import { Chain, type Lengths } from "./chain";
import type { FetchedBlock, Highlight, Player, PlayerDeps, PlayerState } from "./player";
import { Store, Ticker } from "./store";
import { wordAt } from "./timeline";

/** Seconds of audio kept scheduled ahead of the audio clock. */
const LOOKAHEAD = 30;
const TICK_MS = 1000;

/**
 * The state machine behind `createPlayer`. What sounds is a Chain on the audio
 * clock, and the playhead is read back from the clock, so a late timer never
 * moves it. `epoch` is bumped whenever the scheduled audio is thrown away,
 * which makes every fetch still in flight discard itself.
 */
export class Session implements Player {
  private readonly store = new Store<PlayerState>({ kind: "idle" });
  private readonly blocks = new Blocks();
  private haveSnapshot = false;
  private position: Cursor = { block: 0, offsetSec: 0 };
  private speed: number;
  private playNowHeld = false;
  private closed = false;

  private readonly chain: Chain;
  private nextBlock = 0;
  private nextOffset = 0;
  private epoch = 0;
  /** The epoch a fill is running in, so one abandoned by a seek never blocks the next. */
  private filling: number | null = null;
  /** True once the reader has chosen a position, which a late snapshot must not undo. */
  private moved = false;
  /** True while paused with the chain still scheduled on the suspended clock. */
  private resumable = false;
  /** The last cursor sent. */
  private reported: Cursor = { block: 0, offsetSec: 0 };
  private readonly ticker = new Ticker(() => {
    this.evaluate();
  }, TICK_MS);

  constructor(private readonly deps: PlayerDeps) {
    this.speed = deps.speed;
    this.chain = new Chain(deps.output, deps.log);
  }

  state(): PlayerState {
    return this.store.get();
  }

  subscribe(listener: (state: PlayerState) => void): () => void {
    return this.store.subscribe(listener);
  }

  receive(message: StreamMessage): void {
    if (this.closed) {
      return;
    }
    this.blocks.apply(message, Date.now());
    if (message.event === "snapshot" && !this.haveSnapshot) {
      if (!this.moved) this.position = message.data.narration.cursor;
      this.reported = this.position;
      this.haveSnapshot = true;
      if (this.deps.startPaused === true && this.state().kind === "idle") this.publishPaused();
    }
    this.evaluate();
  }

  play(): void {
    if (this.closed) return;
    this.guard(this.deps.output.resume());
    this.begin();
  }

  playNow(): void {
    this.playNowHeld = true;
    this.play();
  }

  pause(): void {
    if (this.closed) return;
    switch (this.state().kind) {
      case "playing":
        // Where the sound the reader has heard stops, as the highlight shows.
        this.position =
          this.chain.at(this.deps.output.outputLatency) ?? this.here();
        this.resumable = true;
        break;
      case "preparing":
      case "buffering":
        break;
      case "idle":
      case "paused":
      case "ended":
      case "failed":
        return;
    }
    this.ticker.stop();
    this.guard(this.deps.output.suspend());
    this.publishPaused();
    this.report(this.position);
  }

  seek(target: Cursor): void {
    if (this.closed) return;
    this.discard();
    this.moved = true;
    this.position = this.blocks.seekLanding(target);
    this.report(this.position);
    this.afterMove();
  }

  setSpeed(speed: number): void {
    if (this.closed || speed === this.speed) return;
    this.speed = speed;
    switch (this.state().kind) {
      case "playing":
        this.position = this.here();
        this.start();
        break;
      case "paused":
        this.discard();
        break;
      case "preparing":
      case "buffering":
        this.evaluate();
        break;
      case "idle":
      case "ended":
      case "failed":
        break;
    }
  }

  firstSoundAt = (): number | null => this.chain.firstSound();

  highlight(): Highlight | null {
    switch (this.state().kind) {
      case "playing": {
        const at = this.chain.at(this.deps.output.outputLatency);
        return at === null ? null : wordAt(this.blocks.records, at);
      }
      case "paused":
        return wordAt(this.blocks.records, this.position);
      case "idle":
      case "preparing":
      case "buffering":
      case "ended":
      case "failed":
        return null;
    }
  }

  close(): void {
    if (this.closed) {
      return;
    }
    if (this.state().kind !== "idle" && this.haveSnapshot) {
      this.report(this.here());
    }
    this.closed = true;
    this.discard();
    this.ticker.stop();
    this.deps.output.close();
    this.store.clear();
    this.store.set({ kind: "idle" });
  }

  private publishPaused(): void {
    this.store.set({
      kind: "paused",
      block: this.position.block,
      offsetSeconds: this.position.offsetSec,
    });
  }

  private fail(error: unknown): void {
    if (this.closed) return;
    // A later play or seek starts from where the playhead was.
    this.position = this.here();
    this.discard();
    this.ticker.stop();
    this.store.set({
      kind: "failed",
      message: error instanceof Error ? error.message : "Playback failed.",
    });
  }

  /** Runs a call whose outcome nothing waits on, and fails the player if it throws. */
  private guard(call: Promise<unknown>): void {
    call.catch((error: unknown) => {
      this.fail(error);
    });
  }

  /**
   * Where the playhead is: read off the audio clock while playing. Once the
   * clock has run past all audio and the finished Blocks are dropped, it is
   * the place last sent.
   */
  private here(): Cursor {
    return this.state().kind === "playing"
      ? (this.chain.at() ?? this.reported)
      : this.position;
  }

  /** Each tick of a playing Narration sends the playhead, unless it has not moved. */
  private reportMoved(): void {
    const at = this.here();
    const { block, offsetSec } = this.reported;
    if (at.block !== block || at.offsetSec !== offsetSec) this.report(at);
  }

  /** A lost cursor only costs the position a resume would land on. */
  private report(cursor: Cursor): void {
    this.reported = cursor;
    if (this.haveSnapshot) this.deps.api.moveCursor(cursor).catch(() => undefined);
  }

  /** Throws away the scheduled audio and every fetch still in flight. */
  private discard(): void {
    this.chain.clear();
    this.resumable = false;
    this.epoch += 1;
  }

  /** What `play` does from each state. */
  private begin(): void {
    switch (this.state().kind) {
      case "idle":
      case "failed":
        this.retry();
        break;
      case "ended":
        this.position = { block: 0, offsetSec: 0 };
        this.wait("preparing");
        break;
      case "paused":
        this.resumeFromPause();
        break;
      case "preparing":
      case "buffering":
        this.evaluate();
        break;
      case "playing":
        break;
    }
  }

  /** Play from paused runs the start rule; the audio left on the clock is kept if it passes. */
  private resumeFromPause(): void {
    const { positionReady, ahead } = this.blocks.assess(
      this.position,
      this.speed,
    );
    if (this.resumable && positionReady && (this.playNowHeld || ahead)) {
      this.resumable = false;
      this.store.set({ kind: "playing", block: this.position.block });
      this.ticker.start();
      void this.fill();
      return;
    }
    this.discard();
    this.wait("preparing");
  }

  /** After a seek: waiting where playing, still paused where paused. */
  private afterMove(): void {
    switch (this.state().kind) {
      case "playing":
      case "preparing":
      case "buffering":
        this.wait("preparing");
        break;
      case "ended":
      case "paused":
        this.publishPaused();
        break;
      case "idle":
        break;
      case "failed":
        this.retry();
        break;
    }
  }

  /**
   * Starts again from the position after a failure of the reader's making, on
   * their next play or seek. A Narration the Engine failed whole stays failed.
   */
  private retry(): void {
    if (this.blocks.failure() === null) {
      this.wait("preparing");
    }
  }

  /** Reacts to an event or a tick, whatever the state. */
  private evaluate(): void {
    const message = this.blocks.failure();
    const kind = this.state().kind;
    if (message !== null && kind !== "failed") {
      this.fail(new Error(message));
      return;
    }
    switch (kind) {
      case "preparing":
      case "buffering":
        this.wait(kind);
        break;
      case "playing":
        this.keepFed();
        this.reportMoved();
        break;
      case "idle":
      case "paused":
      case "ended":
      case "failed":
        break;
    }
  }

  /** Tops up the lookahead; also the safety net for an `onended` that was lost or came during a pause. */
  private keepFed(): void {
    this.chain.prune();
    void this.fill();
    if (this.filling === null && this.chain.drained()) {
      this.runDry();
    }
  }

  /** The start rule: asked on every event and every second while waiting. */
  private wait(kind: "preparing" | "buffering"): void {
    this.ticker.start();
    if (!this.haveSnapshot) {
      this.store.set({
        kind,
        block: this.position.block,
        readySeconds: 0,
        etaSeconds: null,
      });
      return;
    }
    const landed = this.blocks.landing(this.position);
    if (landed === null) {
      this.finish();
      return;
    }
    this.position = landed;
    const a = this.blocks.assess(this.position, this.speed);
    if (a.positionReady && (this.playNowHeld || a.ahead)) {
      this.start();
      return;
    }
    this.store.set({
      kind,
      block: this.position.block,
      readySeconds: a.readySeconds,
      etaSeconds: a.etaSeconds,
    });
  }

  /** Plays from `position`: a fresh chain on the audio clock. */
  private start(): void {
    this.discard();
    this.nextBlock = this.position.block;
    this.nextOffset = this.position.offsetSec;
    this.store.set({ kind: "playing", block: this.position.block });
    this.ticker.start();
    void this.fill();
  }

  /** The Narration is over: a replay, and the cursor the Engine keeps, start from the top. */
  private finish(): void {
    this.discard();
    this.ticker.stop();
    this.position = { block: 0, offsetSec: 0 };
    this.report(this.position);
    this.store.set({ kind: "ended" });
  }

  /** The next Block to schedule, when it is made and the lookahead is not yet full. */
  private wanted(): (Lengths & { block: number }) | null {
    return this.chain.aheadSeconds() >= LOOKAHEAD
      ? null
      : this.blocks.nextReady(this.nextBlock);
  }

  private live(epoch: number): boolean {
    return this.epoch === epoch && this.state().kind === "playing";
  }

  /** Schedules Blocks after the last one until the lookahead is full or one is not made. */
  private async fill(): Promise<void> {
    const epoch = this.epoch;
    if (this.filling === epoch) {
      return;
    }
    this.filling = epoch;
    try {
      for (
        let todo = this.wanted();
        todo !== null && this.live(epoch);
        todo = this.wanted()
      ) {
        const speed = this.speed;
        const fetched = await this.deps.api.fetchBlock(todo.block, speed);
        if (this.live(epoch)) {
          this.placeFetched(todo, speed, fetched);
        }
      }
      this.endIfDry(epoch);
    } catch (error: unknown) {
      // Audio still on the clock keeps playing: the next second's tick asks
      // for the Block again, and only a chain that has run out fails.
      if (this.epoch === epoch && this.chain.drained()) {
        this.fail(error);
      }
    } finally {
      if (this.filling === epoch) {
        this.filling = null;
      }
      if (this.epoch !== epoch) {
        void this.fill();
      }
    }
  }

  /** Schedules a fetched Block after the last one, and enters it when the one before had already ended. */
  private placeFetched(todo: Lengths & { block: number }, speed: number, fetched: FetchedBlock): void {
    this.nextBlock = todo.block + 1;
    const offset = this.nextOffset;
    this.nextOffset = 0;
    const dry = this.chain.drained();
    this.chain.place(todo.block, speed, fetched, todo, offset, (id) => {
      this.slotEnded(id);
    });
    if (dry) this.enter(todo.block);
  }

  /** A seek to a Block's very end places nothing: the Block is over already. */
  private endIfDry(epoch: number): void {
    if (this.live(epoch) && this.chain.drained()) this.runDry();
  }

  private slotEnded(id: number): void {
    const slot = this.chain.ended(id);
    if (slot === null || this.state().kind !== "playing") {
      return;
    }
    const following = this.chain.after(id);
    if (following !== null) {
      this.enter(following);
      this.chain.prune();
      void this.fill();
      return;
    }
    if (this.filling !== this.epoch) {
      this.runDry();
    }
  }

  /** Nothing is left on the clock: the Narration ended, or the next Block is not made yet. */
  private runDry(): void {
    const block = this.blocks.firstPlayable(this.nextBlock);
    if (block === null) {
      this.finish();
      return;
    }
    this.discard();
    this.position = { block, offsetSec: 0 };
    this.wait("buffering");
  }

  /** The playhead moved on to a Block: tell the reader and the Engine. */
  private enter(block: number): void {
    this.store.set({ kind: "playing", block });
    if (block !== this.reported.block) this.report({ block, offsetSec: 0 });
  }
}
