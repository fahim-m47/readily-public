import { Play, Square } from "lucide-react";
import { useState } from "react";
import type { CatalogEntry } from "../engine/wire";
import LicenceView from "./LicenceView";
import type { Audition } from "./useAudition";
import type { DownloadBinding } from "./useDownloads";
import {
  UNRUNNABLE_REASON,
  describeDetail,
  describeRowDownload,
  describeVoices,
  previewUrl,
} from "./catalog";
import { formatBytes } from "./estimate";

export interface CatalogEntryRowProps {
  entry: CatalogEntry;
  // The one download and the last failed one, whichever entries they are
  // about; the row works out what that means for it.
  download: DownloadBinding["download"];
  audition: Audition;
  onDownload: () => void;
  onDelete: () => void;
  // Stops this entry's download.
  onCancel: () => void;
}

// One Catalog entry: what it is, who it can be, what it costs, and the one
// thing that can be done with it right now.
//
// Every Voice is auditionable whether or not the model is on disk — that is
// the sheet's whole argument, and it is why the preview clips are app
// resources rather than something the Engine synthesizes.
export default function CatalogEntryRow({
  entry,
  download,
  audition,
  onDownload,
  onDelete,
  onCancel,
}: CatalogEntryRowProps) {
  // Deleting is recoverable — the model can be downloaded again — but the
  // download is hundreds of megabytes, so the button arms first, the same
  // way a History row's does.
  const [armed, setArmed] = useState(false);
  const [readingLicence, setReadingLicence] = useState(false);
  const detail = describeDetail(entry);
  const { line, inFlight } = describeRowDownload(entry.id, download);
  const { state } = entry;
  const installed = state.kind === "installed";
  // Greyed with its reason instead of a download, whether or not it is on
  // disk; one already there keeps its delete button.
  const unrunnable = !entry.runsHere;

  return (
    <li className={`model${unrunnable ? " model--unrunnable" : ""}`}>
      <div className="model__head">
        <span className="model__name">{entry.name}</span>
        <span className="model__tier">{entry.tier}</span>
        {entry.licenseTerms.credit && (
          <span className="model__credit">{entry.licenseTerms.credit}</span>
        )}
        {installed && (
          <span className="model__installed">Downloaded</span>
        )}

        <span className="model__action">
          {inFlight ? (
            <button className="model__withdraw" type="button" onClick={onCancel}>
              Cancel
            </button>
          ) : installed ? (
            <button
              className={`model__delete${armed ? " model__delete--armed" : ""}`}
              type="button"
              onClick={() => {
                setArmed(!armed);
                if (armed) onDelete();
              }}
              onBlur={() => { setArmed(false); }}
              onKeyDown={(event) => {
                if (event.key === "Escape") setArmed(false);
              }}
            >
              {armed ? "Delete?" : "Delete"}
            </button>
          ) : unrunnable ? (
            <span className="model__unrunnable">{UNRUNNABLE_REASON}</span>
          ) : (
            <button
              className="model__download"
              type="button"
              disabled={download.state === "running"}
              onClick={onDownload}
            >
              {`Download · ${formatBytes(state.bytes)}`}
            </button>
          )}
        </span>
      </div>

      <ul className="model__voices">
        {entry.voices.map((voice) => {
          const url = previewUrl(voice);
          const key = `${entry.id}/${voice.id}`;
          const playing = audition.playing === key;

          return (
            <li className="model__voice" key={voice.id}>
              <button
                className="model__audition"
                type="button"
                disabled={url === null}
                aria-label={
                  playing ? `Stop ${voice.name}` : `Hear ${voice.name}`
                }
                onClick={() => { if (url !== null) audition.toggle(key, url); }}
              >
                {playing ? <Square size={14} fill="currentColor" strokeWidth={0} /> : <Play size={14} fill="currentColor" strokeWidth={0} />}
              </button>
              <span className="model__voice-name">{voice.name}</span>
              <span className="model__voice-language">{voice.language}</span>
              {url === null && (
                // Said out loud rather than left to a `title` on a button
                // nobody can focus: a greyed play button under a lede that
                // promises an audition reads as broken, and this is a clip
                // curation has not made yet.
                <span className="model__voice-note">No preview yet</span>
              )}
              {audition.failed === key && (
                <span className="model__voice-note">Preview unavailable</span>
              )}
            </li>
          );
        })}
      </ul>

      <p className="model__detail">
        {describeVoices(entry.voices)} · {detail.cost} ·{" "}
        <button
          className="model__licence"
          type="button"
          onClick={() => { setReadingLicence(true); }}
        >
          {detail.licence}
        </button>
      </p>

      {readingLicence && (
        <LicenceView
          entryName={entry.name}
          terms={entry.licenseTerms}
          referenceLicenses={entry.referenceLicenses}
          onClose={() => { setReadingLicence(false); }}
        />
      )}

      {line && (
        <p className={`model__progress model__progress--${line.tone}`}>
          {line.progress && (
            <progress
              className="model__bar"
              max={line.progress.total}
              value={line.progress.done}
            />
          )}
          <span>{line.message}</span>
        </p>
      )}
    </li>
  );
}
