import { useCallback, useEffect, useRef, useState } from "react";
import type { EngineClient } from "../engine/types";
import type { DiskUsage, Settings } from "../engine/wire";
import { describeEviction } from "./retention";
import type { SettingsBinding } from "./useSettings";

// One knob's new value, which is all any control here can honestly report.
// A change is never a pair: composing a pair out of what the sheet last
// rendered lets a budget the reader is in the middle of raising ride along
// with a keep-audio window and quietly put the old one back — and a budget
// the Engine applies deletes audio, so putting the old one back is not a
// display bug the next render corrects. The `never` arms make that
// structural: against a bare union, excess property checking only rejects
// a key no member has.
type RetentionChange =
  | { audioBudgetBytes: number; keepAudioDays?: never }
  | { keepAudioDays: number | null; audioBudgetBytes?: never };

// The two retention knobs, the disk they govern, and the two things the
// Settings sheet can do about them.
export interface RetentionBinding {
  // What the Engine has stored, or `null` before it has said. `null` is not
  // "the defaults": showing 5 GB before the Engine has been asked would put
  // a number on screen that a reader who lowered it last week would rightly
  // read as their setting having been thrown away.
  settings: (Pick<Settings, "audioBudgetBytes" | "keepAudioDays"> & { diskUsage: DiskUsage }) | null;
  // Why there is nothing to show. Kept apart from `notice` so the sheet
  // never says both that it is still reading and that the read failed.
  failure: string | null;
  // The newest thing that happened to the reader: the audio a lowered
  // budget removed, or the reason a change did not take.
  notice: string | null;
  // Write the one knob that moved. The reply is the truth — including the
  // bytes the Engine's sweep removed, which is what makes a budget drop
  // something the reader can watch rather than something they are promised.
  save: (change: RetentionChange) => void;
  // Show the folder every Export lands in, Documents/Readily, in the Finder.
  openAudioFolder: () => void;
  // Show the data folder in the Finder.
  openFolder: () => void;
  // Show the log file in the Finder, selected, so what gets dragged into a
  // bug report is the file and not the folder that holds the Sources.
  revealLogs: () => void;
}

// The Engine's errors arrive as `Error`s; the shell's Finder commands
// reject with the Rust `Err` as Tauri serialised it, a plain string.
const sentence = (error: unknown, fallback: string) => {
  if (typeof error === "string") return error;
  return error instanceof Error ? error.message : fallback;
};

// Binds the Settings sheet to the Engine's stored retention policy.
//
// The disk is measured when the sheet opens, because the sheet is mounted
// only while it is open: opening Settings is the moment the numbers matter,
// and measuring then is what keeps them current after a download or a
// delete moved them. Every change measures too, since a lowered budget
// moves the audio figure while the reader is looking at it.
//
// Nothing moves optimistically. A budget the shell showed before the Engine
// applied it would be a number the reader is invited to check — against a
// disk usage that had not moved yet.
export const useRetention = (
  { settings: stored, disk, failure, measure, change }: SettingsBinding,
  client: Pick<EngineClient, "openAudioFolder" | "openDataFolder" | "revealLogs">,
): RetentionBinding => {
  const [notice, setNotice] = useState<string | null>(null);

  // Whether this sheet is still open. A write outlives the Done button,
  // and its outcome has nowhere to be reported once the sheet is gone.
  const open = useRef(true);
  useEffect(() => {
    open.current = true;
    measure();
    return () => {
      open.current = false;
    };
  }, [measure]);

  const save = useCallback<RetentionBinding["save"]>(
    (knob) => {
      setNotice(null);
      void change(knob, true).then(
        (applied) => {
          if (open.current) setNotice(describeEviction(applied.evictedBytes));
        },
        (error: unknown) => {
          if (open.current) setNotice(sentence(error, "That setting could not be saved."));
        },
      );
    },
    [change],
  );

  const settings =
    stored === null || disk.state !== "measured"
      ? null
      : { audioBudgetBytes: stored.audioBudgetBytes, keepAudioDays: stored.keepAudioDays, diskUsage: disk.usage };
  // Why there is nothing to show: the settings could not be read, or else
  // the disk could not be measured.
  const missing = failure ?? (disk.state === "failed" ? disk.failure : null);

  const openAudioFolder = useCallback(() => {
    setNotice(null);
    void client.openAudioFolder().catch((error: unknown) => {
      setNotice(sentence(error, "The audio folder could not be opened."));
    });
  }, [client]);

  const openFolder = useCallback(() => {
    setNotice(null);
    void client.openDataFolder().catch((error: unknown) => {
      setNotice(sentence(error, "The data folder could not be opened."));
    });
  }, [client]);

  const revealLogs = useCallback(() => {
    setNotice(null);
    void client.revealLogs().catch((error: unknown) => {
      setNotice(sentence(error, "The log file could not be shown."));
    });
  }, [client]);

  return {
    settings,
    failure: settings === null ? missing : null,
    notice,
    save,
    openAudioFolder,
    openFolder,
    revealLogs,
  };
};
