import type { Readout } from "./narrationView";

// The measurements readout for the Narration being played, read off its event
// stream and the player. The throughput is the audio each ready Block holds
// per second the Engine took to make it; the time to first audio is this
// session's, from the click to the first sample reaching the speaker.
export default function Diagnostics({ readout, speed }: {
  readout: Readout | null;
  speed: number;
}) {
  return <section className="diagnostics" aria-label="Diagnostics">
    <h3>Diagnostics</h3>
    {!readout ? <p>Start a Narration to see measurements.</p> : <>
      <dl className="diagnostics__metrics">
        <div><dt>Generation throughput</dt><dd>{readout.audioSecondsPerSecond === null ? "Waiting for generation" : `${readout.audioSecondsPerSecond.toFixed(2)} seconds audio / second`}</dd></div>
        <div><dt>Ready ahead</dt><dd>{readout.readyAheadSec.toFixed(1)} seconds at {speed}×</dd></div>
        <div><dt>Preparing</dt><dd>{readout.making === null ? "Nothing" : `Block ${String(readout.making + 1)}`}</dd></div>
        <div><dt>Blocks</dt><dd>{readout.blocks} / {readout.failed} failed</dd></div>
        <div><dt>Time to first audio</dt><dd>{readout.firstAudioSec === null ? "Waiting for audio" : `${readout.firstAudioSec.toFixed(2)} seconds`}</dd></div>
      </dl>
      <p className="setting__note">Measurements cover this playback run.</p>
    </>}
  </section>;
}
