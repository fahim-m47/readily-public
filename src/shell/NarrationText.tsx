import { Fragment, memo, useEffect, useMemo, useRef } from "react";
import type { Highlight } from "../player/player";
import type { BlockInfo, Cursor, Word } from "../engine/wire";
import type { Stream } from "./narrationView";
import { sourceText } from "./source";

export interface NarrationTextProps {
  stream: Stream | null;
  // Shown whole until the Engine's snapshot arrives.
  source: string;
  highlight: Highlight | null;
  // Move the playhead to a word, or to the start of a Block not made yet.
  onSeek: (cursor: Cursor) => void;
}

// A trackpad click can drag a single character, so one held character
// still counts as a click rather than a selection.
const holdsSelection = () => (window.getSelection()?.toString().length ?? 0) > 1;

// The Narration being played, as its Source cut into the Engine's Blocks. Each
// Block is cut from where the last one ended, so the whitespace between two
// Blocks goes to the Block that follows and the text stays identical to the
// Source the reader pasted. The words a reader can click, and the one that is
// highlighted, are the Blocks' own word ranges and times; a Block that could
// not be made is marked in the text.
//
// The Source is rendered as text nodes through React's own escaping and never
// handed to the raw-HTML escape hatch (threat model B4, `.semgrep`).
export default function NarrationText({ stream, source, highlight, onSeek }: NarrationTextProps) {
  const text = useMemo(() => sourceText(stream?.source ?? source), [stream?.source, source]);
  const reading = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const element = reading.current;
    if (element === null || !("scrollIntoView" in element)) return;
    const reduced = "matchMedia" in window && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    element.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
  }, [highlight?.block, highlight?.word]);

  const blocks = stream?.blocks ?? [];
  const failed = blocks.filter((block) => block.state.kind === "failed").length;
  let from = 0;
  const parts = blocks.map((block) => {
    const piece = (
      <Block
        key={block.n}
        block={block}
        from={from}
        text={text.slice(from, block.end)}
        word={highlight?.block === block.n ? highlight.word : null}
        played={highlight !== null && block.n < highlight.block}
        reading={highlight?.block === block.n ? reading : undefined}
        onSeek={onSeek}
      />
    );
    from = block.end;
    return piece;
  });
  const rest = stream === null ? "" : text.slice(from);

  return (
    <article className="opened" aria-label="Opened Narration">
      {failed > 0 && (
        <p className="opened__gaps">
          {failed === 1
            ? "One passage could not be read and was skipped."
            : `${String(failed)} passages could not be read and were skipped.`}{" "}
          They are marked in the text.
        </p>
      )}
      <p className="opened__source">
        {stream === null ? source : parts}
        {rest}
      </p>
    </article>
  );
}

interface BlockProps {
  block: BlockInfo;
  from: number;
  text: string;
  word: number | null;
  played: boolean;
  reading: React.RefObject<HTMLButtonElement | null> | undefined;
  onSeek: (cursor: Cursor) => void;
}

// Memoized so a highlight that moves re-renders only the Block it left and
// the Block it entered.
const Block = memo(function Block({ block, from, text, word, played, reading, onSeek }: BlockProps) {
  const className = `opened__block${played ? " opened__block--played" : ""}`;
  const points = useMemo(() => Array.from(text), [text]);
  const { state } = block;
  if (state.kind === "failed") {
    return (
      <span className={className}>
        <mark className="opened__skipped" title="Skipped — this could not be read">
          <span className="visually-hidden">Start of skipped text: </span>
          {text}
          <span className="visually-hidden"> End of skipped text.</span>
        </mark>
      </span>
    );
  }
  if (state.kind !== "ready") {
    // Not made yet: a click starts the Engine on this Block next, and the
    // player waits at its start.
    return (
      <span className={className}>
        <button
          className="opened__block opened__block--seekable"
          title="Make this part next and play from its start"
          onClick={() => {
            if (!holdsSelection()) onSeek({ block: block.n, offsetSec: 0 });
          }}
          type="button"
        >
          <span className="opened__words">{text}</span>
        </button>
      </span>
    );
  }

  const { runs, tail } = cutWords(points, state.words, from);
  return (
    <span className={className}>
      {runs.map(({ gap, text: spoken, index, entry }) => (
        <Fragment key={index}>
          {gap}
          <button
            className="opened__block opened__block--seekable"
            aria-current={index === word ? "true" : undefined}
            ref={index === word ? reading : undefined}
            title={entry.measured ? "Play from this word" : "Play from near this word"}
            onClick={() => {
              if (!holdsSelection()) onSeek({ block: block.n, offsetSec: entry.startSec });
            }}
            type="button"
          >
            <span className="opened__words">{spoken}</span>
          </button>
        </Fragment>
      ))}
      {tail}
    </span>
  );
});

// A Block's text cut at its words: the text before each word, the word, and what
// is left after the last. Word ranges are the Engine's, so they are clamped to
// run forward and never overlap.
const cutWords = (points: readonly string[], words: readonly Word[], from: number) => {
  let at = 0;
  const runs = words.map((entry, index) => {
    const start = Math.max(entry.start - from, at);
    const end = Math.max(entry.end - from, start);
    const run = {
      gap: points.slice(at, start).join(""),
      text: points.slice(start, end).join(""),
      index,
      entry,
    };
    at = end;
    return run;
  });
  return { runs, tail: points.slice(at).join("") };
};
