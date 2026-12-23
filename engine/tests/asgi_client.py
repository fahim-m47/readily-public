"""A client that calls an ASGI app in-process, with no socket.

Starlette's TestClient buffers a whole response, so it cannot follow a stream
that stays open while the test acts on it. This runs the app on its own event
loop thread, answers ordinary requests as a response, and hands a stream's
lines out as they are sent, so a test can close one half way through.
"""

import asyncio
import json as jsonlib
import queue
import threading
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

Scope = dict[str, Any]
Message = dict[str, Any]

STREAM_TIMEOUT = 10.0


@dataclass
class Response:
    status_code: int
    headers: dict[str, str]
    content: bytes

    @property
    def is_success(self) -> bool:
        return 200 <= self.status_code < 300

    # Any, not JsonValue: a test reads the wire body by key and asserts what it
    # finds, so the body is dynamic by design.
    def json(self) -> Any:
        return jsonlib.loads(self.content)


class AsgiClient:
    def __init__(self, app: Callable[..., Any], headers: dict[str, str]) -> None:
        self.app = app
        self.headers = headers
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)
        self.loop.close()

    def scope(
        self,
        method: str,
        path: str,
        params: Mapping[str, object] | None,
        headers: Mapping[str, str] | None,
    ) -> Scope:
        merged = {"host": "127.0.0.1", **self.headers, **(headers or {})}
        return {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": "&".join(
                f"{key}={value}" for key, value in (params or {}).items()
            ).encode(),
            "headers": [(k.lower().encode(), v.encode()) for k, v in merged.items()],
            "server": ("127.0.0.1", 80),
            "client": ("127.0.0.1", 50000),
        }

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Mapping[str, object] | None = None,
        params: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Response:
        body = b"" if json is None else jsonlib.dumps(json).encode()
        extra = {} if json is None else {"content-type": "application/json"}
        scope = self.scope(method, path, params, {**extra, **(headers or {})})
        return asyncio.run_coroutine_threadsafe(
            self.call(scope, body), self.loop
        ).result(timeout=STREAM_TIMEOUT * 3)

    def get(
        self,
        path: str,
        *,
        params: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Response:
        return self.request("GET", path, params=params, headers=headers)

    def post(self, path: str, *, json: Mapping[str, object] | None = None) -> Response:
        return self.request("POST", path, json=json)

    def patch(self, path: str, *, json: Mapping[str, object] | None = None) -> Response:
        return self.request("PATCH", path, json=json)

    def delete(self, path: str) -> Response:
        return self.request("DELETE", path)

    async def call(self, scope: Scope, body: bytes) -> Response:
        sent = False
        status = 0
        headers: dict[str, str] = {}
        chunks: list[bytes] = []

        async def receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(3600)
            return {"type": "http.disconnect"}

        async def send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers.update(
                    {k.decode().lower(): v.decode() for k, v in message["headers"]}
                )
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await self.app(scope, receive, send)
        return Response(status, headers, b"".join(chunks))

    @contextmanager
    def stream(
        self, path: str, method: str = "GET"
    ) -> Generator[tuple[int, Iterator[str]]]:
        """The status and the lines of a response as they arrive. Leaving the
        block disconnects, as a closed connection would."""
        lines: queue.Queue[str | None] = queue.Queue()
        status: queue.Queue[int] = queue.Queue()
        disconnect = asyncio.Event()
        asked = False

        async def receive() -> Message:
            nonlocal asked
            if not asked:
                asked = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message: Message) -> None:
            if message["type"] == "http.response.start":
                status.put(message["status"])
            elif message["type"] == "http.response.body":
                for line in message.get("body", b"").decode().splitlines():
                    lines.put(line)

        async def run() -> None:
            try:
                await self.app(self.scope(method, path, None, None), receive, send)
            finally:
                lines.put(None)

        future = asyncio.run_coroutine_threadsafe(run(), self.loop)

        def iterate() -> Iterator[str]:
            while (line := lines.get(timeout=STREAM_TIMEOUT)) is not None:
                yield line

        try:
            yield status.get(timeout=STREAM_TIMEOUT), iterate()
        finally:
            self.loop.call_soon_threadsafe(disconnect.set)
            future.result(timeout=STREAM_TIMEOUT)
