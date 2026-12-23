"""The one way the tools open a URL: https, and redirects that stay on it.
The corpora are public downloads, and nothing here has any business on
another scheme."""

import urllib.request
from collections.abc import Mapping
from http.client import HTTPMessage, HTTPResponse
from typing import IO, override


class HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only while it stays on https, for `open_https`."""

    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not newurl.startswith("https://"):
            raise ValueError(f"refusing a redirect off https: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_https(url: str, headers: Mapping[str, str] | None = None) -> HTTPResponse:
    """Open `url`, which must be https, following redirects only on https."""
    if not url.startswith("https://"):
        raise ValueError(f"refusing a non-https URL: {url}")
    request = urllib.request.Request(url, headers=dict(headers or {}))  # noqa: S310 -- https checked above, and redirects held to it
    return urllib.request.build_opener(HttpsOnlyRedirects).open(request)
