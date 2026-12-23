"""The /settings pair: the one resource that holds what a reader has chosen.

`GET /settings` answers the whole row and `PATCH /settings` changes any part
of it in one write. Mounted on the same app as everything else, so the launch
token and the webview-only Origin allowlist admit both (threat model B3).
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from readily_engine.audio import MAX_PLAYBACK_SPEED, MIN_PLAYBACK_SPEED
from readily_engine.catalog import CatalogEntry, Manifest
from readily_engine.catalog.controls import (
    Overrides,
    Refusal,
)
from readily_engine.narration.settings import (
    MAX_AUDIO_BUDGET_BYTES,
    MAX_KEEP_AUDIO_DAYS,
    SettingsChange,
    SettingsStore,
    StaleSettings,
    StoredSettings,
)
from readily_engine.server.entries import resolve_voice
from readily_engine.server.wire import WIRE_VERSION, ErrorCode, error_response
from readily_engine.wire import Wire

# Saved dials by Voice Model id, then Voice id: each Voice's record of the
# controls the reader moved off the entry's preset.
type OverridesByVoice = Annotated[dict[str, dict[str, Overrides]], Field(max_length=64)]


# Whether a reply carries `disk_usage`: `?diskUsage=true` on either route.
type MeasureDisk = Annotated[bool, Query(alias="diskUsage")]


class DiskUsage(Wire):
    models_bytes: int
    audio_bytes: int


class Settings(Wire):
    """Everything the reader has chosen. `model_id` and `voice_id` are the
    chosen Voice, resolved: a Voice Model this build has retired or cannot run
    here reads as this machine's default, as a fresh install would. `overrides`
    holds only the saved dials the Catalog still admits. `audio_budget_bytes`
    and `keep_audio_days` (null: never) are the automatic clean-up.
    `disk_usage` is null unless the request asked for it with
    `?diskUsage=true`: measuring walks every model and Block file, and only
    the retention view shows it. `revision` names the stored settings this
    reply was read from, and a `PATCH` names the one it was built on."""

    version: int = WIRE_VERSION
    revision: str
    model_id: str
    voice_id: str
    speed: float
    audio_budget_bytes: int
    keep_audio_days: int | None
    disk_usage: DiskUsage | None
    overrides: OverridesByVoice


class SettingsApplied(Settings):
    """What `PATCH /settings` answers: the settings as they now stand, and the
    audio the clean-up removed applying this change. Only the sweep knows it,
    and a client subtracting two disk readings would credit the Engine's own
    sweeps to whatever the reader last pressed."""

    evicted_bytes: int


class SettingsPatch(Wire):
    """Any of the settings, each optional; one that is absent stays as it is.
    Only `keep_audio_days` may be sent as null. `overrides` replaces the
    record of each Voice it names, and an empty record restores that Voice's
    preset. `revision` is required: the revision of the reply this change was
    built on."""

    revision: Annotated[str, Field(min_length=1, max_length=64)]
    model_id: Annotated[str | None, Field(min_length=1, max_length=256)] = None
    voice_id: Annotated[str | None, Field(min_length=1, max_length=256)] = None
    speed: Annotated[
        float | None,
        Field(ge=MIN_PLAYBACK_SPEED, le=MAX_PLAYBACK_SPEED, allow_inf_nan=False),
    ] = None
    audio_budget_bytes: Annotated[
        int | None, Field(gt=0, le=MAX_AUDIO_BUDGET_BYTES)
    ] = None
    keep_audio_days: Annotated[int | None, Field(ge=0, le=MAX_KEEP_AUDIO_DAYS)] = None
    overrides: OverridesByVoice | None = None

    @model_validator(mode="after")
    def only_the_clean_up_age_may_be_null(self) -> "SettingsPatch":
        # `None` is how an absent field reads, so an explicit null would be
        # skipped while the rest of the patch is saved.
        named_null = {
            name
            for name in self.model_fields_set - {"keep_audio_days"}
            if getattr(self, name) is None
        }
        if named_null:
            raise ValueError(f"{', '.join(sorted(named_null))} cannot be null")
        return self

    @model_validator(mode="after")
    def a_voice_is_chosen_whole(self) -> "SettingsPatch":
        if (self.model_id is None) != (self.voice_id is None):
            raise ValueError("modelId and voiceId are changed together")
        return self


def _change_from(body: SettingsPatch, catalog: Manifest) -> SettingsChange:
    """What a patch asks the store to change. Raises `Refusal` for an override
    the Voice it names does not take."""
    change: SettingsChange = {}
    if body.model_id is not None and body.voice_id is not None:
        entry = resolve_voice(catalog, body.model_id, body.voice_id)
        change["voice"] = (entry.id, body.voice_id)
    if body.speed is not None:
        change["speed"] = body.speed
    if body.audio_budget_bytes is not None:
        change["audio_budget_bytes"] = body.audio_budget_bytes
    if "keep_audio_days" in body.model_fields_set:
        change["keep_audio_days"] = body.keep_audio_days
    if body.overrides is not None:
        change["overrides"] = {}
        for model_id, voices in body.overrides.items():
            for voice_id, overrides in voices.items():
                entry = resolve_voice(catalog, model_id, voice_id)
                entry.compose(overrides)
                change["overrides"].setdefault(entry.id, {})[voice_id] = overrides
    return change


def settings_router(
    *,
    settings: SettingsStore,
    catalog: Manifest,
    chosen: Callable[[str | None], CatalogEntry],
    models_bytes: Callable[[], int],
) -> APIRouter:
    """Build the pair over the app's own dependencies. `chosen` answers the
    Voice Model a saved model id narrates with on this machine (see
    `chosen_here`), and `models_bytes` is the disk the downloaded models
    take."""
    router = APIRouter()

    def read(stored: StoredSettings, *, measure: bool) -> Settings:
        entry = chosen(stored.model_id)
        offered = {voice.id for voice in entry.voices}
        voice = stored.voice_id if stored.voice_id in offered else entry.default_voice
        return Settings(
            revision=stored.revision,
            model_id=entry.id,
            voice_id=voice,
            speed=stored.speed,
            audio_budget_bytes=stored.audio_budget_bytes,
            keep_audio_days=stored.keep_audio_days,
            disk_usage=DiskUsage(
                models_bytes=models_bytes(), audio_bytes=settings.audio_bytes()
            )
            if measure
            else None,
            overrides=settings.admitted(catalog, stored),
        )

    @router.get("/settings")
    def get_settings(disk_usage: MeasureDisk = False) -> Settings:
        return read(settings.stored(), measure=disk_usage)

    @router.patch("/settings", response_model=SettingsApplied)
    def patch_settings(
        body: SettingsPatch, disk_usage: MeasureDisk = False
    ) -> SettingsApplied | JSONResponse:
        try:
            change = _change_from(body, catalog)
        except Refusal as refusal:
            return error_response(422, ErrorCode.INVALID_CONTROL, str(refusal))
        try:
            evicted = settings.update(change, body.revision)
        except StaleSettings:
            return error_response(409, ErrorCode.SETTINGS_CHANGED)
        return SettingsApplied(
            **read(settings.stored(), measure=disk_usage).model_dump(),
            evicted_bytes=evicted,
        )

    return router
