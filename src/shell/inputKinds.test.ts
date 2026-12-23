// What a reader gets from each kind of input Readily opens: the PDF, EPUB or
// Word file they drop, or the link they open, read by the real parser on the
// committed fixture in `fixtures/inputs/`. Only the three things outside the
// webview are stood in for: pdf.js's worker thread (jsdom has none), the
// unzip's worker, and the Engine's network fetch, which answers with the
// fixture page as the Engine's own route would.
//
// Each Source is compared with `<kind>.source.txt` beside its fixture. The
// Engine's side of the hand-over, from that text to the first Block, is
// `engine/tests/test_input_kinds.py` reading the same files.
import { expect, test, vi } from "vitest";
import { readyClient } from "../engine/client.testing";
import { readSourceFile, readSourceLink } from "./importSource";

import docx from "../../fixtures/inputs/lantern.docx?url&inline";
import epub from "../../fixtures/inputs/lantern.epub?url&inline";
import page from "../../fixtures/inputs/lantern.html?url&inline";
import pdf from "../../fixtures/inputs/lantern.pdf?url&inline";
import noText from "../../fixtures/inputs/no-text.pdf?url&inline";
import docxSource from "../../fixtures/inputs/docx.source.txt?raw";
import epubSource from "../../fixtures/inputs/epub.source.txt?raw";
import pageSource from "../../fixtures/inputs/page.source.txt?raw";
import pdfSource from "../../fixtures/inputs/pdf.source.txt?raw";

// pdf.js parses in-thread here: `readPdf` opens its own Worker for pdf.js to
// talk to, which jsdom cannot provide, so the worker pdf.js is handed is its
// own fallback (the same code, run on this thread).
vi.stubGlobal("Worker", class { terminate() {} });
vi.mock("pdfjs-dist/legacy/build/pdf.mjs", async (importOriginal) => {
  const actual = await importOriginal<typeof import("pdfjs-dist/legacy/build/pdf.mjs")>();
  return { ...actual, PDFWorker: { create: () => new actual.PDFWorker() } };
});

// A fixture's bytes, from the data URL Vite inlines it as.
const bytesOf = async (dataUrl: string) => (await fetch(dataUrl)).arrayBuffer();
const upload = async (name: string, dataUrl: string) => new File([await bytesOf(dataUrl)], name);

test("a PDF opens as the text on its pages", async () => {
  expect(await readSourceFile(await upload("lantern.pdf", pdf))).toEqual({ ok: true, text: pdfSource.trimEnd() });
});

test("a PDF with no text in it says so, and why that happens", async () => {
  expect(await readSourceFile(await upload("no-text.pdf", noText))).toEqual({
    ok: false,
    reason: "no-text.pdf has no text in it. It may be a scan, which holds pictures of pages rather than text.",
  });
});

test("an EPUB opens as its chapters in reading order", async () => {
  expect(await readSourceFile(await upload("lantern.epub", epub))).toEqual({ ok: true, text: epubSource.trimEnd() });
});

test("a Word file opens as its paragraphs", async () => {
  expect(await readSourceFile(await upload("lantern.docx", docx))).toEqual({ ok: true, text: docxSource.trimEnd() });
});

// A client over a ready Engine whose network answers `reply`.
const engineAnswering = async (reply: () => Response | Promise<Response>) => {
  const { client, ready } = readyClient(async () => reply());
  await ready;
  return client;
};

test("a link opens as the article on its page, without the navigation and footer around it", async () => {
  const client = await engineAnswering(
    async () => new Response(await bytesOf(page), { headers: { "Content-Type": "text/html; charset=utf-8" } }),
  );
  expect(await readSourceLink("https://example.com/lantern", client.fetchPage)).toEqual({
    ok: true,
    text: pageSource.trimEnd(),
  });
});

test("a link that cannot be reached says so in the Engine's sentence", async () => {
  const client = await engineAnswering(() =>
    Response.json(
      { error: { version: 1, code: "link_unreachable", message: "The page could not be reached." } },
      { status: 502 },
    ),
  );
  expect(await readSourceLink("https://gone.example.com/", client.fetchPage)).toEqual({
    ok: false,
    reason: "The page could not be reached.",
  });
});
