# Adding a Voice Model

A Voice Model ships when its Architecture's `TestConformance` passes: the
one suite in `engine/tests/architectures/conformance.py` that says what every
Architecture owes the Engine (ADR 0014 §4). That run is the whole test
evidence a model PR needs. Anything else in the PR tests only what is unique
to that model.

There is no curation tool: the one that narrated a standard passage and
wrote the Catalog entry is gone. A model is one Catalog entry, plus one
Architecture when no registered one runs it.

## 1. The Catalog entry

Add one object to `models` in `catalog/manifest.json`, by hand. The file is
flat: no schema version, no draft step. The Engine reads it at start with
`load_manifest`, and a bad entry stops the start with a message that names
the entry and the field, for every bad entry at once:

```text
kitten-tts:15m: files: kitten_tts_nano_v0_2.onnx: sha256: String should match pattern '^[0-9a-f]{64}$'
```

An entry holds only what the app reads: `name`, `tag`, `display_name`,
`version`, `tier`, `architecture`, `decode_mode`, `ram_class_gb`, `license`,
`source` (`hf_repo` and a pinned `revision`), `files` (path, SHA-256, size),
`voices` and `default_voice`, `parameters` and `tunables`, `seeded`, plus
`copyright_notice` and `attribution` where the licence asks for them. Copy
the nearest existing entry.

Set `seeded` to `true` only when the seed decides what the model draws: two
draws of one Block with the same seed give the same audio, and with
different seeds different audio. Only a seeded entry offers the Seed dial.

The licence is one string, and it must be on the allow-list in
`catalog/licence_table.py` (`LICENCE_OBLIGATIONS`); an entry with any other
licence cannot load. The allow-list changes only by an amendment to ADR 0009.
For an MIT or BSD licence with no pinned upstream licence file, put the
holder line in `copyright_notice` and say in the PR where you read it.

`architecture` must name an Architecture in the registry, and a knob in
`tunables` must be one its Architecture reads: `check_parameters` refuses
either at Engine boot, and `tests/test_catalog_file.py` fails a committed
entry that does not resolve. Preview clips have no tool; make them by hand
(`docs/voice-previews.md`).

## 2. The Architecture

Skip this step if the model is a new checkpoint of an Architecture the
registry already has. It then needs only a Catalog entry.

Otherwise, add a package under `engine/src/readily_engine/loading/<id>/` that
answers the `Architecture` interface in `loading/architecture.py`:

- its Backend: `onnxruntime`, or `mlx-audio`, which Intel Macs and Linux lack;
- every file loading an entry reads, including sidecars a library reads for it;
- whether a Voice conditions on a preset or a Voice Reference;
- its warm-up text;
- its parameter schema;
- `load`, which returns a `Synthesizer`.

A `Synthesizer` has one method, `synthesize(text, voice, controls)`. It
returns the Block's audio as a `GeneratedAudio`, with word times in
`timings` when the model reports them and none otherwise. `controls` carries
the Catalog entry's knobs in `parameters`, the `decode_mode`, and the
resolved `seed`: a seeded entry's model starts its noise from
`controls.seed`, so the same Record draws the same audio. Nothing else reaches the model: the
producer never branches on which model it calls.

A StyleTTS2 export (Kokoro and Kitten are two) needs no package: add a
spec file under `loading/styletts2/` that builds a `Spec` — graph and
voices file names, the graph's tokens input, the symbol table, the phoneme
limit, the style archive's shape, and the dialect, respelling and repair
functions — and set `ARCHITECTURE = StyleTTS2Architecture(SPEC)`. A
`Spec` holds data and one-argument functions; a spec that wants a method
is a new Architecture.

Then register it in `loading/registry.py` with an import and a table line.
It stays a literal table because the Engine may not discover or import by
name at run time (Semgrep `engine-no-dynamic-import`, which keeps a Catalog
string from ever becoming a module: threat model B2). A new model is therefore
three touches: one Architecture, its registry entry and one Catalog entry.
Anything shared stays shared: the ONNX session options live in `loading/onnx.py`, and the
MLX lane with its gate and runaway cutoff lives in `loading/mlx_lane.py`.

Read the licence off the weights, and read every new dependency's
transitive licences, before any of this: no GPL, AGPL or LGPL, and the
Catalog's licence allowlist refuses an entry whose weights fail it. Loading
never goes to the network. Only the download module may.

## 3. Conformance

Add `engine/tests/architectures/test_<id>.py`, and in it:

```python
class TestConformance(Conformance):
    model_id = "new-model:small"  # the committed entry from step 1
    sample_rate = NEW_MODEL_SAMPLE_RATE  # None: whatever the Backend reports
    runaway_budget = False  # only if the graph returns one finished draw

    def promote(self, model_dir, entry):
        ...  # write the sidecars `load` parses: configs, voice files
```

The suite writes every other expected file as placeholder bytes. It then
reaches the Architecture through `synthesizer_for`, the way the Engine does,
with its Backend faked underneath:

- an ONNX graph answers with the scripted draw, or with `graphs[stem]` for
  an intermediate graph;
- `mlx_audio`'s `load` returns a fake model that replays the same draw.

It holds the Architecture to all of the following:

- a directory the store has not promoted is never loaded;
- a Voice the entry lacks is refused;
- audio comes back at the declared sample rate, or the Backend's;
- a silent draw raises `DegenerateDraw`;
- a draw that never ends is cut, later for a longer text, or, where
  `runaway_budget = False`, handed back whole;
- the warm-up record is one a Narration could store;
- the committed knobs survive the schema;
- an off-schema or out-of-range knob is refused at boot.

`tests/architectures/test_registry.py` fails while a registered
Architecture has no `Conformance` subclass. An Architecture on a third
Backend adds that Backend's fake to `fakes.py` and to `Conformance`'s
`backends` fixture.

```sh
uv run pytest tests/architectures/test_<id>.py
```

Nothing downloads and nothing imports MLX, so this runs on ubuntu. That run
goes in the PR description.
