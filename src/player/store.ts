/**
 * A value that tells its subscribers when it changes. Setting a value equal
 * (by its JSON) to the one held tells no one, so a state that is re-asked every
 * second stays quiet until something in it moves.
 */
export class Store<T> {
  private readonly listeners = new Set<(value: T) => void>();

  constructor(private held: T) {}

  get(): T {
    return this.held;
  }

  set(next: T): void {
    if (JSON.stringify(this.held) === JSON.stringify(next)) {
      return;
    }
    this.held = next;
    for (const listener of this.listeners) {
      listener(next);
    }
  }

  subscribe(listener: (value: T) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  /** Drops every subscriber. */
  clear(): void {
    this.listeners.clear();
  }
}

/** A once-a-second call that runs while the player waits or plays; starting twice runs one. */
export class Ticker {
  private timer: ReturnType<typeof setInterval> | null = null;

  constructor(
    private readonly tick: () => void,
    private readonly everyMs: number,
  ) {}

  start(): void {
    this.timer ??= setInterval(this.tick, this.everyMs);
  }

  stop(): void {
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }
}
