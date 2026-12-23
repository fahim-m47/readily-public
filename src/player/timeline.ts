import type { BlockState, Cursor, Word } from "../engine/wire";
import type { Highlight, Scheduled } from "./player";

/**
 * How one Block's file maps to its 1x source time: the speech then the pause,
 * each stretched by its own factor. The Engine states the stretched speech
 * length, so the stretch arithmetic is not repeated here.
 */
export interface Scale {
  speech1x: number;
  pause1x: number;
  speechAudio: number;
  pauseAudio: number;
}

function ratio(audio: number, oneX: number): number {
  return oneX > 0 && audio > 0 ? audio / oneX : 1;
}

/** Seconds into the file where 1x time `offsetSec` of the Block sounds. */
export function audioAt(scale: Scale, offsetSec: number): number {
  const inSpeech = Math.min(offsetSec, scale.speech1x);
  const inPause = Math.max(0, offsetSec - scale.speech1x);
  return (
    inSpeech * ratio(scale.speechAudio, scale.speech1x) +
    inPause * ratio(scale.pauseAudio, scale.pause1x)
  );
}

/** The 1x time of the Block that sounds `audioSec` into its file. */
export function oneXAt(scale: Scale, audioSec: number): number {
  const inSpeech = Math.min(audioSec, scale.speechAudio);
  const inPause = Math.max(0, audioSec - scale.speechAudio);
  return Math.min(
    scale.speech1x + scale.pause1x,
    inSpeech / ratio(scale.speechAudio, scale.speech1x) +
      inPause / ratio(scale.pauseAudio, scale.pause1x),
  );
}

/**
 * A Block, or the part of it from a seek on, scheduled on the audio clock:
 * it sounds from `at` for `length` seconds, starting `from` seconds into the file.
 */
export interface Slot {
  id: number;
  block: number;
  at: number;
  length: number;
  from: number;
  scale: Scale;
  handle: Scheduled;
}

export function endOfSlot(slot: Slot): number {
  return slot.at + slot.length;
}

/**
 * Where the audio clock reads `time` in the schedule: the Block and its 1x
 * time. Before the first slot it is that slot's start, after the last its end.
 */
export function locate(
  slots: readonly Slot[],
  time: number,
): { block: number; offsetSec: number } | null {
  const last = slots.at(-1);
  if (last === undefined) {
    return null;
  }
  const slot = slots.find((candidate) => time < endOfSlot(candidate)) ?? last;
  const into = Math.min(Math.max(time - slot.at, 0), slot.length);
  return {
    block: slot.block,
    offsetSec: oneXAt(slot.scale, slot.from + into),
  };
}
/** The last word that has begun by 1x time `at.offsetSec` in its Block, if any. */
export function wordAt(
  states: readonly { state: BlockState }[],
  at: Cursor,
): Highlight | null {
  const state = states.at(at.block)?.state;
  if (state?.kind !== "ready") {
    return null;
  }
  const begun = (word: Word): boolean => word.startSec <= at.offsetSec;
  const word = state.words.filter(begun).length - 1;
  const span = state.words.at(word);
  return word < 0 || span === undefined
    ? null
    : { block: at.block, word, span };
}
