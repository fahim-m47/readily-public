import { useState } from "react";
import { Download } from "lucide-react";
import type { ExportFormat } from "../engine/wire";

// What this machine's Engine can write. Only a Mac has the encoder for M4A,
// where it is the default; elsewhere Export is WAV alone, so the button just
// exports. The platforms are told apart by user agent, as `retention.ts` does.
const formatsHere = (): readonly { format: ExportFormat; label: string }[] =>
  navigator.userAgent.includes("Macintosh")
    ? [
        { format: "m4a", label: "M4A" },
        { format: "wav", label: "WAV" },
      ]
    : [{ format: "wav", label: "WAV" }];

// The Export button, and a choice of file where there is one. Disabled until
// every part of the Narration is made, because the Engine refuses an export
// before that. The choice closes on any pick, on Escape and on leaving the menu.
export default function ExportMenu({ disabled, onExport }: {
  disabled: boolean;
  onExport: (format: ExportFormat) => void;
}) {
  const [open, setOpen] = useState(false);
  const formats = formatsHere();
  const [only] = formats;

  return (
    <div className="mode"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") setOpen(false);
      }}
    >
      <button className="main__export" type="button" disabled={disabled}
        title={disabled ? "Available once every part has been made" : undefined}
        aria-expanded={formats.length > 1 ? open && !disabled : undefined}
        onClick={() => {
          if (only && formats.length === 1) onExport(only.format);
          else setOpen(!open);
        }}
      >
        <Download aria-hidden="true" size={14} />
        Export
      </button>
      {open && !disabled && (
        <div className="mode__choices" role="group" aria-label="Export as">
          {formats.map(({ format, label }) => (
            <button className="mode__choice" type="button" key={format}
              onClick={() => { setOpen(false); onExport(format); }}
            >
              {label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
