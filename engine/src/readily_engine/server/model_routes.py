"""The Voice Model routes: the listing, the pull and the delete, behind the
same launch token as every other route."""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from pydantic import Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from readily_engine.catalog import (
    LICENCE_OBLIGATIONS,
    CatalogEntry,
    Manifest,
    Tier,
    licence_text,
    licence_text_for,
)
from readily_engine.catalog.controls import Control, Overrides
from readily_engine.loading.architecture import Backend
from readily_engine.loading.registry import architecture_named
from readily_engine.server.entries import Store, default_here, runs_here
from readily_engine.server.wire import ErrorCode, sse_event
from readily_engine.store.pulls import Failure, Progress, Pull, Pulls
from readily_engine.wire import Wire

# How often a pull stream reports the bytes received so far.
PROGRESS_SECONDS = 0.25


class DoneData(Wire):
    pass


class ProgressMessage(Wire):
    event: Literal["progress"] = "progress"
    data: Progress


class FailedMessage(Wire):
    event: Literal["failed"] = "failed"
    data: Failure


class DoneMessage(Wire):
    event: Literal["done"] = "done"
    data: DoneData


type PullMessage = Annotated[
    ProgressMessage | FailedMessage | DoneMessage, Field(discriminator="event")
]


async def _pull_frames(pull: Pull) -> AsyncIterator[str]:
    """Report the pull until it ends, then say how. The reader going away
    ends this generator at its next await, and that cancels the download."""
    index = 0
    try:
        while not pull.finished.is_set():
            message = ProgressMessage(data=await run_in_threadpool(pull.progress))
            yield sse_event(
                index,
                message.data.model_dump(mode="json", by_alias=True),
                message.event,
            )
            index += 1
            await asyncio.to_thread(pull.finished.wait, PROGRESS_SECONDS)
        final = (
            DoneMessage(data=DoneData())
            if pull.failure is None
            else FailedMessage(data=pull.failure)
        )
        yield sse_event(
            index, final.data.model_dump(mode="json", by_alias=True), final.event
        )
    finally:
        pull.cancel.set()


class Installed(Wire):
    kind: Literal["installed"] = "installed"
    disk_bytes: int


class Available(Wire):
    """Not downloaded: `bytes` is what downloading it costs."""

    kind: Literal["available"] = "available"
    bytes: int


# What the store holds for one entry: verified and promoted, or nothing. A
# download in flight is the pull's to report, not the listing's.
type ModelState = Annotated[Installed | Available, Field(discriminator="kind")]


class EntryAttribution(Wire):
    """The credit a licence that asks for reader attribution needs: who made
    the weights, the pinned revision's page, and whether Readily changed
    them."""

    creator: str
    copyright_notice: str
    source: str
    warranty_notice: str
    modified: bool


class LicenceTerms(Wire):
    """An entry's licence in full, as the sheet shows it. `credit` is a line
    the licence asks the UI to display, and `attribution` is null for a
    licence that asks for none."""

    id: str
    name: str
    binds_reader: bool
    credit: str | None
    attribution: EntryAttribution | None
    text: str


class ClipCredit(Wire):
    """The credit for one corpus-cut reference clip; `voice` is the Voice it
    conditions."""

    voice: str
    creator: str
    copyright_notice: str
    source: str
    modified: bool


class ReferenceLicence(Wire):
    """A licence an entry's reference clips are under: the text once, and the
    credit for each clip beneath it."""

    id: str
    name: str
    text: str
    warranty_notice: str
    clips: list[ClipCredit]


class ListedVoice(Wire):
    id: str
    name: str
    language: str
    preview: str | None


class ListedModel(Wire):
    """One Catalog entry as the picker renders it: what a reader chooses
    between, with none of the facts the Engine fetches and runs with.
    `presets` is the entry's recommended value for each control, what a Voice
    resolves to until the reader overrides it (`GET /settings`)."""

    id: str
    name: str
    tier: Tier
    state: ModelState
    license_terms: LicenceTerms
    reference_licenses: list[ReferenceLicence]
    sample_rate: int
    ram_class_gb: float
    voices: list[ListedVoice]
    default_voice_id: str
    runs_here: bool
    parameters: dict[str, Control]
    presets: Overrides


class ModelListing(Wire):
    """`GET /models`: every Catalog entry, with what a fresh install narrates
    with here and the instant entry offered as the way out of a wait."""

    default_model_id: str
    default_fast_model_id: str | None
    models: list[ListedModel]


def _attribution(entry: CatalogEntry) -> EntryAttribution | None:
    reader_attribution = LICENCE_OBLIGATIONS[entry.license].reader_attribution
    if reader_attribution is None:
        return None
    if entry.attribution is None:
        raise ValueError(f"{entry.id} has reader attribution but no attribution")
    return EntryAttribution(
        creator=entry.attribution.creator,
        copyright_notice=entry.attribution.copyright_notice,
        source=entry.source.page_url,
        warranty_notice=reader_attribution.warranty_notice,
        modified=entry.attribution.modified,
    )


def _reference_licences(entry: CatalogEntry) -> list[ReferenceLicence]:
    """The licences the entry's corpus-cut reference clips are under, each
    once with the clips credited beneath it, in the order the Voices come."""
    clips: dict[str, list[ClipCredit]] = {}
    for voice in entry.voices:
        credit = voice.reference.attribution if voice.reference else None
        if credit is None:
            continue
        clips.setdefault(credit.license, []).append(
            ClipCredit(
                voice=voice.id,
                creator=credit.creator,
                copyright_notice=credit.copyright_notice,
                source=str(credit.source),
                modified=credit.modified,
            )
        )
    licences: list[ReferenceLicence] = []
    for licence, credited in clips.items():
        obligations = LICENCE_OBLIGATIONS[licence]
        if obligations.reader_attribution is None:
            raise ValueError(f"{licence} asks for no reader attribution")
        licences.append(
            ReferenceLicence(
                id=licence,
                name=obligations.display_name,
                text=licence_text(licence),
                warranty_notice=obligations.reader_attribution.warranty_notice,
                clips=credited,
            )
        )
    return licences


def _licence_terms(entry: CatalogEntry) -> LicenceTerms:
    obligations = LICENCE_OBLIGATIONS[entry.license]
    return LicenceTerms(
        id=entry.license,
        name=obligations.display_name,
        binds_reader=obligations.binds_reader,
        credit=obligations.credit,
        attribution=_attribution(entry),
        text=licence_text_for(entry),
    )


def model_router(
    catalog: Manifest,
    store: Store,
    pulls: Pulls,
    backends: frozenset[Backend],
) -> APIRouter:
    """The three routes. A pull is a stream that lives as long as its request;
    the Engine never keeps a download going for a reader who left."""
    router = APIRouter()
    default = default_here(catalog, backends)

    def listed(entry: CatalogEntry) -> ListedModel:
        state: ModelState = (
            Installed(disk_bytes=store.disk_usage(entry))
            if store.installed(entry)
            else Available(bytes=entry.download_bytes)
        )
        return ListedModel(
            id=entry.id,
            name=entry.display_name,
            tier=entry.tier,
            state=state,
            license_terms=_licence_terms(entry),
            reference_licenses=_reference_licences(entry),
            sample_rate=architecture_named(entry.architecture).sample_rate,
            ram_class_gb=entry.ram_class_gb,
            voices=[
                ListedVoice(
                    id=voice.id,
                    name=voice.name,
                    language=voice.language,
                    preview=voice.preview,
                )
                for voice in entry.voices
            ],
            default_voice_id=entry.default_voice,
            runs_here=runs_here(entry, backends),
            parameters=entry.control_schema,
            presets=entry.compose({}).values,
        )

    def named(model_id: str) -> CatalogEntry:
        entry = catalog.resolve(model_id)
        if entry is None:
            raise StarletteHTTPException(404, detail=ErrorCode.UNKNOWN_MODEL)
        return entry

    @router.get("/models")
    def list_models() -> ModelListing:
        fast = catalog.default_fast_entry
        return ModelListing(
            default_model_id=default.id,
            default_fast_model_id=None if fast is None else fast.id,
            models=[listed(entry) for entry in catalog.models],
        )

    @router.post(
        "/models/{model_id}/pull",
        response_class=StreamingResponse,
        responses={200: {"model": PullMessage, "content": {"text/event-stream": {}}}},
    )
    async def pull_model(model_id: str) -> StreamingResponse:
        entry = named(model_id)
        if not runs_here(entry, backends):
            raise StarletteHTTPException(409, detail=ErrorCode.MODEL_UNSUPPORTED)
        pull = await run_in_threadpool(pulls.start, entry)
        return StreamingResponse(
            _pull_frames(pull),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.delete("/models/{model_id}", status_code=204)
    async def delete_model(model_id: str) -> Response:
        await run_in_threadpool(pulls.delete, named(model_id))
        return Response(status_code=204)

    return router
