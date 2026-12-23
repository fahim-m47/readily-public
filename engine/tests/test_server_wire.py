"""The v1 wire is a client contract: auth, errors, JSON, and the settings it keeps."""

import json
import sqlite3
from contextlib import closing
from typing import Any

import pytest
from conftest import AUTH, TOKEN, idle_narrations, revision
from fastapi.testclient import TestClient

from readily_engine.catalog import load_manifest
from readily_engine.loading.architecture import Backend
from readily_engine.narration.narrations import Narrations
from readily_engine.server.app import create_app
from readily_engine.server.wire import ErrorCode, error_bytes


class InstalledStore:
    """Every model reads as installed."""

    def installed(self, entry) -> bool:
        return True

    def disk_usage(self, entry) -> int:
        return 0

    def delete(self, entry) -> bool:
        return False


# These clients speak for an Apple-silicon Mac whatever machine runs them;
# on Linux or an Intel Mac, `create_app`'s own default would refuse the MLX
# models before the behavior under test is reached.
EVERY_BACKEND: frozenset[Backend] = frozenset({"onnxruntime", "mlx-audio"})
ONNX_ONLY: frozenset[Backend] = frozenset({"onnxruntime"})


def settings_client(
    store: Any = None,
    backends=EVERY_BACKEND,
    narrations: Narrations | None = None,
) -> TestClient:
    return TestClient(
        create_app(
            narrations=narrations or idle_narrations(),
            token=TOKEN,
            store=InstalledStore() if store is None else store,  # pyright: ignore[reportArgumentType] -- InstalledStore is a duck-typed stand-in for ModelStore
            backends=backends,
        ),
        raise_server_exceptions=False,
    )


def client() -> TestClient:
    return settings_client()


@pytest.mark.parametrize("speed", [0.5, 1.5, 3.0])
def test_live_speed_is_an_authenticated_setting_that_reads_back(speed):
    transport = settings_client()
    assert transport.patch("/settings", json={"speed": speed}).status_code == 401
    assert transport.get("/settings").status_code == 401
    assert transport.get("/settings", headers=AUTH).json()["speed"] == 1.0
    response = transport.patch(
        "/settings",
        json={"speed": speed, "revision": revision(transport, headers=AUTH)},
        headers=AUTH,
    )
    assert response.status_code == 200
    assert response.json()["speed"] == speed
    assert transport.get("/settings", headers=AUTH).json()["speed"] == speed


@pytest.mark.parametrize("speed", [0, 0.49, 3.01, 4.0, -1, "NaN", "Infinity"])
def test_speed_outside_the_playback_range_is_rejected(speed):
    transport = settings_client()
    response = transport.patch(
        "/settings",
        json={"speed": speed, "revision": revision(transport, headers=AUTH)},
        headers=AUTH,
    )
    assert response.status_code == 422


def test_unexpected_route_failures_reach_the_webview_in_the_versioned_error_shape():
    narrations = idle_narrations()
    narrations.settings.stored = lambda: (_ for _ in ()).throw(
        ValueError("private implementation detail")
    )
    response = settings_client(narrations=narrations).get(
        "/settings", headers={**AUTH, "Origin": "tauri://localhost"}
    )

    assert response.status_code == 500
    # Without it the browser withholds the reply and the webview's fetch
    # fails as if the Engine were unreachable.
    assert response.headers["access-control-allow-origin"] == "tauri://localhost"
    assert response.json() == {
        "error": {
            "version": 1,
            "code": "internal_error",
            "message": "The Engine could not complete the request.",
        }
    }


@pytest.mark.parametrize("code", list(ErrorCode))
def test_every_error_code_answers_with_a_sentence_of_its_own(code):
    body = json.loads(error_bytes(code))

    assert body["error"]["code"] == code.value
    assert body["error"]["message"]


def test_settings_mutations_are_in_the_webview_preflight_allowlist():
    for method, path in (
        ("PATCH", "/settings"),
        ("DELETE", "/narrations/n-1"),
    ):
        response = client().options(
            path,
            headers={
                "Origin": "tauri://localhost",
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )

        assert response.status_code == 200, method
        assert method in response.headers["access-control-allow-methods"]


def test_settings_report_split_usage_and_update_both_clean_up_knobs():
    # A flat per-entry cost, summed over however many entries the committed
    # Catalog carries: the split this reports is models against audio, not
    # one model against another, and adding an entry should not edit a total.
    models_bytes = 100 * len(load_manifest().models)

    class UsageStore(InstalledStore):
        def disk_usage(self, entry) -> int:
            return 100

    transport = settings_client(store=UsageStore())
    before = transport.get("/settings?diskUsage=true", headers=AUTH)
    after = transport.patch(
        "/settings?diskUsage=true",
        headers=AUTH,
        json={
            "audioBudgetBytes": 1_000_000,
            "keepAudioDays": 30,
            "revision": revision(transport, headers=AUTH),
        },
    )

    assert before.status_code == 200
    assert before.json()["audioBudgetBytes"] == 5 * 1024**3
    assert before.json()["keepAudioDays"] is None
    assert before.json()["diskUsage"] == {"modelsBytes": models_bytes, "audioBytes": 0}
    assert after.status_code == 200
    assert after.json()["audioBudgetBytes"] == 1_000_000
    assert after.json()["keepAudioDays"] == 30
    # What applying the policy took, from the sweep that took it. `GET`
    # carries no such field, because nothing was applied to report on.
    assert after.json()["evictedBytes"] == 0
    assert "evictedBytes" not in before.json()


def test_settings_measure_the_disk_only_when_asked():
    # Every view reads and writes the settings; only the retention view
    # shows the disk, and measuring it walks every model and Block file.
    measured: list[str] = []

    class CountingStore(InstalledStore):
        def disk_usage(self, entry) -> int:
            measured.append(entry.id)
            return 100

    transport = settings_client(store=CountingStore())
    read = transport.get("/settings", headers=AUTH)
    changed = transport.patch(
        "/settings",
        headers=AUTH,
        json={"speed": 1.25, "revision": revision(transport, headers=AUTH)},
    )

    assert (read.status_code, changed.status_code) == (200, 200)
    assert read.json()["diskUsage"] is None
    assert changed.json()["diskUsage"] is None
    assert changed.json()["speed"] == 1.25
    assert measured == []

    asked = transport.get("/settings?diskUsage=true", headers=AUTH)
    assert asked.json()["diskUsage"]["modelsBytes"] == 100 * len(measured) > 0


def test_clean_up_values_storage_could_not_survive_are_refused():
    """Both knobs are bounded above, not just below.

    A budget past SQLite's INTEGER range or an age that drives the eviction
    cutoff below `datetime.min` used to reach storage and raise. The age
    case was the worse one: the row was committed before it was applied, so
    every later sweep -- including the one at startup -- raised on it.
    """
    transport = settings_client()

    for body in (
        {"audioBudgetBytes": 0},
        {"audioBudgetBytes": 2**63},
        {"keepAudioDays": 36_501},
        {"keepAudioDays": -1},
        {"keepAudioDays": 10**9},
        {"modelId": "kokoro:82m"},
        {"unknown": 1},
    ):
        response = transport.patch(
            "/settings",
            headers=AUTH,
            json={**body, "revision": revision(transport, headers=AUTH)},
        )
        assert response.status_code == 422, body
        assert response.json()["error"]["code"] == "invalid_request"

    saved = transport.get("/settings", headers=AUTH).json()
    assert saved["audioBudgetBytes"] == 5 * 1024**3
    assert saved["keepAudioDays"] is None


def test_a_chosen_voice_is_stored_and_read_back_the_way_a_picker_needs_it():
    """The pill's whole promise: what was chosen is what comes back."""
    transport = settings_client()
    fresh = transport.get("/settings", headers=AUTH)
    chosen = transport.patch(
        "/settings",
        headers=AUTH,
        json={
            "modelId": "qwen3-tts",
            "voiceId": "Chelsie",
            "revision": revision(transport, headers=AUTH),
        },
    )
    again = transport.get("/settings", headers=AUTH)

    # Nothing chosen yet is the Catalog's own default, not an empty answer
    # a picker would have to invent a Voice for.
    assert fresh.json()["modelId"] == "vibevoice-realtime:0.5b"
    assert fresh.json()["voiceId"] == "en-Mike_man"
    assert chosen.status_code == 200
    # Stored resolved: a bare name is a reference, and `name:tag` is what a
    # later release can still resolve.
    assert again.json()["modelId"] == "qwen3-tts:0.6b"
    assert again.json()["voiceId"] == "Chelsie"


def test_choosing_a_voice_the_catalog_does_not_offer_is_refused():
    transport = settings_client()

    unknown_model = transport.patch(
        "/settings",
        headers=AUTH,
        json={
            "modelId": "not-a-model",
            "voiceId": "af_heart",
            "revision": revision(transport, headers=AUTH),
        },
    )
    # A real entry, but a Voice it does not offer -- the same refusal
    # `POST /narrations` gives for the same mistake.
    wrong_voice = transport.patch(
        "/settings",
        headers=AUTH,
        json={
            "modelId": "kokoro:82m",
            "voiceId": "Chelsie",
            "revision": revision(transport, headers=AUTH),
        },
    )

    assert unknown_model.status_code == 404
    assert unknown_model.json()["error"]["code"] == "unknown_model"
    assert wrong_voice.status_code == 422
    assert wrong_voice.json()["error"]["code"] == "invalid_request"
    assert transport.get("/settings", headers=AUTH).json()["voiceId"] == "en-Mike_man"


def narrations_choosing(model: str | None, voice: str | None) -> Narrations:
    """Narrations whose settings row holds a choice a later release may not honor."""
    narrations = idle_narrations()
    with closing(sqlite3.connect(narrations.home / "narrations.db")) as db:
        db.execute("UPDATE settings SET model = ?, voice = ?", (model, voice))
        db.commit()
    return narrations


def test_a_stored_choice_the_catalog_has_since_retired_falls_back():
    """Entries come and go between releases; a picker handed an id that
    resolves to nothing has no Voice Model to draw."""
    transport = settings_client(narrations=narrations_choosing("retired:1b", "x"))

    response = transport.get("/settings", headers=AUTH).json()

    assert response["modelId"] == "vibevoice-realtime:0.5b"
    assert response["voiceId"] == "en-Mike_man"


def test_a_stored_choice_this_machine_cannot_run_falls_back():
    # The Apple-silicon build can leave an expressive choice in a data
    # directory the Intel build then opens. Handing the picker that entry
    # would put an unrunnable Voice in the pill -- and so would handing it
    # the Manifest's default, which is MLX too; the fast model stands in.
    transport = settings_client(
        narrations=narrations_choosing("qwen3-tts:0.6b", "Chelsie"),
        backends=ONNX_ONLY,
    )

    response = transport.get("/settings", headers=AUTH).json()

    assert response["modelId"] == "supertonic:99m"
    assert response["voiceId"] == "M3"


def test_a_stored_voice_its_model_no_longer_offers_falls_back_to_that_model():
    transport = settings_client(
        narrations=narrations_choosing("kokoro:82m", "af_retired")
    )

    response = transport.get("/settings", headers=AUTH).json()

    # The Voice Model stands; only the Voice is replaced, by its own
    # default rather than by the Catalog's.
    assert response["modelId"] == "kokoro:82m"
    assert response["voiceId"] == "af_heart"


def test_a_missing_settings_row_is_not_reported_as_retryable():
    """A database that is never going to repair itself must not be answered
    `503`: a client that backs off and retries would do so forever."""
    narrations = idle_narrations()
    with closing(sqlite3.connect(narrations.home / "narrations.db")) as db:
        db.execute("DELETE FROM settings")
        db.commit()
    transport = settings_client(narrations=narrations)

    for method, body in (
        ("GET", None),
        ("PATCH", {"speed": 2, "revision": "unread"}),
    ):
        response = transport.request(method, "/settings", headers=AUTH, json=body)
        assert response.status_code == 500, method
        assert response.json()["error"]["code"] == "internal_error"


def test_auth_failures_use_the_versioned_error_shape():
    response = client().get("/health")

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "version": 1,
            "code": "unauthorized",
            "message": "A valid Engine bearer token is required.",
        }
    }


def test_authenticated_unknown_routes_use_the_versioned_error_shape():
    response = client().get("/not-a-route", headers=AUTH)

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "version": 1,
            "code": "not_found",
            "message": "The requested Engine route does not exist.",
        }
    }


def test_allowed_browser_preflight_needs_no_bearer_token():
    response = client().options(
        "/narrations",
        headers={
            "Origin": "tauri://localhost",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "tauri://localhost"
    assert "authorization" in response.headers["access-control-allow-headers"].lower()


def test_settings_and_delete_mutations_are_in_the_webview_preflight_allowlist():
    for method, path in (
        ("PATCH", "/settings"),
        ("GET", "/settings"),
        ("DELETE", "/narrations/n-1"),
    ):
        response = client().options(
            path,
            headers={
                "Origin": "tauri://localhost",
                "Access-Control-Request-Method": method,
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )

        assert response.status_code == 200, method
        assert method in response.headers["access-control-allow-methods"]


def test_foreign_browser_preflight_is_not_admitted():
    response = client().options(
        "/narrations",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    # The CORS layer answers before any route, so this one refusal is not the
    # error envelope — docs/wire.md documents exactly this body. It still
    # echoes the allowlist's methods/headers, which are inert without the
    # allow-origin the layer withholds.
    assert response.status_code == 400
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == "Disallowed CORS origin"
    assert "access-control-allow-origin" not in response.headers


def test_a_wrong_method_on_a_real_route_is_an_envelope_that_keeps_allow():
    response = client().get("/v1/sources/fetch", headers=AUTH)

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"
    assert response.json()["error"] == {
        "version": 1,
        "code": "method_not_allowed",
        "message": "The requested Engine route does not accept this method.",
    }
