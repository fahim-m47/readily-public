/**
 * The Engine's own message for a response that is not OK: the sentence in its
 * error envelope, else its body as sent, else the status when the body is empty.
 */
export function refusalError(status: number, body: string): Error {
  if (body === "") {
    return new Error(`The Engine answered ${String(status)}.`);
  }
  try {
    const parsed: unknown = JSON.parse(body);
    if (
      typeof parsed === "object" &&
      parsed !== null &&
      "error" in parsed &&
      typeof parsed.error === "object" &&
      parsed.error !== null &&
      "message" in parsed.error &&
      typeof parsed.error.message === "string"
    ) {
      return new Error(parsed.error.message);
    }
  } catch {
    // Not JSON: the body is the message.
  }
  return new Error(body);
}

function reasonOf(signal: AbortSignal): Error {
  return signal.reason instanceof Error
    ? signal.reason
    : new Error("The event stream was stopped.");
}

/**
 * What has arrived of `xhr`'s response text, as a byte stream: `pass` hands
 * on the part not yet given. Cancelling the stream aborts the request.
 */
function arrivalsOf(xhr: XMLHttpRequest) {
  const encoder = new TextEncoder();
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(started) {
      controller = started;
    },
    cancel() {
      xhr.abort();
    },
  });
  let given = 0;
  const pass = (): void => {
    const text = xhr.responseText;
    if (text.length > given) {
      controller.enqueue(encoder.encode(text.slice(given)));
      given = text.length;
    }
  };
  return { body, controller, pass };
}

/**
 * Opens a request (a GET unless `method` says otherwise) and gives its body as it arrives, read with XMLHttpRequest. The
 * narration client reads its event stream this way rather than with fetch:
 * WebKitGTK's fetch body stream can hold bytes the page has already received
 * until more arrive, which on an event stream is the Engine's next message,
 * seconds later. XMLHttpRequest hands the page each arrival when it comes.
 *
 * Resolves with the body once the response's headers say it is OK; rejects
 * with the Engine's own message when they do not. Aborting `signal` ends the
 * request and errors the body; cancelling the body ends the request.
 */
export function openStream(
  url: string,
  headers: Record<string, string>,
  signal: AbortSignal,
  method: "GET" | "POST" = "GET",
): Promise<ReadableStream<Uint8Array>> {
  const xhr = new XMLHttpRequest();
  const { body, controller, pass } = arrivalsOf(xhr);
  return new Promise((resolve, reject) => {
    let opened = false;
    const fail = (error: Error): void => {
      if (opened) {
        controller.error(error);
      } else {
        reject(error);
      }
    };
    // WebKit fires readystatechange on every arrival, unthrottled. An aborted
    // request reads as status 0.
    xhr.onreadystatechange = () => {
      if (xhr.readyState < XMLHttpRequest.HEADERS_RECEIVED || xhr.status === 0) {
        return;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        if (xhr.readyState === XMLHttpRequest.DONE) {
          reject(refusalError(xhr.status, xhr.responseText));
        }
        return;
      }
      opened = true;
      resolve(body);
      pass();
      if (xhr.readyState === XMLHttpRequest.DONE) {
        controller.close();
      }
    };
    xhr.onerror = () => {
      fail(new Error("The Engine could not be reached."));
    };
    const abort = (): void => {
      fail(reasonOf(signal));
      xhr.abort();
    };
    if (signal.aborted) {
      abort();
      return;
    }
    signal.addEventListener("abort", abort, { once: true });
    xhr.onloadend = () => {
      signal.removeEventListener("abort", abort);
    };
    xhr.open(method, url);
    for (const [name, value] of Object.entries(headers)) {
      xhr.setRequestHeader(name, value);
    }
    xhr.send();
  });
}
