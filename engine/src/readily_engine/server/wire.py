"""Frozen v1 HTTP and SSE shapes shared by routes and middleware."""

import json
from enum import StrEnum

from fastapi.responses import JSONResponse

from readily_engine.wire import WIRE_VERSION, WireError, wire_error

__all__ = [
    "ERROR_MESSAGES",
    "WIRE_VERSION",
    "ErrorCode",
    "error_body",
    "error_bytes",
    "error_response",
    "sse_event",
]


class ErrorCode(StrEnum):
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN_ORIGIN = "forbidden_origin"
    INVALID_REQUEST = "invalid_request"
    INVALID_CONTROL = "invalid_control"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    UNKNOWN_MODEL = "unknown_model"
    MODEL_NOT_INSTALLED = "model_not_installed"
    MODEL_UNSUPPORTED = "model_unsupported"
    MODEL_BUSY = "model_busy"
    STORE_UNWRITABLE = "store_unwritable"
    ENGINE_UNAVAILABLE = "engine_unavailable"
    EXPORT_NOT_READY = "export_not_ready"
    SETTINGS_CHANGED = "settings_changed"
    LINK_REFUSED = "link_refused"
    LINK_UNREACHABLE = "link_unreachable"
    LINK_TOO_LARGE = "link_too_large"
    LINK_NOT_A_PAGE = "link_not_a_page"
    INTERNAL_ERROR = "internal_error"


ERROR_MESSAGES = {
    ErrorCode.UNAUTHORIZED: "A valid Engine bearer token is required.",
    ErrorCode.FORBIDDEN_ORIGIN: "This browser origin may not call the Engine.",
    ErrorCode.INVALID_REQUEST: (
        "The request body does not match the v1 speech contract."
    ),
    ErrorCode.INVALID_CONTROL: "That setting is not one this Voice takes.",
    ErrorCode.NOT_FOUND: "The requested Engine route does not exist.",
    ErrorCode.METHOD_NOT_ALLOWED: (
        "The requested Engine route does not accept this method."
    ),
    ErrorCode.UNKNOWN_MODEL: "This Voice Model is not in the Catalog.",
    ErrorCode.MODEL_NOT_INSTALLED: "This Voice Model has not been downloaded.",
    ErrorCode.MODEL_UNSUPPORTED: "This Voice Model cannot run on this computer.",
    ErrorCode.MODEL_BUSY: (
        "Readily downloads one Voice Model at a time. Wait for the current "
        "download to finish, or cancel it."
    ),
    ErrorCode.STORE_UNWRITABLE: (
        "Readily cannot change its Voice Model folder. Give Readily write access to it."
    ),
    ErrorCode.ENGINE_UNAVAILABLE: "The Engine cannot start a Narration right now.",
    ErrorCode.EXPORT_NOT_READY: (
        "Every part of this Narration must be made before it can be exported."
    ),
    ErrorCode.SETTINGS_CHANGED: (
        "The settings changed after this change was made. Read them again."
    ),
    ErrorCode.LINK_REFUSED: "Only public https pages can be read.",
    ErrorCode.LINK_UNREACHABLE: "The page could not be reached.",
    ErrorCode.LINK_TOO_LARGE: "The page is larger than Readily reads.",
    ErrorCode.LINK_NOT_A_PAGE: "The link is not an HTML or plain-text page.",
    ErrorCode.INTERNAL_ERROR: "The Engine could not complete the request.",
}


def error_body(code: ErrorCode, message: str | None = None) -> dict[str, WireError]:
    """Return the only error envelope exposed by the v1 API. Every code has a
    fixed sentence; `invalid_control` passes the Refusal's own as `message`,
    naming the dial, and falls back to the fixed one if that is empty."""
    return {"error": wire_error(code.value, message or ERROR_MESSAGES[code])}


def error_bytes(code: ErrorCode) -> bytes:
    """Encode an error for pure-ASGI middleware without a Response object."""
    return json.dumps(error_body(code), separators=(",", ":")).encode()


def error_response(
    status_code: int, code: ErrorCode, message: str | None = None
) -> JSONResponse:
    return JSONResponse(error_body(code, message), status_code=status_code)


def sse_event(event_id: int, data: dict[str, object], event: str = "narration") -> str:
    """Frame one v1 snapshot as an SSE event consumable by streamed fetch."""
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return f"event: {event}\nid: {event_id}\ndata: {payload}\n\n"
