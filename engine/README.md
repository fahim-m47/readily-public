# Readily Engine

The local service that downloads, verifies, and runs Voice Models to produce
Narrations ([ADR 0001](../docs/adr/0001-tauri-shell-python-engine.md)). The
`.app` ships no Python: a bundled `uv` provisions a pinned interpreter and
these wheels on first run, resolved by the committed `uv.lock`.

## Run it

```sh
uv run readily-engine
```

The Engine binds `127.0.0.1` on `READILY_ENGINE_PORT` (default `0`: the
OS assigns a free port) and announces the bound port on stdout as
`READILY_ENGINE_PORT=<port>` — only after the socket is held, so the
announced port is never up for grabs. The supervisor never sets the
variable; it learns the port from that announcement. Every route requires
the per-launch bearer token. In the app the Rust supervisor generates it
and hands it over via the `READILY_ENGINE_TOKEN` environment variable —
never argv. Standalone, the Engine generates one and prints it to stderr:

```sh
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:$PORT/health
```

## Application data

Production data lives in `Readily` in the platform's application-data
folder, which the shell names in `READILY_DATA_DIR`. A standalone Engine
falls back to `~/Library/Application Support/Readily/` on macOS and
`~/.local/share/Readily/` elsewhere. Exports go to `READILY_AUDIO_DIR`, or
`~/Documents/Readily`.

```text
~/Library/Application Support/Readily/
├── narrations.db
├── models/
├── narrations/
│   └── <narration-id>/<n>.wav
├── staging/
├── engine/
├── logs/
└── hf-home/
```

`narrations.db` is the durable Narration History and stays in Time Machine.
On macOS, `models/`, `narrations/`, and `engine/` are created with
`tmutil addexclusion` — they are reproducible downloads and cached speech,
not irreplaceable state. A refused exclusion is logged, but does not prevent
the Engine from starting.

Each Block of a Narration is one 24-bit mono WAV, `<n>.wav`, at the model's own
sample rate. The Engine stretches one for the player's speed when it serves
it, and joins them for Export, which is WAV everywhere and AAC/M4A where
macOS's `/usr/bin/afconvert` ships
([ADR 0015](../docs/adr/0015-segment-and-export-encoding-off-darwin.md)).
History HTTP responses never expose paths. A database or `segments/` folder
left by an older version is not read, converted or deleted.

Browser origins are the webview's alone. A debug build of the supervisor
sets `READILY_ENGINE_ALLOW_DEV_ORIGIN=1` to additionally admit Vite's
`http://127.0.0.1:1420`; a shipped app never does. Running the Engine by
hand behind `bun run dev` needs that variable set too.

Under the supervisor (`READILY_ENGINE_SUPERVISED=1`) the Engine also
watches its stdin: the supervisor holds the other end of that pipe for as
long as it lives, so however the app dies — quit, crash, force-quit — the
Engine sees EOF and exits instead of leaving an orphan listening on
loopback. Standalone runs skip the watchdog; their stdin is a terminal.

## One registry, five Architectures

A Catalog entry's `architecture` names the code that runs it — one package
under `loading/`, or one spec file in a family package, registered in
`loading/registry.py` under that id — and
that is the only thing `synthesizer_for` reads to choose a loader (ADR
0014). Two entries can share a runtime without sharing an Architecture:
`kokoro:82m` and `kitten-tts:15m` are both StyleTTS2 descendants on
onnxruntime, so `loading/styletts2/` runs both with one synthesizer and
registers each as its own Architecture off a `Spec` — the graph's
input name, the symbol table, the style archive's shape, the dialect rule,
the respelling, the repair chain — in `styletts2/kokoro.py` and
`styletts2/kitten.py`. A third StyleTTS2 export is a third spec file, not
a module; a `Spec` names data and one-argument functions, never a
method. `supertonic:66m` shares only the runtime, running four graphs with
no G2P at all. An id the registry
does not know is refused at Engine boot
rather than defaulted, because handing a new entry the wrong Architecture's inputs
fails deep inside the runtime instead of at the seam that chose wrong. The
registry is a literal table — one line per model, never populated by
`importlib` — so the licence gate sees every shipped Architecture in-tree.

Each Architecture declares what its consumers need: the files loading an
entry reads (`expected_files(entry)`, checked against every committed entry by
`tests/architectures/test_registry.py`), how a Voice conditions it (`preset` or
`reference`), its warm-up text, and its parameter schema. What Architectures genuinely share
stays beside them: the ONNX session options in `loading/onnx.py`, the
Misaki G2P that keeps espeak out of the tree in `loading/styletts2/`, and
in `loading/mlx_lane.py` the streaming, accept gate, crackle scrubber and
runaway cutoff over one small `generate` per MLX Architecture. Qwen3-TTS
(`loading/qwen3/`) conditions on a Voice Reference decoded by
`loading/references.py`; Chatterbox Turbo (`loading/chatterbox_turbo/`)
uses the voice baked into its weights.

Each Architecture owns whatever its own weights need afterwards. Kokoro comes off
its graph needing only a declick; Kitten rides a drifting DC bias, overshoots
full scale, and crackles in its own pauses, and its `Spec`'s repair in
`loading/styletts2/kitten.py` fixes all three in an order the file documents.

What every Architecture owes a Narration is enforced once, not per
Architecture: `LazySynthesizer` refuses a Voice the entry does not offer
before anything loads, and turns a silent draw into a `DegenerateDraw` the
worker redraws. "Supported" means the conformance suite passes
(`tests/architectures/conformance.py`), and a model ships when that suite
and a listening check both pass — the steps are in
[Adding a Voice Model](../docs/adding-a-model.md).

## Layout is a security boundary

The subpackages of `readily_engine` are the stable targets of the threat
model's review triggers and the Semgrep rules in `../.semgrep/`
([threat model](../docs/threat-model.md)):

| Package | Boundary |
|---|---|
| `catalog/` | parses the baked Catalog Manifest — the trust root deciding what the Engine may fetch and run; offline and pure (B1) |
| `download/` | the ONLY package that may touch the network, and owner of the HF environment policy (B1, Egress) |
| `store/` | staging → verify → atomic promote, re-verified at startup; zero network (B1) |
| `loading/` | the ONLY package that may call model loaders; promoted paths only (B2) |
| `server/` | owns the bind (`serve()`, loopback only, announced on stdout only once held), token sourcing + bearer auth, Origin allowlist, and how long the listener lives (B3) |

Moving or renaming any of these means updating the threat model's
review-trigger table and every Semgrep rule that names the path — in the
same PR.

## Test layout

Unit tests (`tests/`) must not import `mlx`: they run on ubuntu, where no
MLX wheel exists, so an `mlx` import is a hard failure by construction. The
real MLX path belongs to the macOS smoke lane. **No model downloads or
inference in unit tests, ever.**

`tests/architectures/` is laid out the way `loading/` is: one file per
Architecture, plus what they share.

| File | Holds |
|---|---|
| `conformance.py` | `Conformance`: what every Architecture owes, run across `synthesizer_for` with the Backend faked underneath |
| `fakes.py` | one fake per Backend family (`FakeOnnxRuntime`, `FakeMlx`), the scripted MLX model, the store's promoted-directory answer |
| `test_<architecture>.py` | that Architecture's `TestConformance` subclass, and tests for only what is unique to it (Kokoro's dialects, Kitten's respelling and repairs, Supertonic's four graphs, Qwen3-TTS's Voice Reference) |
| `test_styletts2.py` | the StyleTTS2 family synthesizer over a synthetic `Spec`: every seam a spec file can set |
| `test_registry.py` | every registered Architecture answers the whole interface and runs conformance |
| `test_mlx_lane.py`, `test_lazy_synthesizer.py`, `test_references.py`, `test_styletts2_timings.py` | the shared machinery beneath the Architectures |

A behaviour every Architecture must have is a conformance test, never a
copy in each Architecture's file. `conftest.ENTRY` and
`generation_fakes.record()` name no Architecture, so a test that needs one
names it.
