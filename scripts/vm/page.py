"""Reads and drives the Readily webview through WebKitGTK's own remote inspector.

The app is started with WEBKIT_INSPECTOR_HTTP_SERVER=127.0.0.1:PORT (see run.sh). WebKitGTK then
serves its inspector protocol over a websocket for every web view, in a release build too, so this
needs no driver and no change to the app. Standard library only.

    page = Page.connect(9222)
    page.eval("document.title")      # the value of a JavaScript expression, as JSON
    page.eval_async("await fetch(...)")  # an expression that may await
"""
import base64
import json
import os
import socket
import struct
import time
import urllib.request


class Closed(Exception):
    pass


class _Socket:
    def __init__(self, host, port, path):
        self.sock = socket.create_connection((host, port), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        head = b""
        while b"\r\n\r\n" not in head:
            head += self.sock.recv(1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise Closed(head)
        self.buf = b""

    def send(self, text):
        data = text.encode()
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            head = bytes([0x81, 0x80 | n])
        elif n < 65536:
            head = bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
        else:
            head = bytes([0x81, 0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _take(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise Closed("socket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        message = b""
        while True:
            b0, b1 = self._take(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._take(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._take(8))[0]
            payload = self._take(n)
            opcode = b0 & 0xF
            if opcode == 8:
                raise Closed("closed by the app")
            if opcode in (9, 10):
                continue
            message += payload
            if b0 & 0x80:
                return message.decode()


class Page:
    def __init__(self, ws, target):
        self.ws, self.target, self.next_id = ws, target, 10

    @classmethod
    def connect(cls, port, timeout=60):
        """Waits for the app's web view to be inspectable, then attaches to it."""
        deadline = time.time() + timeout
        while True:
            try:
                html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3).read().decode()
                marker = "window.location.host + '/socket/"
                if marker in html:
                    path = "/socket/" + html.split(marker)[1].split("'")[0]
                    ws = _Socket("127.0.0.1", port, path)
                    target = None
                    while target is None:
                        msg = json.loads(ws.recv())
                        if msg.get("method") == "Target.targetCreated":
                            target = msg["params"]["targetInfo"]["targetId"]
                    return cls(ws, target)
            except (OSError, Closed):
                pass
            if time.time() > deadline:
                raise TimeoutError("the web view is not inspectable")
            time.sleep(0.5)

    def _call(self, method, params):
        self.next_id += 1
        mine = self.next_id
        inner = json.dumps({"id": mine, "method": method, "params": params})
        self.ws.send(json.dumps({"id": mine + 100000, "method": "Target.sendMessageToTarget",
                                 "params": {"targetId": self.target, "message": inner}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("method") != "Target.dispatchMessageFromTarget":
                continue
            reply = json.loads(msg["params"]["message"])
            if reply.get("id") == mine:
                return reply

    def eval(self, expression):
        reply = self._call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        if "error" in reply:
            raise RuntimeError(reply["error"])
        result = reply["result"]
        if result.get("wasThrown"):
            raise RuntimeError(result["result"].get("description", result))
        return result["result"].get("value")

    def eval_async(self, body):
        """Runs an async function body and returns what it returns."""
        reply = self._call("Runtime.evaluate", {
            "expression": f"(async () => {{ {body} }})()", "returnByValue": True, "awaitPromise": True})
        if "error" in reply:
            raise RuntimeError(reply["error"])
        result = reply["result"]
        if result.get("wasThrown"):
            raise RuntimeError(result["result"].get("description", result))
        return result["result"].get("value")


if __name__ == "__main__":
    import sys
    page = Page.connect(int(os.environ.get("INSPECTOR_PORT", "9222")), timeout=10)
    print(json.dumps(page.eval(sys.argv[1])))
