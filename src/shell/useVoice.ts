import { useCallback, useEffect, useMemo, useState } from "react";
import type { VoiceSelection } from "../engine/types";
import { rememberVoice } from "./lastVoice";
import type { SettingsBinding } from "./useSettings";

// The Voice the composer narrates with, and the one thing the pill can do
// about it.
export interface VoiceBinding {
  // The chosen Voice, or `null` before the Engine has said which it is. The
  // pill names no Voice until it knows one rather than guessing at the
  // Catalog's default, which is a guess that would be wrong for anyone who
  // has ever switched.
  selection: VoiceSelection | null;
  // Whether the Engine refused to say which Voice it holds. Not the same
  // `null` as a read still in flight: the composer narrates through the
  // first beat of a launch, but it will not promise a narration whose Voice
  // nobody can vouch for. Picking a Voice answers with it, and the Engine
  // coming back from a restart reads again; a stream that merely
  // reconnects does not.
  readFailed: boolean;
  // Why the last read or switch did not take. Cleared by the next one.
  notice: string | null;
  select: (chosen: VoiceSelection) => void;
}

// Binds the composer's Voice pill to the Engine's stored selection.
//
// The Engine is the one place the choice lives: it is read with the rest of
// the settings on connect and written the moment a reader switches, which is
// what makes a switch outlive the session it was made in. Nothing is kept
// here that the Engine does not already hold. What the webview does keep is
// the trail: which Voice each Voice Model was last left on, noted from the
// Engine's replies so it never disagrees with them.
//
// The selection moves only on the Engine's reply, never optimistically: the
// Engine answers with the choice resolved against the Catalog, and a pill
// that changed first would be showing a choice the Engine may yet refuse.
export const useVoice = ({
  settings,
  failure,
  change,
}: Pick<SettingsBinding, "settings" | "failure" | "change">): VoiceBinding => {
  const [notice, setNotice] = useState<string | null>(null);
  const modelId = settings?.modelId;
  const voiceId = settings?.voiceId;
  const selection = useMemo(
    () => (modelId === undefined || voiceId === undefined ? null : { modelId, voiceId }),
    [modelId, voiceId],
  );

  useEffect(() => {
    if (selection) rememberVoice(selection);
  }, [selection]);

  const select = useCallback(
    (chosen: VoiceSelection) => {
      setNotice(null);
      void change({ modelId: chosen.modelId, voiceId: chosen.voiceId }).catch((error: unknown) => {
        setNotice(error instanceof Error ? error.message : "That Voice could not be chosen.");
      });
    },
    [change],
  );

  return {
    selection,
    readFailed: selection === null && failure !== null,
    notice: notice ?? failure,
    select,
  };
};
