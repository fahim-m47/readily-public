# The Engine wire, v1

The frozen conventions for talking to the Engine over its loopback HTTP+SSE
API (ADR 0001 §4). This document is the client contract: everything here is
enough to write a client without reading Engine source, and
`engine/tests/test_server_wire.py` pins it. New *routes* do not change
these conventions.

## Reaching the Engine

The Engine listens on `http://127.0.0.1:<port>`, where the port is chosen by
the OS at each launch. Nothing binds beyond loopback, ever (threat model B3).

Inside the app, the webview learns where the Engine is through two Tauri
commands provided by the supervisor:

- `engine_status` → the supervisor's view of the Engine:
  `{"state": "provisioning" | "starting" | "ready" | "restarting" | "failed", …}`
  (`ready` carries `port`; `starting`/`restarting` carry `attempt`;
  `restarting` carries `retryInMs`; `failed` carries `reason`). The webview
  polls it; the supervisor emits no Tauri events.
  `provisioning` is the first-run environment build and is published only
  when there is one to do — a launch whose environment already matches the
  lockfile never passes through it. It carries `note`: the last line `uv`
  wrote, republished as it arrives, or `null` before it has written one.
  There is no percentage to go with it — the wheels are resolved as the
  build goes — so `note` is the only progress this step has.
- `engine_config` → `{"port": number, "token": string}`, or `null` whenever
  the Engine is not ready.
- `engine_retry` → start the Engine over after the supervisor gave up.
  `failed` is not terminal: the supervisor waits there until this is called
  (or the app quits), and the status then moves back through
  `provisioning`/`starting` with a fresh restart budget. A no-op in every
  other state, and it carries no arguments.

A restarted Engine gets a **new port and a new token**, so a client must
re-read `engine_config` every time the status becomes `ready`, and must
treat a dropped SSE connection as "go back and ask the supervisor again".

Outside the app (tests, curl), run the Engine by hand: it announces
`READILY_ENGINE_PORT=<port>` on stdout after binding, and reads its token
from the `READILY_ENGINE_TOKEN` environment variable (generating and
printing one to stderr when unset).

## Auth

Every HTTP request carries the per-launch bearer token:

```
Authorization: Bearer <token>
```

- A missing or wrong token gets `401` with the error envelope below
  (`code: "unauthorized"`), on every route including `/health`. Routes are
  not enumerable without the token.
- Requests bearing a browser `Origin` header outside the allowlist get
  `403` (`code: "forbidden_origin"`). The allowlist is the webview's origin
  `tauri://localhost`, plus `http://127.0.0.1:1420` only when a debug
  supervisor sets `READILY_ENGINE_ALLOW_DEV_ORIGIN=1`. Requests with no
  `Origin` (curl, the supervisor) pass — the token is their gate.
- The browser's credential-free CORS preflight (`OPTIONS`) is answered for
  allowlisted origins without a token; a foreign origin's preflight gets a
  `400` with no `access-control-allow-origin`, so the browser never sends
  the real request.
- WebSocket handshakes are refused outright. The wire is HTTP and SSE only.

## Versioning

- These compatibility rules start when Readily ships its first release.
  Before then, an unreleased v1 shape may be corrected without adding a
  version that no released client consumed.
- `/v1/sources/fetch` lives under `/v1`. `/settings` has no prefix but is
  versioned all the same: its replies carry `"version": 1`. `/health`,
  `/narrations`, `/models` and their streams are unversioned and carry no
  `version` field.
- Every JSON payload on a versioned route — success bodies, error envelopes,
  SSE event data — carries `"version": 1`. A client must reject a payload
  whose version it does not know rather than guess at its shape.
- Breaking changes mean `/v2` and `"version": 2`; v1 shapes never mutate.
  A v1 shape may gain a field; no field is ever removed or retyped, so a
  client keeps reading the fields it knows and ignores the rest.

## Errors

Every error, from middleware or route, is this one envelope. The sole
exception is a foreign origin's CORS preflight: the CORS layer answers it
before any route, so it is a `400` carrying the plain-text body
`Disallowed CORS origin` rather than an envelope. It does echo the
allowlist's `access-control-allow-methods` and
`access-control-allow-headers` — those describe the allowlist, not this
origin, and are inert without the `access-control-allow-origin` the layer
withholds, which is what makes the browser fail the preflight.

An error answered to an allowlisted origin carries its
`access-control-allow-origin`, `500` included, so the webview reads the
envelope instead of a failed fetch.

```json
{"error": {"version": 1, "code": "<code>", "message": "<sentence>"}}
```

`code` is the machine-readable part and is stable; `message` is a
human-readable sentence and is not for switching on. The v1 codes:

| HTTP | `code`                 | Meaning                                            |
| ---- | ---------------------- | -------------------------------------------------- |
| 401  | `unauthorized`         | Missing or wrong bearer token.                     |
| 403  | `forbidden_origin`     | Browser origin outside the allowlist.              |
| 422  | `invalid_request`      | Body does not match the route's v1 contract.       |
| 422  | `invalid_control`      | A dial value its declaration refuses; see below.   |
| 404  | `not_found`            | No such route (authenticated requests only).       |
| 405  | `method_not_allowed`   | Route exists, method does not; echoes `Allow`.     |
| 404  | `unknown_model`        | The model reference names no Catalog entry.        |
| 409  | `model_not_installed`  | Narrating needs a model that is not downloaded.    |
| 409  | `model_unsupported`    | This machine lacks what the model runs on.         |
| 409  | `model_busy`          | A download is running; one at a time.              |
| 409  | `store_unwritable`    | A delete could not remove the model's folder.      |
| 503  | `engine_unavailable`   | The Engine cannot start a Narration right now.     |
| 409  | `export_not_ready`     | A Block of the Narration is still pending.         |
| 409  | `settings_changed`     | A settings change built on settings since replaced.|
| 422  | `link_refused`         | The link, or a redirect it led to, is not a public https page. |
| 502  | `link_unreachable`     | The linked page could not be fetched.              |
| 502  | `link_too_large`       | The linked page is over 4 MiB.                     |
| 502  | `link_not_a_page`      | The link is not an HTML or plain-text page.        |
| 500  | `internal_error`       | Unexpected failure; details stay in the Engine log.|

Internal details never reach the wire — `message` is a fixed sentence per
code, not an exception string. The one exception is `invalid_control`,
whose sentence names the dial and what it takes so a reader can fix it.

## Routes

### `GET /health`

`200` `{"status": "ok"}`. The supervisor's liveness probe; token required
like everything else.

### `GET /models`

The picker's data source: enumerate the Catalog, each entry with what is on
disk. The Manifest is baked into the release (ADR 0003 §1), so this answers
offline with no models downloaded. Model references in the routes below
follow Catalog resolution: a full `name:tag` names one entry, a bare `name`
resolves to its default tag. The body carries no `version` field.

```json
{
  "defaultModelId": "kokoro:82m",
  "defaultFastModelId": "supertonic:99m",
  "models": [
    {
      "id": "kokoro:82m",
      "name": "Kokoro",
      "tier": "instant",
      "state": {"kind": "available", "bytes": 353746785},
      "licenseTerms": {
        "id": "Apache-2.0",
        "name": "Apache 2.0",
        "bindsReader": false,
        "credit": null,
        "attribution": null,
        "text": "Apache License\nVersion 2.0, January 2004\n…"
      },
      "referenceLicenses": [],
      "sampleRate": 24000,
      "ramClassGb": 0.5,
      "voices": [
        {
          "id": "af_heart",
          "name": "Heart (Female)",
          "language": "en-US",
          "preview": "kokoro/82m/af_heart.m4a"
        }
      ],
      "defaultVoiceId": "af_heart",
      "runsHere": true
    }
  ]
}
```

`state` is `{"kind": "available", "bytes": <what installing would fetch>}`
or `{"kind": "installed", "diskBytes": <measured usage>}`. `installed`
means verified and promoted — the store's invariant (ADR 0003 §3) makes
those the same thing. A download in progress, or one that failed, is not a
state the Engine reports: the webview knows the pull it has open.

An entry carries what a user chooses between — Tier, Voices, licence,
memory class, download cost — and never the pinning facts behind it: file
hashes and the Backend stay off the wire (CONTEXT.md: Backend is not user
vocabulary).

Each entry also carries `parameters`, the controls a user may change, and
`presets`, the value each one has before the Reader changes it. A declaration
names its `label`, `unit`, `description` and `kind`, and a numeric one adds
`hardRange`, `recommendedRange` (`null` when the entry recommends nothing
narrower) and `nullable`; a range is `{"min", "max", "minExclusive"}` with
`max: null` for an open end. Those wire keys are camelCase while the
Manifest writes the same fields snake_case. `presets` holds one value per declared control, for the entry and
every Voice alike. See [Declared controls](controls.md) for what a control
means and `PATCH /settings` for changing one.

- `defaultModelId` is what this machine narrates with before anyone
  chooses. It is the Manifest's default unless that entry's Backend is not
  here (the Intel build has no MLX), when it is `defaultFastModelId`
  instead; the Manifest's default is the answer only when neither runs.
- `defaultFastModelId` is the Manifest's own pick for the way out of a wait:
  the instant-Tier entry the shell offers while an expressive Narration is
  still being synthesized, when that entry is installed. `null` when the
  Manifest names none; absent from an Engine older than the field.
- `licenseTerms` is the entry's licence in full, so the launch screen can
  show the text before the reader accepts it (ADR 0009 §3-4 and its
  first-launch amendment).
  `id` is the Manifest's licence id; `name` is what the sheet prints. `bindsReader`
  is a fact about the licence, not the entry: when true, the licence binds
  whoever runs the weights. The app asks for every licence at first launch
  either way, so it is informational. `credit` is a line the licence asks the UI to display ("Built
  with Llama"), or `null`. `attribution` is where the weights came from,
  and is an object only for an entry whose licence asks for it — CC-BY
  §3(a)(1) is the only allowlisted one that does (ADR 0009 §2), and it is
  `null` everywhere else. When present it carries what that clause asks
  for: `creator`, `copyrightNotice`, `warrantyNotice`, a `source` page for
  the pinned upstream revision, and whether Readily `modified` the files it
  hands out. The creator, copyright notice, and modification fact are
  explicit attribution data on the entry. The warranty notice comes from
  the licence's obligations.
  Whether
  a licence asks is the Engine's decision, so a client renders the block
  when it is there and never switches on a licence id. `text` is the
  canonical licence text the app bundles, never fetched.

- `referenceLicenses` credits the **Voice Reference** clips a cloning
  entry's Voices are cut from, for the clips Readily did not record
  itself. It is one block per licence, so the text travels once however
  many Voices share it:
  `{id, name, text, warrantyNotice, clips: [{voice, creator, copyrightNotice, source, modified}]}`,
  where `voice` is the Voice id the clip conditions and `source` is the
  corpus page the credit points at. The same allowlist that admits
  weights admits clips (ADR 0009, clip amendment), and only a licence
  that asks for attribution has a block, so a client renders what is
  there and never switches on a licence id. The list is empty for a
  preset model, and for an entry whose clips are all Readily's own.
  Blocks come in the order the Voices do.

- `runsHere` is whether this machine can run the entry at all. It is
  `false` for the expressive Tier on a machine without the MLX lane (an
  Intel Mac, Linux), and such an entry cannot be downloaded or narrated
  with: speech, resume, an Export that must synthesize and a re-roll all
  answer `409 model_unsupported`, even when the entry is on disk (the
  Apple-silicon build can fill a data directory the Intel build then
  opens). Deleting it still works. The picker shows it disabled rather
  than hiding it. Which Backend is missing stays the Engine's business.
- `sampleRate` is the rate, in Hz, of every Block the entry makes, so the
  webview can open its audio output inside the click before a Block exists.
  It is `null` while only the entry's Backend knows it once loaded (the MLX
  entries), and a client then cannot open the output.
- `ramClassGb` is a class, not a measurement: roughly what running the
  entry costs in memory, for a client that wants to say so before a
  download. Compared against the machine it warns, it never blocks.
- `preview` names a Voice's bundled **Voice Preview** clip as a path
  relative to the app's own preview root — an `.m4a` the client loads from
  its bundle, never from the Engine and never from the network, which is
  what lets a Voice be auditioned offline before its model exists on disk
  (ADR 0003). It is `null` for a Voice whose clip has not yet been
  made, and a client shows that Voice as having no preview rather
  than guessing at a path.

### `POST /models/{model}/pull`

Download a model, as SSE (same framing as the Narration stream). One
download runs at a time, and the request is the download: closing it — the
reader's Cancel, a reload, a quit — cancels the download. Staged bytes stay
for the next pull to resume. Events:

```
event: progress
data: {"phase": "downloading", "receivedBytes": 120000000, "totalBytes": 353746785}

event: done
data: {}

event: failed
data: {"code": "download_failed", "message": "<sentence>"}
```

- `progress` repeats roughly every 250ms. `phase` is `downloading`, then
  `verifying` once every file is staged and its SHA-256 is being checked
  against the Catalog Manifest's pinned hash. Files are promoted by one
  atomic rename only when they match.
- `done` ends the stream: the model is installed. Pulling an installed
  model answers `done` at once.
- `failed` ends the stream with one of `download_failed` (network —
  pulling again resumes where it stopped), `verification_failed` (the
  bytes did not match the pinned hashes; the staged files were discarded
  and a retry starts clean), `store_unwritable` (a broken copy sits in a
  folder the Engine cannot write; the message names the folder) or
  `insufficient_disk_space` (nothing was fetched; a retry works once there
  is room).

Refused before any byte is fetched: `404 unknown_model` for an id outside
the Catalog, `409 model_unsupported` for an entry whose `runsHere` is
`false`, and `409 model_busy` while another pull runs — there is no queue.
A pull the Engine exits during leaves the staging folder behind, and the
next start repairs it as it repairs any store.

### `DELETE /models/{model}`

Delete a model's files, and any staged partial download, from disk. `204`,
also when nothing was installed. `409 model_busy` while that model is being
pulled; another model's delete is not held up. `409 store_unwritable` when
its folder cannot be written, with the model still installed. An id outside
the Catalog is `404 unknown_model`.

### `POST /v1/sources/fetch`

Fetch the page behind a link the reader asked to read, for the webview to
turn into a Source. Body `{"url": "<https URL>"}`, 1–2048 characters and
nothing else. `200` with the page's bytes exactly as fetched, not JSON and
not versioned: the body is the page. `Content-Type` is `text/html` or
`text/plain`, followed by `; charset=<label>` only when the page's own
header named a well-formed one; otherwise the webview looks in the page.

The Engine fetches only what `download/link.py` allows (threat model,
egress inventory row 5): https with no credentials in the URL, to a host
whose every DNS answer is a public address, following at most five
redirects, each checked the same way; at most 4 MiB, within 30 seconds.

- `422 link_refused`: not https, credentials in the URL, or the host or a
  redirect's host is not on the public internet. The refused host is never
  contacted.
- `502 link_unreachable`: DNS, connection, TLS or timeout failure, an HTTP
  error status, too many redirects, or a compressed body.
- `502 link_too_large`: the body is over 4 MiB.
- `502 link_not_a_page`: the page is not `text/html` or `text/plain`.

### `POST /narrations`

Start a Narration. The body names the Source, the Voice Model and Voice:

```json
{"source": "Text to read.", "model": "kokoro:82m", "voice": "af_heart"}
```

`201` `{"id": "…"}`. The Engine cuts the Source into Blocks and makes their
Block files, one at a time, in the background; the stream below reports each
as it is written. `404 unknown_model` and `422 invalid_request` for a model or
Voice the Catalog does not have. `422 invalid_request` for a Source longer than
1,000,000 characters, counted in code points, before it is cut. `409` with
`model_not_installed` or `model_unsupported` when this machine cannot narrate
with the model.
The Engine resolves the Controls from the Reader's saved Overrides over the
entry's presets (`/settings`) when the Narration starts, and the Narration
keeps them: a later change reaches the next Narration, never this one.

### `GET /narrations/{id}/events`

One SSE stream per open Narration, read with a streamed `fetch` (see
[SSE framing](#sse-framing)). The first message is the whole state, so there
is no separate read and no race between a read and a subscription:

```
event: snapshot
data: {"narration": {"id", "source", "model", "voice", "controls", "createdAt",
                     "cursor": {"block", "offsetSec"}},
       "blocks": [{"n", "start", "end", "boundary", "state"}]}
event: block      // each time one Block changes state
data: {"n": 2, "state": {"kind": "ready", …}}
event: done       // every Block is ready or failed
```

`state.kind` is `pending`, `making` (the Block in hand, held in memory only),
`ready` (`speechSec`, `pauseSec`, `madeInSec`, and `words` with 1x times) or
`failed` (`message`). `start` and `end` are character offsets in the Source;
every duration is in 1x source time. The Engine makes Blocks while a
stream is open, one at a time and never twice, starting at the first pending
Block at or after the cursor; it works on the newest open Narration.
`404 not_found` for an unknown id.

### `GET /narrations/{id}/blocks/{n}?speed=`

The Block file, `audio/wav`: mono 24-bit WAV at the model's own sample rate,
its speech followed by the authored pause. At `speed=1` (the default) it is
the stored file; otherwise the Engine stretches the speech and shortens the
pause for that speed and sends the result, which is stored nowhere. `speed`
is `0.5` through `3.0`. The response carries `X-Readily-Speech-Seconds`, the
stretched speech length, which the Engine lists in
`Access-Control-Expose-Headers`; a client scales the 1x word times by that
over `speechSec`. A Block whose file was cleaned up is made again first.

### `PATCH /narrations/{id}/cursor`

Save where the Reader is: `{"block": 3, "offsetSec": 1.25}`, in 1x source
time inside that Block. `204`. A negative value is `422 invalid_request`.

### `GET /narrations`

The Narrations that were kept, newest first, each with a preview of its
Source, model, Voice, times, cursor, and counts of ready and failed Blocks
and the seconds of audio made.

### `DELETE /narrations/{id}`

Remove the Narration and its Block files and end its stream. `204`.

### `POST /narrations/{id}/export`

Write the whole Narration to one file in the audio folder (`Readily` in
Documents, or `READILY_AUDIO_DIR`): `{"format": "wav"}` or `{"format": "m4a"}`
(`m4a` only where macOS's `afconvert` ships, else `422 invalid_request`). `200` `{"path": "…"}`. The file
is named from the Source and never replaces one already there. It is the
Block files joined, so Export holds what the Reader heard.
`409 export_not_ready` while a Block is still pending.


### `GET /settings`

Everything the Reader has chosen, in one read:

```json
{
  "version": 1,
  "revision": "5f0c3a9e1d2b4c6a8e7f9a0b1c2d3e4f",
  "modelId": "supertonic:66m",
  "voiceId": "M1",
  "speed": 1.5,
  "audioBudgetBytes": 5368709120,
  "keepAudioDays": null,
  "diskUsage": {"modelsBytes": 353746785, "audioBytes": 1048576},
  "overrides": {"supertonic:66m": {"M1": {"steps": 12, "seed": 42}}}
}
```

`modelId` and `voiceId` are resolved, not echoed: before anything has been
chosen they are the Catalog's `defaultModelId` and that entry's default
Voice, and a stored model a later release retired, or whose `runsHere` is
`false`, falls back the same way. A stored Voice its model no longer offers
falls back to that model's default. Being installed is not part of this
answer; narrating with a model that is not answers `409 model_not_installed`.

`speed` is the persisted Playback Speed, `0.5` through `3.0`. The Engine only
keeps the number: the player passes it as `speed` when it fetches a Block.
A speed an earlier build saved above `3.0` reads as `3.0`. Block files, saved
pauses, cursors and Export stay in source time.

`audioBudgetBytes` applies only to Block files, not downloaded models.
`keepAudioDays: null` means Never. Retention uses each Narration's
`lastPlayedAt`; a dropped Narration stays in the list and makes its audio
again when it is opened. `audioBytes` is what the Block files occupy right
now, which may exceed the budget: it is applied when the policy changes and
on the Engine's retention schedule.

`diskUsage` is `null` unless the request asks for it with
`?diskUsage=true`, on this route or on `PATCH`: measuring walks every
downloaded model and every Block file, so only the view that shows the
figures asks.

`overrides` is sparse, keyed by model id, then Voice id, then control name.
It holds only values the Catalog still admits: an override a later Catalog
no longer declares or no longer accepts is left out, so the Voice quietly
returns to its preset. Presets are in `GET /models` (`presets`).

`revision` names the stored settings the reply was read from. It is opaque:
compare it, never parse it. It changes whenever any stored setting changes,
and it is the same for an Engine started again on the same settings.

`503 engine_unavailable` when storage is not up.

### `PATCH /settings`

Change any subset of the settings above. Unknown fields are rejected
(`422 invalid_request`), and so is any invalid value, in which case nothing
is written:

```json
{"revision": "5f0c3a9e1d2b4c6a8e7f9a0b1c2d3e4f",
 "modelId": "supertonic:66m", "voiceId": "M1", "speed": 1.5,
 "audioBudgetBytes": 5368709120, "keepAudioDays": 30,
 "overrides": {"supertonic:66m": {"M1": {"steps": 12}}}}
```

1. `revision` is required: the `revision` of the reply the change was built
   on. If the stored settings have changed since, nothing is written and the
   answer is `409 settings_changed`. Read the settings again and build the
   change on what that read returns. This is how a change never overwrites a
   setting the client has not seen, such as one stored by an earlier `PATCH`
   whose answer was lost.
2. `modelId` and `voiceId` come together. `modelId` follows Catalog
   resolution (a bare `name` resolves to its default tag) and is stored
   resolved; an unresolvable reference is `404 unknown_model`, a `voiceId`
   the entry does not offer is `422`. Choosing a Voice leaves `speed` alone.
3. `speed` is a finite number from `0.5` through `3.0`.
4. `audioBudgetBytes` is a whole number from `1` to `9223372036854775807`
   (a JavaScript client cannot represent more than `2^53 - 1`).
5. `keepAudioDays` is `null` or a whole number from `0` to `36500`. `0`
   means keep nothing: every Block file goes on the next sweep.
   It is the only field that may be `null`; a `null` for any other field
   refuses the whole request.
6. `overrides` replaces the whole record of each Voice it names and leaves
   other Voices alone; `{}` for a Voice restores its presets. Every key must
   be a control the entry declares and every value must satisfy that
   declaration. A key the entry does not declare, a value its dial refuses,
   and a first Block longer than the Block budget, is `422 invalid_control`,
   whose `message` says which dial and what it takes, in the dial's own label. The two budgets
   are checked together, so a reader moving both moves the one that keeps
   the pair valid first.

The response has the `GET` shape after the change has been applied
synchronously, plus `evictedBytes`: what this application removed, counted
by the sweep as it deleted (`0` when nothing went). A client cannot compute
it from two `audioBytes` readings, because the retention schedule and a
Narration being made change the total in between.

A changed dial reaches the next Narration only. A saved Narration keeps the
Controls it was made with.

## SSE framing

Read a stream with a **streamed `fetch`**, not `EventSource`:
`EventSource` cannot send the `Authorization` header. Parse
`text/event-stream` framing from the response body: events are separated by
a blank line; a line's field is everything before the first `:` and its
value the rest, with one optional leading space stripped.

Every SSE stream opens with `retry: 1000` (a reconnect hint). `id`
increments from 1 per connection, and `data` is one line of JSON. The
Narration stream carries `snapshot`, `block` and `done` events (above); the
pull stream carries `progress` events, each a complete reading of the
download so a missed one is harmless, then `done` or `failed`.

## Failed Blocks

A Block that fails is `failed` and is left out of playback and Export, with its
pause. Playback Speed is absent from the Generation Record, and so are the
saved Overrides: a record holds the resolved values.
