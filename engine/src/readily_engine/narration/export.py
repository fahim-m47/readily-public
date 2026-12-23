"""Where an Export lands and what it is called.

A Narration is never materialized as an internal file. A single audio file
exists only because the user asked for one: the Narrations service writes it
into the Readily folder in Documents, so every Export sits in one place the
reader can find, and these helpers name it and publish it without ever
overwriting an earlier one.
"""

import os
import re
from pathlib import Path

from readily_engine.audio.encoding import AudioEncodingError

# The longest name an Export takes from its Source, in code points. Long
# enough to tell two reads apart in the Finder, short enough to fit its column.
_NAME_LENGTH = 48

# How many " 2", " 3"… suffixes Export tries before it gives up on a name.
_NAME_ATTEMPTS = 1000


def default_audio_folder() -> Path:
    """Where every Export lands: `Readily` in the reader's Documents.

    The shell resolves the platform's Documents folder, which on Linux can
    be anywhere the desktop says, and names the result in READILY_AUDIO_DIR
    (`src-tauri/src/data.rs`). It opens the same folder for its "Open audio
    folder" button, so the two cannot disagree. A standalone run falls back
    to `~/Documents`.
    """
    override = os.environ.get("READILY_AUDIO_DIR")
    if override:
        return Path(override)
    return Path.home() / "Documents" / "Readily"


def file_stem(source: str) -> str:
    """An Export's file name, without its extension: the Source's own first
    words, flattened to one line and stripped of what a file name cannot
    carry. Never empty, never a hidden file, and never ending in a dot, which
    would double the one before the extension.
    """
    cleaned = re.sub(r"[/\\:]", " ", source)
    cleaned = "".join(
        " " if character.isspace() or not character.isprintable() else character
        for character in cleaned
    )
    cleaned = " ".join(cleaned.split()).lstrip(". ")
    return cleaned[:_NAME_LENGTH].rstrip(". ") or "Narration"


def publish_export(temporary: Path, folder: Path, stem: str, extension: str) -> Path:
    """Move a finished Export to the first free name in `folder`.

    Never over an existing file: a reader's earlier Export of the same
    Source is theirs to keep. The finished file is hard-linked to the name,
    which claims it and publishes it in one atomic step, so the name never
    exists holding less than the whole Export, even if the Engine is killed.
    """
    for attempt in range(1, _NAME_ATTEMPTS + 1):
        suffix = "" if attempt == 1 else f" {attempt}"
        candidate = folder / f"{stem}{suffix}.{extension}"
        try:
            os.link(temporary, candidate)
        except FileExistsError:
            continue
        return candidate
    raise AudioEncodingError("Every name for this Export is already taken")
