import { useCallback, useMemo } from "react";
import type { VoiceSelection } from "../engine/types";
import type { ControlValue, Overrides, Settings } from "../engine/wire";
import type { SettingsBinding } from "./useSettings";

// What one Voice narrates with: its entry's presets, the Overrides the reader
// saved on top, and the two composed.
export interface ControlSettings { overrides: Overrides; presets: Overrides; effectiveValues: Overrides }

// Held once, so a Voice with nothing saved does not look new every render.
const NONE: Overrides = {};

// The selected Voice's Overrides, held once for the whole shell.
export interface ControlsBinding {
  // What the Engine last said about this Voice, or `null` while nothing has
  // been read for it yet.
  settings: ControlSettings | null;
  // One sentence about a read that did not arrive, or `null`. Saving has its
  // own outcome and belongs to whoever asked for it.
  failure: string | null;
  // Set one control to `value` for this Voice, or put it back on its preset
  // when `value` is `undefined`, and keep the Engine's answer. Rejects when
  // the Engine refuses, so the surface that asked can say so where the
  // reader is looking.
  save: (key: string, value: ControlValue | undefined) => Promise<void>;
}

// The Voice's own record in what is stored, or `null` while nothing is.
const overridesOf = (stored: Settings | null, voice: VoiceSelection | null) =>
  stored === null || voice === null ? null : (stored.overrides[voice.modelId]?.[voice.voiceId] ?? NONE);

const UNREAD = "Controls could not be read. Select a different Voice and come back to try again.";

// Binds the selected Voice's Overrides for every surface that edits them.
//
// The Engine keeps one set of Overrides per Voice in `/settings`, so these
// are a slice of the one settings record, and the Settings sheet is the one
// surface that writes through it. What a Voice narrates with is its entry's
// presets with its Overrides on top.
//
// A write names the one control it moves and is built on the stored record
// when its turn comes. Composing a whole set from what the sheet last showed
// would let a second dial turned while the first is in flight put the first
// one's old value back.
export const useControls = (
  { settings: stored, failure, change }: Pick<SettingsBinding, "settings" | "failure" | "change">,
  voice: VoiceSelection | null,
  presets: Overrides,
): ControlsBinding => {
  const modelId = voice?.modelId ?? null;
  const voiceId = voice?.voiceId ?? null;
  const overrides = overridesOf(stored, voice);

  const save = useCallback(
    async (key: string, value: ControlValue | undefined) => {
      if (modelId === null || voiceId === null) return;
      await change(({ overrides: all }) => {
        const others = Object.entries(all[modelId]?.[voiceId] ?? {}).filter(([name]) => name !== key);
        const next = Object.fromEntries(value === undefined ? others : [...others, [key, value]]);
        return { overrides: { [modelId]: { [voiceId]: next } } };
      });
    },
    [change, modelId, voiceId],
  );

  const settings = useMemo(
    () => (overrides === null ? null : { overrides, presets, effectiveValues: { ...presets, ...overrides } }),
    [overrides, presets],
  );
  return { settings, failure: stored === null && failure !== null ? UNREAD : null, save };
};
