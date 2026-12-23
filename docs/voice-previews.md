# Voice Preview clips

The bundled clips that let any Voice be auditioned before its
Voice Model is downloaded (ADR 0003's consequences: "the catalog browser
works fully offline: voice metadata and bundled Voice Preview clips …
~4–8MB").

They live in `public/previews/`, which Vite copies into the bundle verbatim
— this document is here rather than there so it does not ship inside the app.

They are **app resources, not Engine ones**. The Catalog sheet loads them
from that directory over the webview's own origin — no Engine route, no
network call — which is what makes an audition work with the network off and
nothing on disk.

## Layout

One `.m4a` per Voice, at the path the Catalog Manifest's `preview` field
names for that Voice, relative to `public/previews/`:

```
public/previews/<model-name>/<tag>/<voice-id>.m4a
```

A Voice whose `preview` is `null` has no clip yet, and the sheet says so
rather than guessing at a path.

## Head and tail

A clip is not a raw Block. Blocks are trimmed hard to the speech, so a
preview encoded from one would begin and end on a step and an audition would
open and close with a click. Each clip was padded with 200ms of silence in
front of the speech and 400ms behind it, and the speech faded in over 15ms
and out over 80ms.

This dressing is preview-only. Nothing here changes how a Voice sounds inside
a Narration.

## Regenerating them

The tool that made the clips (`readily-curate`) is gone, along with the
qualification harness it ran. The committed clips are the record: they ship
as they are, and the manifest's `preview` path for a Voice names one. A new
clip is encoded to `.m4a` at the path above and named in the manifest by hand.
Commit a clip only when its entry changed, since AAC output is not
bit-reproducible across encoder versions.
