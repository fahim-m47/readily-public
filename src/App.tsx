import { useEffect, useMemo, useRef, useState } from "react";
import type { EngineClient } from "./engine/types";
import type { ExportFormat, NarrationSummary, Overrides } from "./engine/wire";
import { useNarration, type NarrationDeps } from "./shell/useNarration";
import NarrationText from "./shell/NarrationText";
import {
  cursorAt,
  phaseOf,
  positionSec,
  readoutOf,
  totalSec,
  waitAnnouncement,
  waitLine,
} from "./shell/narrationView";
import { useEngine } from "./engine/useEngine";
import CatalogSheet from "./shell/CatalogSheet";
import Composer from "./shell/Composer";
import FirstRunScreen from "./shell/FirstRunScreen";
import HistoryRows from "./shell/HistoryRows";
import NarrationStatus from "./shell/NarrationStatus";
import PlayerBar, { type Transport } from "./shell/PlayerBar";
import ExportMenu from "./shell/ExportMenu";
import { AudioLines, Plus } from "lucide-react";
import Sidebar, { SidebarToggle } from "./shell/Sidebar";
import StopPrompt from "./shell/StopPrompt";
import UpdatePrompt from "./shell/UpdatePrompt";
import SettingsSheet from "./shell/SettingsSheet";
import ModelMenu from "./shell/ModelMenu";
import VoiceCarousel from "./shell/VoiceCarousel";
import { orbIdentity } from "./shell/orb/identity";
import { useCatalog } from "./shell/useCatalog";
import { useControls } from "./shell/useControls";
import { useDownloads } from "./shell/useDownloads";
import { useFirstRun } from "./shell/useFirstRun";
import { useHistory } from "./shell/useHistory";
import { useUpdate } from "./shell/useUpdate";
import { useSettings } from "./shell/useSettings";
import { useVoice } from "./shell/useVoice";
import { sourceText } from "./shell/source";
import { describeSelection } from "./shell/voice";
import { describeConnection, describePlayback } from "./shell/lifecycle";
import "./App.css";

// The presets before a Voice Model is chosen, held once so they do not look
// new every render.
const NO_PRESETS: Overrides = {};

// Enough of a Source to know which Narration the stop prompt means: the
// sidebar row's title, cut to fit a sentence. Cut by code points, never
// between an emoji's surrogate halves.
const firstWords = (title: string) => {
  const text = sourceText(title);
  return text.length <= 48 ? title : `${text.slice(0, 48).trimEnd()}…`;
};

// The title strip's version: the Source's first six words, so the title
// never runs the width of the window. A narrow window cuts it shorter still.
const titleWords = (title: string) => {
  const words = title.split(" ");
  return words.length <= 6 ? title : `${words.slice(0, 6).join(" ")}…`;
};

export default function App({
  client,
  narrationDeps,
}: {
  client: EngineClient;
  // Where the output and the narration routes come from; the real ones unless a test gives its own.
  narrationDeps?: NarrationDeps;
}) {
  const [text, setText] = useState("");
  const [browsing, setBrowsing] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  // Where the reader asked to go while a Narration was still being
  // generated, waiting on their answer to the prompt.
  const [pending, setPending] = useState<(() => void) | null>(null);
  // A stop the prompt has asked for and the Engine has not answered yet.
  const [stopping, setStopping] = useState(false);
  // What the last Export answered: where the file went, or why not.
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const engine = useEngine(client);
  const settings = useSettings(client, engine.connection.state === "ready");
  const { request } = engine;
  const { change } = settings;
  // The saved Playback Speed: 1 until the Engine has answered.
  const savedSpeed = settings.settings?.speed ?? 1;
  const saved = useMemo(
    () => ({
      value: savedSpeed,
      save: (speed: number) => { void request(() => change({ speed })); },
    }),
    [savedSpeed, request, change],
  );
  const narration = useNarration(client, narrationDeps, saved);
  const history = useHistory(
    narration.narrations,
    engine.connection.state === "ready",
    `${narration.live?.narrationId ?? ""}:${String(narration.live?.stream?.done === true)}`,
  );
  const catalog = useCatalog(client, engine);
  const downloads = useDownloads(client, catalog);
  const voice = useVoice(settings);
  const chosenModel =
    catalog.entries?.find((entry) => entry.id === voice.selection?.modelId) ?? null;
  const controls = useControls(settings, voice.selection, chosenModel?.presets ?? NO_PRESETS);
  const update = useUpdate(client);
  const firstRun = useFirstRun(engine, catalog, downloads);
  // Tauri's own drag-and-drop handler is off so the composer's drop event
  // carries the file, which leaves a file let go anywhere else — the
  // sidebar, the player bar — to the webview, whose default is to open it
  // in place of the app. So every file drag the composer has not already
  // claimed is refused here, at the document. A drag of plain text is left
  // alone and still lands in whatever input it is dropped on.
  useEffect(() => {
    const refuse = (event: DragEvent) => {
      if (event.defaultPrevented || !event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "none";
    };
    document.addEventListener("dragover", refuse);
    document.addEventListener("drop", refuse);
    return () => {
      document.removeEventListener("dragover", refuse);
      document.removeEventListener("drop", refuse);
    };
  }, []);

  const live = narration.live;
  const shownId = useRef<string | null>(null);
  useEffect(() => {
    shownId.current = live?.narrationId ?? null;
  }, [live?.narrationId]);
  const phase = live === null ? null : phaseOf(live.state);
  const stream = live?.stream ?? null;
  // Preparing or playing is audio the reader is about to hear or is hearing.
  const reading = phase === "preparing" || phase === "playing";
  // The Engine is still making Blocks while a Narration is live, whatever the
  // player is doing with them, until the stream says done. A stream that
  // dropped will say nothing more, so there is nothing left to cancel. A
  // stored Narration opened and never played is not one the reader started:
  // moving on from it asks nothing.
  const generating =
    live !== null && live.played && stream?.done !== true && live.failure === null;

  const refusalMessage = engine.actionError ?? narration.refusal;
  const refusal = refusalMessage ? ({ tone: "failed", message: refusalMessage } as const) : null;
  const failure =
    live === null ? null : live.failure ?? (live.state.kind === "failed" ? live.state.message : null);
  const narrationLine =
    refusal ?? (live === null ? null : describePlayback(phase, failure));
  // With a player on screen the row under it only *announces* the sentence:
  // the transport already tells the story, Pause for reading and Play for
  // paused or finished. It shows the sentence during the wait before the
  // first words, when the transport is disabled and says nothing. A problem
  // is shown too, but by the player itself, in a line under the transport —
  // a refusal of what the reader just asked, or the failure of the Narration
  // the player is about. While the row is showing the sentence itself, the
  // player shows nothing: one sentence, one place.
  const playerShown = live !== null;
  const quiet = playerShown && phase !== "preparing";
  const problem = quiet && narrationLine?.tone === "failed" ? narrationLine.message : null;

  // Cancel is a stop that also leaves the document: the reader changed
  // their mind about the text or the Voice, so the composer comes back with
  // the text still in it.
  const cancel = () => {
    narration.close();
    return Promise.resolve(true);
  };

  const total = stream === null ? 0 : totalSec(stream);
  // A Narration that stopped has no wait left to describe or to skip.
  const waiting =
    live !== null &&
    live.failure === null &&
    (live.state.kind === "preparing" || live.state.kind === "buffering")
      ? live.state
      : null;
  const transport: Transport | null =
    live === null || phase === null
      ? null
      : {
          phase,
          positionSec:
            phase === "finished" || stream === null ? total : positionSec(stream, live.highlight, live.state),
          level: live.level,
          behind: waiting === null ? null : waitLine(waiting),
          announce: waiting === null ? null : waitAnnouncement(waiting),
          playNow: waiting === null ? null : () => { live.player.playNow(); },
          playable: !(
            phase === "failed" &&
            stream?.blocks.every((block) => block.state.kind === "failed") === true
          ),
        };
  const seekTime = (sec: number) => {
    const cursor = stream === null ? null : cursorAt(stream, sec);
    if (cursor !== null) live?.player.seek(cursor);
  };

  // Runs inside the reader's click: the output is opened at the model's own
  // rate there, and the player starts there too.
  const begin = (source: string) => {
    const selection = voice.selection;
    if (selection === null) return;
    const rate = catalog.entries?.find((entry) => entry.id === selection.modelId)?.sampleRate;
    if (rate === undefined) return;
    narration.start(source, selection, rate);
  };

  const voiceModelInstalled = catalog.voiceModelInstalled(
    voice.selection?.modelId ?? null,
  );

  const canNarrate =
    engine.connection.state === "ready" &&
    !voice.readFailed &&
    voice.selection !== null &&
    voiceModelInstalled !== false;

  const composerNotice =
    voiceModelInstalled === false
      ? "Readily needs the chosen voice model on disk to read with. Pick it from the model menu to download it."
      : voice.notice;

  const composing = text.length > 0;

  const leave = () => {
    narration.close();
    setExportNotice(null);
  };

  // Opens a stored Narration paused where the reader left it, at its Voice
  // Model's own rate. Runs inside the reader's click, like `begin`.
  const open = (entry: NarrationSummary) => {
    const rate = catalog.entries?.find((model) => model.id === entry.model)?.sampleRate;
    if (rate === undefined) {
      history.tell("The voice model this Narration was made with is no longer in Readily's Catalog.");
      return;
    }
    setExportNotice(null);
    narration.open(entry, rate);
  };

  // Saves the finished Narration as a file and says where, or says in the
  // Engine's own words why it could not.
  const exportAs = (format: ExportFormat) => {
    const id = live?.narrationId;
    if (id === null || id === undefined) return;
    // An answer for a Narration the reader has since left is not theirs to see.
    const stillHere = () => shownId.current === id;
    narration.narrations.exportNarration(id, format).then(
      (path) => { if (stillHere()) setExportNotice(`Saved to ${path}`); },
      (error: unknown) => {
        if (stillHere()) setExportNotice(error instanceof Error ? error.message : "The export failed.");
      },
    );
  };

  // A Narration can be exported once the Engine has said it is done and no
  // part is still waiting to be made.
  const exportable =
    stream !== null && stream.done && stream.blocks.every((block) => block.state.kind !== "pending" && block.state.kind !== "making");

  // Moving on — another row, a New Narration, narrating something else —
  // cancels a Narration still being generated, so the reader is asked
  // first. `next` runs at once when nothing is generating, otherwise only
  // after the Engine has confirmed the stop.
  const afterGenerating = (next: () => void) => {
    if (generating) setPending(() => next);
    else next();
  };

  // The question is over once the Engine stops generating, whether or not it
  // is still reading aloud. A missing snapshot says nothing either way.
  const moot = !stopping && live !== null && !generating;
  const overlaid = browsing || settingsOpen || pending !== null;

  const rows =
    history.entries.length > 0 || history.notice ? (
      <HistoryRows
        entries={history.entries}
        activeId={live?.narrationId ?? null}
        notice={history.notice}
        onOpen={(entry) => {
          if (live?.narrationId === entry.id) return;
          afterGenerating(() => { open(entry); });
        }}
        onDelete={(entry) => {
          void history.remove(entry.id).then((removed) => {
            if (removed && live?.narrationId === entry.id) leave();
          });
        }}
        voiceName={(entry) => describeSelection(catalog.entries, { modelId: entry.model, voiceId: entry.voice })}
      />
    ) : undefined;

  if (firstRun.step !== null) {
    return (
      <FirstRunScreen step={firstRun.step} onRetry={firstRun.onRetry} terms={firstRun.terms} />
    );
  }

  return (
    <div className={`shell${sidebarOpen ? "" : " shell--bare"}`}>
      <Sidebar
        history={rows}
        status={describeConnection(engine.connection)}
        open={sidebarOpen}
        onNewNarration={() => { afterGenerating(leave); }}
        onSettings={() => { setSettingsOpen(true); }}
        onHide={() => { setSidebarOpen(false); }}
      />

      <main className="main" aria-label="Readily">
        {/* The title bar's right half: the opened Narration's title — its
            Source's first words — and what can be done with it, level with
            the traffic lights. With the sidebar away the lights sit in this
            strip's padding instead, and New comes along so the composer stays
            one click away. */}
        <div
          className={`bar main__bar${sidebarOpen ? "" : " bar--lights"}`}
          data-tauri-drag-region="deep"
        >
          {!sidebarOpen && (
            <>
              <SidebarToggle autoFocus open={false} onClick={() => { setSidebarOpen(true); }} />
              <button
                aria-label="New Narration"
                className="bar__button"
                onClick={() => { afterGenerating(leave); }}
                type="button"
              >
                <Plus aria-hidden="true" size={18} strokeWidth={1.75} />
              </button>
            </>
          )}
          {live !== null && (
            <h1 className="main__title">
              <AudioLines aria-hidden="true" size={15} strokeWidth={1.75} />
              <span className="main__title-text">
                {titleWords(live.source.trim().split(/\s+/).join(" "))}
              </span>
            </h1>
          )}
          {live !== null && <ExportMenu disabled={!exportable} onExport={exportAs} />}
        </div>
        {live !== null ? (
          <div className="main__reading">
            <NarrationText
              stream={stream}
              source={live.source}
              highlight={live.highlight}
              onSeek={(cursor) => { live.player.seek(cursor); }}
            />
          </div>
        ) : (
          <div className={`main__compose${composing ? " main__compose--composing" : ""}`}>
            <h1 className="main__greeting">What should I read?</h1>

            {chosenModel !== null && voice.selection !== null && (
              <VoiceCarousel
                modelId={chosenModel.id}
                voices={chosenModel.voices}
                voiceId={voice.selection.voiceId}
                orb={(voiceId) => orbIdentity(catalog.entries, { modelId: chosenModel.id, voiceId })}
                onSelect={(voiceId) => { voice.select({ modelId: chosenModel.id, voiceId }); }}
                compact={composing}
                silenced={overlaid}
              />
            )}

            <Composer
              text={text}
              onTextChange={setText}
              canNarrate={canNarrate}
              onNarrate={() => { afterGenerating(() => { begin(text); }); }
              }
              fetchPage={client.fetchPage}
              notice={composerNotice}
              model={
                <ModelMenu
                  entries={catalog.entries}
                  downloads={downloads}
                  selection={voice.selection}
                  onSelect={voice.select}
                  onBrowse={() => { setBrowsing(true); }}
                />
              }
            />
          </div>
        )}

        {playerShown && (
          <PlayerBar
            transport={transport}
            totalSec={total}
            notice={exportNotice}
            problem={problem}
            voice={describeSelection(catalog.entries, live.voice)}
            orb={orbIdentity(catalog.entries, live.voice)}
            onPause={() => { live.player.pause(); }}
            onPlay={narration.play}
            onSeekTime={stream !== null ? seekTime : null}
            speed={live.speed}
            onSpeed={narration.setSpeed}
            onCancel={reading ? cancel : null}
          />
        )}

        <NarrationStatus status={narrationLine} quiet={quiet} />
      </main>

      {browsing && (
        <CatalogSheet
          catalog={catalog}
          downloads={downloads}
          onClose={() => { setBrowsing(false); }}
        />
      )}

      {pending !== null && (
        <StopPrompt
          generating={live === null ? "another Narration" : firstWords(live.source.trim())}
          moot={moot}
          onMoot={pending}
          onStop={() => {
            setStopping(true);
            narration.close();
            pending();
            return Promise.resolve();
          }}
          // `stopping` clears here, not when the stop settles, so the prompt is
          // never unmounted from under an open dialog and focus stays where
          // the reader asked from.
          onKeep={() => {
            setPending(null);
            setStopping(false);
          }}
        />
      )}

      {settingsOpen && (
        <SettingsSheet
          client={client}
          settings={settings}
          voice={voice}
          dials={
            chosenModel && Object.keys(chosenModel.parameters).length > 0 && voice.selection
              ? {
                  name: describeSelection(catalog.entries, voice.selection) ?? chosenModel.name,
                  parameters: chosenModel.parameters,
                }
              : null
          }
          controls={controls}
          readout={live !== null && stream !== null ? readoutOf(stream, live.highlight, live.speed, live.firstAudioSec) : null}
          speed={live?.speed ?? 1}
          onClose={() => { setSettingsOpen(false); }}
        />
      )}

      {/* Last, so a newer Readily is the thing on top when the launch check
        * finds one. Nothing installs until the reader says so, and the first-run
        * screen returns above this, so a reader still waiting on the Engine is
        * never asked about a version instead. */}
      {update.offer !== null && (
        <UpdatePrompt
          offer={update.offer}
          onInstall={update.install}
          onDownload={update.openDownloadPage}
          onLater={update.dismiss}
        />
      )}
    </div>
  );
}
