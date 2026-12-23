"""Stand-ins for the network behind the guarded fetch of "Open link", shared
by the tests of the fetch itself and of the route a link goes through.

`FakeWeb` fakes the resolver and the connection at the module's seams and
records what the fetch asked of them; `LocalServer` runs `http.client`
itself against a server thread on the loopback interface.
"""

import socket
import threading
from collections.abc import Callable

from readily_engine.download.link import _CheckedConnection, fetch_page

PUBLIC = "93.184.215.14"


class FakeResponse:
    def __init__(
        self,
        status: int = 200,
        headers: dict[str, str] | None = None,
        body: bytes = b"<p>Tide</p>",
    ) -> None:
        self.status = status
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}
        self.body = body
        self.read_bytes = 0
        declared = self.headers.get("Content-Length")
        self.length = int(declared) if declared is not None else None

    def getheader(self, name: str, default: str | None = None) -> str | None:
        return self.headers.get(name, default)

    def read1(self, amount: int) -> bytes:
        chunk = self.body[self.read_bytes : self.read_bytes + amount]
        self.read_bytes += len(chunk)
        if self.length is not None:
            self.length -= len(chunk)
        return chunk

    def close(self) -> None:
        pass


class FakeWeb:
    """Answers each connection with the next response, and remembers who
    was connected to and what was asked."""

    def __init__(
        self,
        *responses: FakeResponse,
        addresses: dict[str, list[str]] | None = None,
    ) -> None:
        self.responses = list(responses)
        self.addresses = addresses or {}
        self.connections: list[tuple[str, str, int]] = []
        self.requests: list[tuple[str, str, dict[str, str]]] = []

    def resolve(self, host: str, port: int) -> list[str]:
        if host not in self.addresses:
            raise OSError("no such host")
        return self.addresses[host]

    def connect(self, host: str, address: str, port: int, deadline: float) -> "FakeWeb":
        self.connections.append((host, address, port))
        return self

    def request(self, method: str, url: str, *, headers: dict[str, str]) -> None:
        self.requests.append((method, url, headers))

    def getresponse(self) -> FakeResponse:
        return self.responses.pop(0)

    def close(self) -> None:
        pass

    def fetch(self, url: str):
        return fetch_page(url, resolve=self.resolve, connect=self.connect)


def web(*responses: FakeResponse, **addresses: list[str]) -> FakeWeb:
    return FakeWeb(
        *responses,
        addresses={"example.com": [PUBLIC], **addresses},
    )


class NoTLS:
    """Stands in for the fetch's TLS context where the server is the loopback
    one, which has no certificate: the socket goes through unwrapped."""

    def wrap_socket(self, sock: socket.socket, server_hostname: str) -> socket.socket:
        return sock


class LocalServer:
    """A loopback server that answers its one connection the way `serve`
    says, reached through the fetch's own connection class and standing in
    for a public host at the resolver seam."""

    def __init__(self, serve: Callable[[socket.socket], None]) -> None:
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.answer, args=(serve,), daemon=True).start()

    def answer(self, serve: Callable[[socket.socket], None]) -> None:
        with self.listener, self.listener.accept()[0] as client:
            try:
                request = b""
                while b"\r\n\r\n" not in request:
                    request += client.recv(4096)
                serve(client)
            except OSError:
                pass

    def resolve(self, host: str, port: int) -> list[str]:
        return [PUBLIC]

    def connect(
        self, host: str, address: str, port: int, deadline: float
    ) -> _CheckedConnection:
        connection = _CheckedConnection(host, "127.0.0.1", self.port, deadline)
        connection.tls = NoTLS()  # pyright: ignore[reportAttributeAccessIssue] -- NoTLS stands in for an SSLContext
        return connection

    def fetch(self, url: str):
        return fetch_page(url, resolve=self.resolve, connect=self.connect)
