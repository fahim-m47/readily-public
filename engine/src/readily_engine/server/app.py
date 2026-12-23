"""The Engine's versioned HTTP/SSE app, admitted by the B3 middleware."""

from collections.abc import Callable
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.errors import ServerErrorMiddleware
from starlette.types import ExceptionHandler

from readily_engine.audio.encoding import ExportFormat, export_encoders
from readily_engine.catalog import (
    Manifest,
    load_manifest,
)
from readily_engine.download.environment import default_data_dir
from readily_engine.download.fetch import fetch_entry
from readily_engine.download.link import LinkError, LinkFailure, Page, fetch_page
from readily_engine.loading.architecture import Backend
from readily_engine.loading.registry import available_backends
from readily_engine.narration.narrations import (
    BlockHasNoAudio,
    InvalidNarration,
    NarrationNotFound,
    NarrationNotReady,
    Narrations,
    UnknownModel,
)
from readily_engine.narration.store import StorageUnavailable
from readily_engine.server.auth import (
    BearerTokenMiddleware,
    OriginAllowlistMiddleware,
    allowed_origins,
)
from readily_engine.server.entries import chosen_here, runs_here
from readily_engine.server.model_routes import model_router
from readily_engine.server.narration_routes import (
    SPEECH_SECONDS_HEADER,
    ModelRefused,
    narration_router,
)
from readily_engine.server.narration_wire import NarrateRequest
from readily_engine.server.settings_routes import settings_router
from readily_engine.server.wire import ErrorCode, error_response
from readily_engine.store import ModelStore, StoreUnwritable
from readily_engine.store.pulls import PullBusy, Pulls


class SourceFetchRequest(BaseModel):
    """A link the reader asked to read (`POST /v1/sources/fetch`)."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)


# How each reason a link was not read goes on the wire: the reader's own
# request refused, or the far end at fault.
LINK_ERRORS: dict[LinkFailure, tuple[int, ErrorCode]] = {
    "refused": (422, ErrorCode.LINK_REFUSED),
    "unreachable": (502, ErrorCode.LINK_UNREACHABLE),
    "too_large": (502, ErrorCode.LINK_TOO_LARGE),
    "not_a_page": (502, ErrorCode.LINK_NOT_A_PAGE),
}


# What each refusal a route or service raises goes on the wire as.
_REFUSALS: dict[type[Exception], tuple[int, ErrorCode]] = {
    RequestValidationError: (422, ErrorCode.INVALID_REQUEST),
    NarrationNotFound: (404, ErrorCode.NOT_FOUND),
    UnknownModel: (404, ErrorCode.UNKNOWN_MODEL),
    NarrationNotReady: (409, ErrorCode.EXPORT_NOT_READY),
    InvalidNarration: (422, ErrorCode.INVALID_REQUEST),
    PullBusy: (409, ErrorCode.MODEL_BUSY),
    StoreUnwritable: (409, ErrorCode.STORE_UNWRITABLE),
    BlockHasNoAudio: (404, ErrorCode.NOT_FOUND),
    StorageUnavailable: (503, ErrorCode.ENGINE_UNAVAILABLE),
}


def _refusal(status_code: int, code: ErrorCode) -> ExceptionHandler:
    async def respond(_request: Request, _error: Exception) -> JSONResponse:
        return error_response(status_code, code)

    return respond


async def _refuse_model(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ModelRefused):
        raise error
    return error_response(409, error.code)


async def _route_error(_request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, StarletteHTTPException):
        raise error
    if isinstance(error.detail, ErrorCode):
        return error_response(error.status_code, error.detail)
    # `internal_error` is bound to 500 by docs/wire.md, so a routing
    # refusal must not borrow it. Starlette's `Allow` header is carried
    # through, so the answer stays a usable 405 rather than a riddle.
    if error.status_code == HTTPStatus.METHOD_NOT_ALLOWED:
        response = error_response(405, ErrorCode.METHOD_NOT_ALLOWED)
        allow = (error.headers or {}).get("Allow")
        if allow is not None:
            response.headers["Allow"] = allow
        return response
    if error.status_code == HTTPStatus.NOT_FOUND:
        return error_response(404, ErrorCode.NOT_FOUND)
    return error_response(error.status_code, ErrorCode.INTERNAL_ERROR)


def install_error_handlers(app: FastAPI) -> None:
    """Answer every refusal the routes and services raise in the wire's one
    error body. Any other exception is `create_app`'s `internal_error`."""
    for exception, (status_code, code) in _REFUSALS.items():
        app.add_exception_handler(exception, _refusal(status_code, code))
    app.add_exception_handler(ModelRefused, _refuse_model)
    app.add_exception_handler(StarletteHTTPException, _route_error)


def _narrate_refusal(
    catalog: Manifest, store: ModelStore, backends: frozenset[Backend]
) -> Callable[[NarrateRequest], ErrorCode | None]:
    """Why a Narration cannot start on this machine, if it cannot."""

    def refusal(request: NarrateRequest) -> ErrorCode | None:
        # In main's order: unsupported before the disk, then not installed.
        # An unknown model or voice is the service's to refuse, first.
        entry = catalog.resolve(request.model)
        if entry is None or not any(v.id == request.voice for v in entry.voices):
            return None
        if not runs_here(entry, backends):
            return ErrorCode.MODEL_UNSUPPORTED
        if not store.installed(entry):
            return ErrorCode.MODEL_NOT_INSTALLED
        return None

    return refusal


def create_app(  # noqa: PLR0913, PLR0917 -- every collaborator is a seam the tests pin
    token: str,
    store: ModelStore | None = None,
    pulls: Pulls | None = None,
    catalog: Manifest | None = None,
    backends: frozenset[Backend] | None = None,
    export_formats: tuple[ExportFormat, ...] | None = None,
    fetch_link: Callable[[str], Page] = fetch_page,
    *,
    narrations: Narrations,
) -> FastAPI:
    """Build the Engine app with every route behind the launch token and
    the webview-only Origin allowlist. `backends` is what this machine can
    run, asked of the installed runtimes unless a test pins it,
    `export_formats` what it can export, its default first, and
    `fetch_link` how a link the reader opens is fetched, which tests fake so
    they never reach the network. `narrations` is the service behind the
    `/narrations` routes and keeps the settings row the `/settings` routes read
    and write."""
    # The Manifest is baked into the release, so the picker's data source
    # answers offline with no models downloaded (ADR 0003 §1). It carries
    # what a user chooses between — never the install facts (hashes,
    # revisions, Backend) the Engine fetches and runs with. Injectable
    # because the bundling slice passes the app resource's path, and because
    # constructing the app should not be a hidden filesystem read.
    if catalog is None:
        catalog = load_manifest()
    if store is None:
        store = ModelStore(default_data_dir())
    if pulls is None:
        pulls = Pulls(store, fetch_entry)
    if backends is None:
        backends = available_backends()
    if export_formats is None:
        export_formats = tuple(export_encoders())
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    install_error_handlers(app)

    # Middleware runs last-added-first: token 401 before origin 403, so an
    # unauthenticated actual request learns nothing about the origin policy.
    # CORS is outermost so the browser's credential-free OPTIONS preflight can
    # complete; a preflight invokes no route and carries no user data. An
    # unexpected failure is answered just inside CORS, so the webview can
    # read it: Starlette's own 500 answer sits outside every middleware added
    # here, where it would go out without the CORS headers.
    app.add_middleware(OriginAllowlistMiddleware, allowed=allowed_origins())
    app.add_middleware(BearerTokenMiddleware, token=token)
    app.add_middleware(
        ServerErrorMiddleware, handler=_refusal(500, ErrorCode.INTERNAL_ERROR)
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.decode() for origin in allowed_origins()],
        allow_methods=["DELETE", "GET", "OPTIONS", "PATCH", "POST"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=[SPEECH_SECONDS_HEADER],
    )

    app.include_router(
        settings_router(
            settings=narrations.settings,
            catalog=catalog,
            chosen=lambda saved: chosen_here(catalog, backends, saved),
            models_bytes=lambda: sum(store.disk_usage(e) for e in catalog.models),
        )
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(
        narration_router(narrations, _narrate_refusal(catalog, store, backends))
    )

    app.include_router(
        model_router(
            catalog,
            store,
            pulls,
            backends,
        )
    )

    @app.post("/v1/sources/fetch")
    def fetch_source(body: SourceFetchRequest) -> Response:
        try:
            page = fetch_link(body.url)
        except LinkError as error:
            return error_response(*LINK_ERRORS[error.kind])
        # Set as a header rather than `media_type`, which would add a
        # UTF-8 charset the page never named and hide its own <meta> one.
        return Response(page.body, headers={"Content-Type": page.content_type})

    return app
