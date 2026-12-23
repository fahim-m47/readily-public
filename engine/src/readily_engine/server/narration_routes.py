"""The narration routes, behind the same launch token as every other route."""

from collections.abc import AsyncIterator, Callable
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import Response, StreamingResponse

from readily_engine.audio import MAX_PLAYBACK_SPEED, MIN_PLAYBACK_SPEED
from readily_engine.narration.narrations import Narrations
from readily_engine.server.narration_wire import (
    Cursor,
    ExportNarrationRequest,
    ExportResult,
    NarrateRequest,
    NarrationCreated,
    NarrationList,
    StreamMessage,
)
from readily_engine.server.wire import ErrorCode, sse_event

SPEECH_SECONDS_HEADER = "X-Readily-Speech-Seconds"


class ModelRefused(Exception):
    """The Engine will not narrate with this model, and says why in `code`."""

    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code = code


async def _frame(messages: AsyncIterator[StreamMessage]) -> AsyncIterator[str]:
    index = 0
    async for message in messages:
        yield sse_event(
            index, message.data.model_dump(mode="json", by_alias=True), message.event
        )
        index += 1


def narration_router(
    narrations: Narrations,
    refusal: Callable[[NarrateRequest], ErrorCode | None],
) -> APIRouter:
    """The seven routes, each a thin call into the service. The events route
    names the stream's message union in its responses so it reaches the
    OpenAPI document. `refusal` says why a model cannot be narrated with on
    this machine, or None; a request for a model or voice the Catalog does not
    have gets None, so the service answers it."""
    router = APIRouter()

    @router.post("/narrations", status_code=201)
    async def create_narration(request: NarrateRequest) -> NarrationCreated:
        code = refusal(request)
        if code is not None:
            raise ModelRefused(code)
        return NarrationCreated(id=await narrations.create(request))

    @router.get(
        "/narrations/{narration_id}/events",
        response_class=StreamingResponse,
        responses={200: {"model": StreamMessage, "content": {"text/event-stream": {}}}},
    )
    async def narration_events(narration_id: str) -> StreamingResponse:
        messages = await narrations.open_events(narration_id)
        return StreamingResponse(_frame(messages), media_type="text/event-stream")

    @router.get(
        "/narrations/{narration_id}/blocks/{n}",
        response_class=Response,
        responses={
            200: {
                "content": {"audio/wav": {}},
                "headers": {SPEECH_SECONDS_HEADER: {"schema": {"type": "number"}}},
            }
        },
    )
    async def narration_block(
        narration_id: str,
        n: int,
        speed: Annotated[
            float, Query(ge=MIN_PLAYBACK_SPEED, le=MAX_PLAYBACK_SPEED)
        ] = 1.0,
    ) -> Response:
        audio = await narrations.block_audio(narration_id, n, speed)
        return Response(
            audio.wav,
            media_type="audio/wav",
            headers={SPEECH_SECONDS_HEADER: str(audio.speech_sec)},
        )

    @router.patch("/narrations/{narration_id}/cursor", status_code=204)
    async def move_cursor(narration_id: str, request: Cursor) -> Response:
        await narrations.move_cursor(narration_id, request)
        return Response(status_code=204)

    @router.get("/narrations")
    async def list_narrations() -> NarrationList:
        return await narrations.history()

    @router.delete("/narrations/{narration_id}", status_code=204)
    async def delete_narration(narration_id: str) -> Response:
        await narrations.delete(narration_id)
        return Response(status_code=204)

    @router.post("/narrations/{narration_id}/export")
    async def export_narration(
        narration_id: str, request: ExportNarrationRequest
    ) -> ExportResult:
        path = await narrations.export(narration_id, request.format)
        return ExportResult(path=str(path))

    return router
