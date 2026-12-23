"""Clean-up: drop the audio of Narrations nobody has played for a while, then of
the least recently played until what is left fits the budget. A dropped
Narration stays in History and makes its audio again when it is opened."""

import shutil
import uuid
from collections.abc import Iterable
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path

from readily_engine.narration.blockfile import BLOCK_FILE_SUFFIX, block_path
from readily_engine.narration.settings import SettingsStore
from readily_engine.narration.store import NarrationStore, PlayedAudio

_TRASH_PREFIX = ".trash-"
_DELETING_PREFIX = ".deleting-"


# The bytes of `paths`, counting a file clean-up or the trash took after it was
# listed as none.
def _bytes(paths: Iterable[Path]) -> int:
    total = 0
    for path in paths:
        with suppress(OSError):
            total += path.stat().st_size
    return total


# Every byte of Block files under `files`, the figure Settings reports and the
# budget is held against. A folder waiting in the trash no longer counts.
def audio_bytes(files: Path) -> int:
    return _bytes(files.glob(f"[!.]*/*{BLOCK_FILE_SUFFIX}"))


# Take the folder `files/name` out of reach with one rename, so what holds the
# producer's lock stays fast. `empty_trash` does the slow deletion once the lock
# is released. A Narration's folder is recreated if it makes audio again.
def to_trash(files: Path, name: str) -> None:
    with suppress(FileNotFoundError):
        (files / name).rename(files / f"{_TRASH_PREFIX}{uuid.uuid4().hex}")


# Delete a Narration's row and folder. The folder is renamed first to a name
# that records the delete, so an Engine killed before the row goes has its
# delete finished by `remove_leftovers` at the next start. Nothing else at
# start removes audio: a missing row alone is no sign the reader deleted it.
def delete_narration(store: NarrationStore, files: Path, narration_id: str) -> None:
    with suppress(FileNotFoundError):
        (files / narration_id).rename(files / f"{_DELETING_PREFIX}{narration_id}")
    store.delete(narration_id)
    to_trash(files, f"{_DELETING_PREFIX}{narration_id}")


def empty_trash(files: Path) -> None:
    for folder in files.glob(f"{_TRASH_PREFIX}*"):
        shutil.rmtree(folder, ignore_errors=True)


# What an Engine that quit mid-write left behind: deletes it began, folders in
# the trash, and Block files that never got their final name. Run once at
# start, before anything makes a Block.
def remove_leftovers(store: NarrationStore, files: Path) -> None:
    for deleting in files.glob(f"{_DELETING_PREFIX}*"):
        store.delete(deleting.name.removeprefix(_DELETING_PREFIX))
        to_trash(files, deleting.name)
    empty_trash(files)
    for part in files.glob("[!.]*/.*.part"):
        part.unlink(missing_ok=True)


def _size(files: Path, narration: PlayedAudio) -> int:
    return _bytes(block_path(files, narration.id, n) for n in narration.ready)


def _drop(store: NarrationStore, files: Path, narration: PlayedAudio) -> None:
    store.drop_audio(narration.id)
    to_trash(files, narration.id)


# Apply the saved policy at `now` and return the bytes it freed. `open_ids`
# are Narrations with a stream open, which clean-up never takes, even over the
# budget. The caller holds off new streams while this runs.
def clean_up(
    store: NarrationStore,
    settings: SettingsStore,
    files: Path,
    open_ids: frozenset[str],
    now: datetime,
) -> int:
    row = settings.row()
    days: int | None = row["keep_audio_days"]
    budget = int(row["audio_budget_bytes"])
    candidates = [
        narration
        for narration in store.played_audio()
        if narration.id not in open_ids and narration.ready
    ]
    freed = 0
    if days is not None:
        cutoff = now - timedelta(days=days)
        for narration in [n for n in candidates if n.played_at <= cutoff]:
            freed += _size(files, narration)
            _drop(store, files, narration)
            candidates.remove(narration)
    total = audio_bytes(files)
    for narration in sorted(candidates, key=lambda n: n.played_at):
        if total <= budget:
            break
        size = _size(files, narration)
        _drop(store, files, narration)
        freed += size
        total -= size
    return freed
