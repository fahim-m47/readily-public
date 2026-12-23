# Declared controls

A control is one input a user may change, and the Catalog Manifest names
the ones each entry exposes in `parameters`, keyed by the input's name. A
declaration carries `label`, `unit`, `description` and `kind`. A numeric one adds
`hard_range`, the bounds an override must satisfy, and optionally
`recommended_range`, the narrower band worth exploring first; a range with
no upper limit writes `max` as `null`. Choices list their accepted values
and booleans accept only JSON booleans. Only the hard range refuses an
override.

A declaration carries no default. The default is the entry field the
declaration names: `decode_mode` for the decode mode, and the matching
`generation_parameters` key for every model control, so an entry cannot
declare a parameter it does not itself set. Which keys an entry may pin,
and which ranges its controls may admit, is its Architecture's `Parameters`
schema to say: Engine boot refuses an entry whose
knobs or declared ranges that schema would not accept in full (ADR 0014).
Readily's four shared controls default to the entry's Tunables, which is
why `chunk_budget_chars`, `first_block_chars`, `pause_sentence_ms` and
`pause_paragraph_break_ms` need no declaration of their own. They come
from `READILY_CONTROLS` in `catalog/controls.py` along with `seed`, which
defaults to null so the Generation Record derives it.
The app accepts 1-4096 characters and 0-60000 ms; the first Block still
cannot exceed the Block budget.

`CatalogEntry.compose` takes an override record, checks every value against
its declaration, and returns one `Effective` snapshot: the entry with those
values folded into its own fields, plus the resolved `seed`. Everything downstream reads the composed entry, so a
Narration is planned from a single resolved shape rather than from defaults
plus a diff. Supertonic's control is named `steps`, the Generation Record
field it sets, so saved records are untouched.

Settings schema 7 stores overrides as a JSON record keyed first by entry id,
then Voice id. `PATCH /settings` replaces a Voice's record, `GET /settings` returns the
records the Catalog still admits, and `GET /models` projects the
declarations and the entry's presets; `docs/wire.md` has all three.
A record saved by an earlier release that names `prepare_first` keeps every
other value: the control is gone, so that one key is dropped on read. A stored override outlives the Manifest
that accepted it, so a value a later entry no longer declares or no longer
admits is dropped on read, with a warning, instead of refusing the
Narration.

New Narrations snapshot controls before chunking. Sampling, decode mode and
seed become Generation Record inputs. Pauses are saved with the Narration.
The Engine makes a Narration's Blocks ahead of the player, which plays Block
files as they are written, so there is no control for it. Saved Narrations keep their
records when the user changes settings, and a Catalog bump recomposes the
Voice's current overrides onto the new entry.

Qwen's repetition penalty is declared with a hard minimum of 1.5 because the
pinned mlx-audio backend clamps it there, so a lower value would be accepted
and then ignored.

Controls touch trust boundaries B1, the Manifest reader, and B3, the
authenticated settings API. They add no download targets or network egress.
