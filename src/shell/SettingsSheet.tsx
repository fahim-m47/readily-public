import type { Control } from "../engine/wire";
import type { EngineClient } from "../engine/types";
import Dials from "./Dials";
import Diagnostics from "./Diagnostics";
import type { Readout } from "./narrationView";
import { budgetChoices, describeUsage, keepAudioChoices } from "./retention";
import { useRetention } from "./useRetention";
import type { SettingsBinding } from "./useSettings";
import type { ControlsBinding } from "./useControls";
import type { VoiceBinding } from "./useVoice";
import Sheet from "./Sheet";

export interface SettingsSheetProps {
  // For the folder commands, which go to the supervisor.
  client: EngineClient;
  // The stored settings, held once for the whole shell; retention is a
  // slice of them.
  settings: SettingsBinding;
  // The chosen Voice, read once for the whole shell — the same binding the
  // composer's carousel writes. Settings never picks a Voice; it only relays
  // the Voice's notice.
  voice: VoiceBinding;
  // The chosen Voice's dials: the Voice as the shell names it and the
  // controls its Voice Model declares, or `null` when it declares none.
  dials: { name: string; parameters: Record<string, Control> } | null;
  controls: ControlsBinding;
  // The Narration being played, for the measurements; `null` before one starts.
  readout: Readout | null;
  speed: number;
  onClose: () => void;
}

// The Settings sheet, the one place for everything a reader can set: the
// chosen Voice's dials, what Readily keeps and what it is keeping it on, the
// measurements of the Narration being played, and where it is all kept.
//
// The two retention knobs are ADR 0004 §5's, and neither is offered as a raw
// number — a reader choosing a budget is choosing how much listening to
// keep, and one choosing a keep-audio window is choosing what gets removed.
// The disk usage sits under both on purpose: the Engine evicts before it
// answers, so lowering the budget moves that number while the reader is
// looking at it. That is what makes "deleting visibly frees disk" (ADR 0004
// §6) something they can check rather than something they are told.
export default function SettingsSheet({
  client,
  settings: stored,
  voice,
  dials,
  controls,
  readout,
  speed,
  onClose,
}: SettingsSheetProps) {
  const retention = useRetention(stored, client);
  // What the reader just did here outranks a standing complaint carried in
  // from the composer's pill. A settings read that failed is said once, in
  // place of the knobs, rather than again by the pill's notice.
  const notice = retention.notice ?? (retention.failure === null ? voice.notice : null);

  const settings = retention.settings;

  return (
    <Sheet title="Settings" onClose={onClose}>
      {/* Mounted even when silent, so its first message is an update
          rather than an arrival. */}
      <p
        className={`sheet__notice${notice ? "" : " sheet__notice--quiet"}`}
        aria-live="polite"
      >
        {notice ?? ""}
      </p>

      {dials && (
        <Dials
          key={voice.selection ? `${voice.selection.modelId}/${voice.selection.voiceId}` : ""}
          name={dials.name}
          parameters={dials.parameters}
          settings={controls.settings}
          failure={controls.failure}
          save={controls.save}
        />
      )}

      {settings === null ? (
        <p className="sheet__empty">
          {retention.failure ?? "Reading your settings…"}
        </p>
      ) : (
        <>
          <div className="setting">
            <label className="setting__label" htmlFor="setting-budget">
              Audio to keep
            </label>
            <select
              className="setting__control"
              id="setting-budget"
              value={settings.audioBudgetBytes}
              onChange={(event) => { retention.save({
                  audioBudgetBytes: Number(event.target.value),
                }); }
              }
            >
              {budgetChoices(settings.audioBudgetBytes).map((choice) => (
                <option key={choice.value} value={choice.value}>
                  {choice.label}
                </option>
              ))}
            </select>
          </div>

          <div className="setting">
            <label className="setting__label" htmlFor="setting-keep">
              Remove audio after
            </label>
            <select
              className="setting__control"
              id="setting-keep"
              value={settings.keepAudioDays ?? ""}
              onChange={(event) => { retention.save({
                  keepAudioDays:
                    event.target.value === "" ? null : Number(event.target.value),
                }); }
              }
            >
              {keepAudioChoices(settings.keepAudioDays).map((choice) => (
                <option key={choice.label} value={choice.value ?? ""}>
                  {choice.label}
                </option>
              ))}
            </select>
          </div>

          <p className="setting__usage">{describeUsage(settings.diskUsage)}</p>
        </>
      )}

      <Diagnostics readout={readout} speed={speed} />

      <div className="setting">
        <button
          className="setting__folder"
          type="button"
          onClick={retention.openAudioFolder}
        >
          Open audio folder
        </button>
      </div>

      <div className="setting">
        <button
          className="setting__folder"
          type="button"
          onClick={retention.openFolder}
        >
          Open data folder
        </button>
      </div>

      <div className="setting">
        <button
          className="setting__folder"
          type="button"
          onClick={retention.revealLogs}
        >
          Show log file
        </button>
      </div>
    </Sheet>
  );
}
