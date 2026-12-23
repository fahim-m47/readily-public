"""The settings row of the new store: the chosen Voice, the playback speed, the
clean-up policy and each Voice's saved control overrides.

Saved overrides outlive the Catalog that accepted them, so every read drops
what the current entry no longer takes before composing.
"""

import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from pydantic import TypeAdapter, ValidationError

from readily_engine.audio import MAX_PLAYBACK_SPEED, MIN_PLAYBACK_SPEED
from readily_engine.catalog import CatalogEntry, Manifest
from readily_engine.catalog.controls import Overrides
from readily_engine.catalog.manifest import Effective

logger = logging.getLogger(__name__)

DEFAULT_AUDIO_BUDGET_BYTES = 5 * 1024**3

# The two clean-up numbers end up in SQLite and in datetime arithmetic, so the
# wire rejects values past these before they are committed. An age past a
# century is "never" with extra steps, and one far enough out would push the
# cut-off below datetime.min.
MAX_KEEP_AUDIO_DAYS = 36_500
MAX_AUDIO_BUDGET_BYTES = 2**63 - 1

_OVERRIDES: TypeAdapter[dict[str, dict[str, Overrides]]] = TypeAdapter(
    dict[str, dict[str, Overrides]]
)


class SettingsSchemaError(Exception):
    """The settings row is missing, so the store is not one this Engine made."""


class StaleSettings(Exception):
    """A change was built on settings the row no longer holds."""


@dataclass(frozen=True)
class StoredSettings:
    """The one settings row, as saved. `overrides` is every Voice's saved dials
    exactly as stored, so a Catalog that has since moved on may not admit some
    of them; `SettingsStore.admitted` is what the reader sees and
    `SettingsStore.control_overrides` what a Narration reads. `revision`
    names what the row holds, so a change can say which row it was built on."""

    model_id: str | None
    voice_id: str | None
    speed: float
    audio_budget_bytes: int
    keep_audio_days: int | None
    overrides: dict[str, dict[str, Overrides]]
    revision: str


# Names what a settings row holds: two rows have the same revision only when
# every column matches. Taken from the row itself rather than counted, so it
# needs no column of its own and an Engine started again on the same row
# names it the same.
def _revision(row: sqlite3.Row) -> str:
    return hashlib.sha256(json.dumps(list(row)).encode()).hexdigest()[:32]


class SettingsChange(TypedDict, total=False):
    """What one write may carry; an absent key leaves its field alone, which
    is how `keep_audio_days=None` (never clean up) differs from not saying.
    `overrides` replaces each named Voice's whole record, and an empty record
    restores that Voice's preset."""

    voice: tuple[str, str]
    speed: float
    audio_budget_bytes: int
    keep_audio_days: int | None
    overrides: dict[str, dict[str, Overrides]]


# Controls an earlier release stored and this one removed on purpose. They are
# dropped on read without a warning, since nothing about them is a surprise.
REMOVED_CONTROLS = frozenset({"prepare_first", "word_timing"})


class StoredControls:
    """The one rule for which stored Controls still count: a Voice's saved
    overrides, and the controls a Narration was made with, both outlive the
    Catalog that accepted them. The settings and the Producer share one for the
    life of the Engine, so a stale value is reported once a start, however
    often and by whichever it is read."""

    def __init__(self) -> None:
        self._reported: set[tuple[str, str, str | None]] = set()

    def admit(self, entry: CatalogEntry, voice_id: str, stored: Overrides) -> Overrides:
        """Keep what composes against the current entry. Drop a control the
        entry no longer declares or whose range no longer admits the value,
        and drop every one if what is left will not compose."""
        schema = entry.control_schema
        kept: Overrides = {}
        for name, value in stored.items():
            if name in REMOVED_CONTROLS:
                continue
            try:
                schema[name].validate_value(value)
            except (KeyError, ValueError):
                if self._first(entry, voice_id, name):
                    logger.warning(
                        "Dropping stored control %s=%r: %s no longer accepts it for %s",
                        name,
                        value,
                        entry.id,
                        voice_id,
                    )
                continue
            kept[name] = value
        try:
            entry.compose(kept)
        except ValueError:
            if self._first(entry, voice_id, None):
                logger.warning(
                    "Dropping every stored control for %s and %s: they no longer "
                    "compose against this entry",
                    entry.id,
                    voice_id,
                )
            return {}
        return kept

    # Whether this is the first report of `name` for the Voice, or of the
    # whole record when `name` is None.
    def _first(self, entry: CatalogEntry, voice_id: str, name: str | None) -> bool:
        key = (entry.id, voice_id, name)
        first = key not in self._reported
        self._reported.add(key)
        return first


# Copies the settings row of an old `readily.db` into the new store's row, as it
# is made. Reads the old file read-only and never writes it. Each field falls
# back to its default alone when the old value is one this build refuses: a
# Voice Model or Voice the Catalog no longer has (the two go together), a
# speed below the range, a saved-dials blob that does not parse, a budget or age
# out of range. A speed above the range arrives as the top speed. An absent,
# unreadable or unfamiliar old file leaves defaults.
def carry_old_settings(
    db: sqlite3.Connection, old_path: Path, catalog: Manifest
) -> None:
    if not old_path.exists():
        return
    try:
        with closing(
            sqlite3.connect(f"{old_path.absolute().as_uri()}?mode=ro", uri=True)
        ) as old:
            row = old.execute(
                "SELECT selected_model_id, selected_voice_id, speed, "
                "control_overrides, keep_audio_days, segment_budget_bytes "
                "FROM settings WHERE singleton = 1"
            ).fetchone()
    except sqlite3.DatabaseError:
        logger.warning("readily.db has no settings to carry over", exc_info=True)
        return
    if row is None:
        return
    model, voice, speed, overrides, days, budget = row
    entry = catalog.find(model) if isinstance(model, str) else None
    if entry is None or voice not in {v.id for v in entry.voices}:
        model = voice = None
    if isinstance(speed, float | int) and speed >= MIN_PLAYBACK_SPEED:
        speed = min(speed, MAX_PLAYBACK_SPEED)
    else:
        speed = 1.0
    try:
        _OVERRIDES.validate_json(overrides)
    except (ValidationError, TypeError):
        overrides = "{}"
    if not (isinstance(days, int) and 0 <= days <= MAX_KEEP_AUDIO_DAYS):
        days = None
    if not (isinstance(budget, int) and budget > 0):
        budget = DEFAULT_AUDIO_BUDGET_BYTES
    db.execute(
        "UPDATE settings SET model = ?, voice = ?, speed = ?, overrides = ?, "
        "keep_audio_days = ?, audio_budget_bytes = ? WHERE singleton = 1",
        (model, voice, speed, overrides, days, budget),
    )


class SettingsStore:
    """Reads and writes the one settings row through the store's connection.

    The shape, once. A dial is a Control: the Architecture declares it, the
    Catalog entry gives it a recommended value (its preset), and the Reader may
    override it per Voice Model and Voice. A row holds the chosen Voice, the
    playback speed, the two clean-up numbers and those overrides as one JSON
    map, `{model id: {voice id: {control: value}}}`. `GET /settings` returns the
    row with every override the current Catalog still admits; `PATCH /settings`
    changes any of it at once, and a value the Catalog does not admit is
    refused before anything is written. A Narration resolves its dials once,
    when it is made, and keeps them, so a change reaches the next Narration and
    never a stored one.

    `usage` measures the audio on disk and `sweep` applies the clean-up
    policy and returns the bytes it removed; both belong to the Narrations
    service, which knows which Narration is open. `controls` is the one
    StoredControls the Producer shares.
    """

    def __init__(
        self,
        read: Callable[[], AbstractContextManager[sqlite3.Connection]],
        write: Callable[[], AbstractContextManager[sqlite3.Connection]],
        usage: Callable[[], int],
        sweep: Callable[[], int],
        controls: StoredControls,
    ) -> None:
        self._read = read
        self._write = write
        self._usage = usage
        self._sweep = sweep
        self._controls = controls

    def row(self) -> sqlite3.Row:
        with self._read() as db:
            row: sqlite3.Row | None = db.execute(
                "SELECT * FROM settings WHERE singleton = 1"
            ).fetchone()
        if row is None:
            raise SettingsSchemaError("The settings row is missing")
        return row

    def stored(self) -> StoredSettings:
        row = self.row()
        return StoredSettings(
            model_id=row["model"],
            voice_id=row["voice"],
            # Earlier builds saved up to 4x; speech never played above the top speed.
            speed=min(float(row["speed"]), MAX_PLAYBACK_SPEED),
            audio_budget_bytes=int(row["audio_budget_bytes"]),
            keep_audio_days=row["keep_audio_days"],
            overrides=_OVERRIDES.validate_json(row["overrides"]),
            revision=_revision(row),
        )

    def audio_bytes(self) -> int:
        return self._usage()

    def update(self, change: SettingsChange, revision: str) -> int:
        """Apply `change` in one write, then the clean-up policy if it carried
        one, and answer the bytes that removed. Raises `StaleSettings`, having
        written nothing, unless the row is still the one `revision` names."""
        with self._write() as db:
            row = db.execute("SELECT * FROM settings WHERE singleton = 1").fetchone()
            if row is None:
                raise SettingsSchemaError("The settings row is missing")
            if _revision(row) != revision:
                raise StaleSettings
            model, voice = change.get("voice", (row["model"], row["voice"]))
            overrides = _OVERRIDES.validate_json(row["overrides"])
            for model_id, voices in change.get("overrides", {}).items():
                kept = overrides.setdefault(model_id, {})
                for voice_id, saved in voices.items():
                    if saved:
                        kept[voice_id] = saved
                    else:
                        kept.pop(voice_id, None)
                if not kept:
                    overrides.pop(model_id)
            db.execute(
                "UPDATE settings SET model = ?, voice = ?, speed = ?, "
                "audio_budget_bytes = ?, keep_audio_days = ?, overrides = ? "
                "WHERE singleton = 1",
                (
                    model,
                    voice,
                    change.get("speed", row["speed"]),
                    change.get("audio_budget_bytes", row["audio_budget_bytes"]),
                    change.get("keep_audio_days", row["keep_audio_days"]),
                    json.dumps(overrides, allow_nan=False),
                ),
            )
        if "audio_budget_bytes" in change or "keep_audio_days" in change:
            return self._sweep()
        return 0

    def effective_controls(self, entry: CatalogEntry, voice_id: str) -> Effective:
        """Compose the Voice's valid saved overrides over the current entry."""
        return entry.compose(self.control_overrides(entry, voice_id))

    def control_overrides(self, entry: CatalogEntry, voice_id: str) -> Overrides:
        saved = self.stored().overrides.get(entry.id, {}).get(voice_id, {})
        return self._controls.admit(entry, voice_id, saved)

    def admitted(
        self, catalog: Manifest, stored: StoredSettings
    ) -> dict[str, dict[str, Overrides]]:
        """The stored overrides still valid for the Voices the Catalog offers,
        leaving out a Voice none of whose overrides still count."""
        kept: dict[str, dict[str, Overrides]] = {}
        for model_id, voices in stored.overrides.items():
            entry = catalog.find(model_id)
            if entry is None:
                continue
            offered = {voice.id for voice in entry.voices}
            for voice_id, saved in voices.items():
                valid = self._controls.admit(entry, voice_id, saved)
                if voice_id in offered and valid:
                    kept.setdefault(entry.id, {})[voice_id] = valid
        return kept
