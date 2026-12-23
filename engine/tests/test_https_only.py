"""The tools' https opener, against a fake server rather than the network."""

import io

# Only urllib's handlers and reply type: the test answers every request
# in-process, so nothing leaves the machine.
import urllib.request  # nosemgrep: engine-no-egress-outside-download
import urllib.response  # nosemgrep: engine-no-egress-outside-download
from email.message import Message

import pytest
from https_only import open_https


class _Reply(urllib.response.addinfourl):
    """A reply with the reason phrase urllib reads off a real one."""

    msg = ""


def _redirect_to_http(
    _handler: urllib.request.HTTPSHandler, req: urllib.request.Request
) -> _Reply:
    """An https server that redirects every request off https."""
    headers = Message()
    headers["Location"] = "http://corpus.example/clip.zip"
    return _Reply(io.BytesIO(b""), headers, req.full_url, 302)


def _serve(_handler: urllib.request.HTTPHandler, req: urllib.request.Request) -> _Reply:
    """An http server that serves anything."""
    return _Reply(io.BytesIO(b"clip"), Message(), req.full_url, 200)


def test_a_download_redirected_off_https_is_refused(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", _redirect_to_http)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", _serve)

    with pytest.raises(ValueError, match="refusing a redirect off https"):
        open_https("https://corpus.example/clip.zip")
