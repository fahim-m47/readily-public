import { useState } from "react";
import type { ControlSettings } from "./useControls";
import type { Control, ControlRange, ControlValue } from "../engine/wire";

interface Props {
  // The chosen Voice, as the shell describes it.
  name: string;
  parameters: Record<string, Control>;
  settings: ControlSettings | null;
  failure: string | null;
  // Set one dial, or put it back on its preset with `undefined`.
  save: (key: string, value: ControlValue | undefined) => Promise<void>;
}

// The panel's two groups. A key named here belongs to its group; every
// other key is a Voice Model's own sampling or decoding control and lands
// in Generation, ahead of the seed.
interface Group { title: string; keys: string[] }
const GROUPS: Group[] = [
  { title: "Generation", keys: [] },
  {
    title: "Blocks and pauses",
    keys: ["chunk_budget_chars", "first_block_chars", "pause_sentence_ms", "pause_paragraph_break_ms"],
  },
];

const grouped = (parameters: Record<string, Control>) => {
  const placed = new Set(GROUPS.flatMap((group) => group.keys));
  const own = Object.keys(parameters).filter((key) => key !== "seed" && !placed.has(key));
  const declared = (keys: string[]) =>
    keys.flatMap((key) => {
      const control = parameters[key];
      return control ? [{ key, control }] : [];
    });
  return GROUPS.map((group) => ({
    title: group.title,
    dials: declared(group.title === "Generation" ? [...own, "seed"] : group.keys),
  })).filter((group) => group.dials.length > 0);
};

const bandText = (range: ControlRange) =>
  range.max === null ? `Try ${String(range.min)} or more.` : `Try ${String(range.min)} to ${String(range.max)}.`;

const format = (value: ControlValue | undefined) =>
  value === null || value === undefined ? "" : String(value);

const choiceLabel = (choice: string) => choice.charAt(0).toUpperCase() + choice.slice(1);

// A preset in the words the dial itself shows.
const presetText = (control: Control, value: ControlValue | undefined) => {
  if (value === null || value === undefined) return "automatic";
  if (control.kind === "boolean") return value === true ? "on" : "off";
  return control.kind === "choice" ? choiceLabel(String(value)) : String(value);
};

interface DialProps {
  id: string;
  control: Control;
  value: ControlValue | undefined;
  preset: ControlValue | undefined;
  pinned: boolean;
  // Resolves the Engine's complaint when it refused, so the dial can say so and
  // show its old value again, or `null` when the change was saved.
  change: (value: ControlValue | undefined) => Promise<string | null>;
}

// One control of the chosen Voice Model. A checkbox or a menu saves the
// moment it moves; a number saves when the reader leaves it or presses Enter,
// and until then holds what they typed.
function Dial({ id, control, value, preset, pinned, change }: DialProps) {
  const shown = format(value);
  // What the reader typed and has not seen settle, or `null` to show the
  // stored value. A reply that lands while they type on leaves it alone.
  const [draft, setDraft] = useState<string | null>(null);
  const text = draft ?? shown;

  const [refusal, setRefusal] = useState("");

  const attempt = async (next: ControlValue | undefined) => {
    setRefusal("");
    const complaint = await change(next);
    if (complaint !== null) setRefusal(complaint);
  };

  const nullable = (control.kind === "integer" || control.kind === "number") && control.nullable;
  // Once the save settles, what was sent gives way to the stored value, the
  // Engine's answer or the old one; anything typed since stays.
  const commitNumber = async () => {
    const sent = text;
    const next = sent === "" ? null : Number(sent);
    if (next !== (value ?? null) && (next !== null || nullable)) await attempt(next);
    setDraft((typed) => (typed === sent ? null : typed));
  };

  // The button this replaces is gone once the preset is back, so focus goes to
  // the dial the reader was working on.
  const backToPreset = async () => {
    await attempt(undefined);
    document.getElementById(id)?.focus();
  };

  const note = [
    control.description,
    control.kind !== "boolean" && control.kind !== "choice" && control.recommendedRange
      ? bandText(control.recommendedRange)
      : "",
  ]
    .filter(Boolean)
    .join(" ");

  const describedBy = refusal ? `${id}-note ${id}-refusal` : `${id}-note`;

  return (
    <div className={`control${pinned ? " control--pinned" : ""}`}>
      <label className="control__label" htmlFor={id}>
        {control.label}
      </label>
      {control.kind === "boolean" ? (
        <input
          className="control__check"
          id={id}
          aria-describedby={describedBy}
          type="checkbox"
          checked={value === true}
          onChange={(event) => void attempt(event.target.checked)}
        />
      ) : control.kind === "choice" ? (
        <select
          className="control__field"
          id={id}
          aria-describedby={describedBy}
          value={String(value ?? "")}
          onChange={(event) => void attempt(event.target.value)}
        >
          {control.choices.map((choice) => (
            <option key={choice} value={choice}>
              {choiceLabel(choice)}
            </option>
          ))}
        </select>
      ) : (
        <span className="control__number">
          <input
            className="control__field"
            id={id}
            aria-describedby={describedBy}
            type="number"
            value={text}
            onChange={(event) => { setDraft(event.target.value); }}
            onBlur={() => void commitNumber()}
            onKeyDown={(event) => {
              if (event.key !== "Enter") return;
              event.preventDefault();
              void commitNumber();
            }}
            min={control.hardRange.min}
            max={control.hardRange.max ?? undefined}
            step={control.kind === "integer" ? 1 : "any"}
            required={!control.nullable}
            placeholder={control.nullable ? "Automatic" : undefined}
          />
          {control.unit && <span className="control__unit">{control.unit}</span>}
        </span>
      )}
      <p className="control__note" id={`${id}-note`}>
        {note}
      </p>
      {refusal && (
        <p className="control__refusal" id={`${id}-refusal`} role="alert">
          {refusal}
        </p>
      )}
      <p className="control__source">
        <span>{pinned ? `Your setting. The preset is ${presetText(control, preset)}.` : "Preset"}</span>
        {pinned && (
          <button
            className="control__reset"
            type="button"
            aria-label={`${control.label}: back to preset`}
            onClick={() => void backToPreset()}
          >
            Back to preset
          </button>
        )}
      </p>
    </div>
  );
}

// The chosen Voice's dials, one per control its Voice Model declares. A
// control the model does not declare has no dial, whatever was saved for it.
// Mounted per Voice: a complaint about saving is a fact about one Voice and
// must not follow the reader to the next.
export default function Dials({ name, parameters, settings, failure, save }: Props) {
  const [notice, setNotice] = useState("");

  const change = async (key: string, value: ControlValue | undefined) => {
    setNotice("");
    try {
      await save(key, value);
      setNotice(
        value === undefined
          ? "Back on the preset for new Narrations with this Voice."
          : "Saved for new Narrations with this Voice.",
      );
      return null;
    } catch (error) {
      return error instanceof Error ? error.message : "That could not be saved.";
    }
  };

  return (
    <section className="controls" aria-label="Controls">
      <h3 className="controls__title">Controls</h3>
      <p className="controls__lede">
        For {name}. New Narrations use these; saved ones keep their own.
      </p>
      <p className="controls__notice" role="status">
        {notice || (failure ?? "")}
      </p>
      {settings && (
        <div className="controls__groups">
          {grouped(parameters).map((group) => (
            <div className="controls__group" key={group.title}>
              <h4 className="controls__heading">{group.title}</h4>
              {group.dials.map(({ key, control }) => (
                <Dial
                  key={key}
                  id={`control-${key}`}
                  control={control}
                  value={settings.effectiveValues[key]}
                  preset={settings.presets[key]}
                  pinned={key in settings.overrides}
                  change={(value) => change(key, value)}
                />
              ))}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
