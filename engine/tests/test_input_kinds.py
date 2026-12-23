"""From a Source a reader opened to its first Block, and from a link to the
page the webview reads.

`src/shell/inputKinds.test.ts` turns each committed fixture in
`fixtures/inputs/` (a PDF, an EPUB, a Word file and a web page) into the
Source text in `<kind>.source.txt`. These tests take that same text through
the real Engine, with only the model's audio faked, and check the first Block
a reader hears first. A link's page also goes through the real fetch and its
route, with only the network stood in for.
"""

from pathlib import Path

import pytest
from conftest import AUTH, TOKEN, idle_narrations
from fastapi.testclient import TestClient
from link_fakes import LocalServer, web
from narration_harness import block_text, engine, narrate, run_to_done, snapshot

from readily_engine.server.app import create_app

INPUTS = Path(__file__).parents[2] / "fixtures" / "inputs"


@pytest.mark.parametrize(
    ("kind", "first_block"),
    [
        # A PDF has no title, so the first line is the first sentence; a
        # line the page wrapped is one sentence's words.
        ("pdf", "Mara climbed the lighthouse stairs every evening at dusk."),
        # The others open with the title or chapter heading as a paragraph.
        ("docx", "The Lantern Keeper"),
        ("epub", "Chapter One"),
        ("page", "The Lantern Keeper"),
    ],
)
def test_the_first_block_of_an_opened_source_is_where_its_text_begins(
    kind: str, first_block: str, tmp_path: Path
) -> None:
    source = (INPUTS / f"{kind}.source.txt").read_text(encoding="utf-8").rstrip()

    with engine(tmp_path) as eng:
        narration_id = narrate(eng, source)
        run_to_done(eng, narration_id)
        blocks = snapshot(eng, narration_id).blocks

        assert block_text(source, blocks[0]) == first_block
        assert eng.synthesizer.texts[0] == first_block


def test_a_page_comes_through_the_fetch_as_the_bytes_the_webview_reads() -> None:
    page = (INPUTS / "lantern.html").read_bytes()
    body = (
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
        b"Connection: close\r\nContent-Length: %d\r\n\r\n" % len(page)
    ) + page
    server = LocalServer(lambda client: client.sendall(body))
    app = create_app(narrations=idle_narrations(), token=TOKEN, fetch_link=server.fetch)

    response = TestClient(app).post(
        "/v1/sources/fetch", json={"url": "https://example.com/lantern"}, headers=AUTH
    )

    assert response.status_code == 200
    assert response.content == page
    assert response.headers["content-type"] == "text/html; charset=utf-8"


@pytest.mark.parametrize(
    ("url", "addresses", "sentence"),
    [
        # No such host: a link that has died.
        ("https://gone.example.com/", {}, "The page could not be reached."),
        # A name that points inside the reader's own network is refused.
        (
            "https://intranet.example.com/",
            {"intranet.example.com": ["192.168.1.20"]},
            "Only public https pages can be read.",
        ),
    ],
)
def test_a_link_that_cannot_be_read_gets_a_sentence_a_reader_understands(
    url: str, addresses: dict[str, list[str]], sentence: str
) -> None:
    app = create_app(
        narrations=idle_narrations(),
        token=TOKEN,
        fetch_link=web(**addresses).fetch,
    )

    response = TestClient(app).post(
        "/v1/sources/fetch", json={"url": url}, headers=AUTH
    )

    assert response.status_code >= 400
    assert response.json()["error"]["message"] == sentence
