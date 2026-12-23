import { useCallback, useEffect, useRef, useState } from "react";
import type { Connection, EngineClient } from "./types";

// A screen's live view of the Engine, plus the one thing it can ask for.
export interface EngineBinding {
  connection: Connection;
  // The last request that failed, as a sentence, and only ever the newest
  // one. Cleared by the next request. Connection failures live on
  // `connection`, not here.
  actionError: string | null;
  // Run a request from an event handler that must not wait. Resolves
  // `true` when the Engine took it and `false` when it failed, the failure
  // landing on `actionError` unless a newer request has since replaced it.
  request: (action: () => Promise<unknown>) => Promise<boolean>;
  // Start the Engine over after the supervisor gave up. The only action
  // here that is about the connection, and the only one worth offering
  // while `connection` is failed.
  retry: () => void;
}

// The Engine's connection, kept up by the one `watch` loop this screen owns.
const useConnection = (client: EngineClient) => {
  const [connection, setConnection] = useState<Connection>({
    state: "starting",
    detail: "launching",
  });

  useEffect(() => {
    const controller = new AbortController();

    void client
      .watch({ onConnection: setConnection }, controller.signal)
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        setConnection({
          state: "failed",
          message:
            error instanceof Error ? error.message : "The Engine disconnected.",
        });
      });

    return () => { controller.abort(); };
  }, [client]);

  return connection;
};

// Binds a screen to one EngineClient for the life of the component.
//
// The single subscription is deliberate: `watch` is a reconnecting loop that
// owns the Engine's port and token. Every component that needs Engine state
// calls this once, at the top, and passes what it needs down.
export const useEngine = (client: EngineClient): EngineBinding => {
  const connection = useConnection(client);
  const [actionError, setActionError] = useState<string | null>(null);
  // Which request is still the current one. Every request takes the next
  // number, and only the holder of the newest may publish a failure. Two
  // requests are in flight whenever a reader presses twice, and the Engine
  // answers them in whatever order it finishes them — an older rejection
  // landing last would report a refusal the reader has already moved past.
  const latest = useRef(0);

  const request = useCallback((action: () => Promise<unknown>) => {
    const ticket = (latest.current += 1);
    setActionError(null);
    return action().then(
      () => true,
      (error: unknown) => {
        if (ticket === latest.current) {
          setActionError(
            error instanceof Error ? error.message : "The Engine request failed.",
          );
        }
        return false;
      },
    );
  }, []);

  const retry = useCallback(() => {
    void request(() => client.retryEngine());
  }, [client, request]);

  return { connection, actionError, request, retry };
};
