"""Catalog and draw builders for tests that supply a fake synthesis lane."""

from typing import Literal

from conftest import make_entry

from readily_engine.generation import Controls, Draw, Parameters


def draw(
    text: str = "Hello",
    voice: str = "narrator",
    *,
    parameters: Parameters | None = None,
    decode_mode: Literal["streaming", "non-streaming"] = "streaming",
    seed: int = 0,
) -> Draw:
    """One draw as the protocol's three arguments: text, Voice and Controls."""
    return Draw(text, voice, Controls(parameters or {}, decode_mode, seed))


def entry_for(settings):
    name, tag = settings.model_id.split(":")
    return make_entry(
        name=name,
        tag=tag,
        version=settings.catalog_version,
        default_voice=settings.voice_id,
        voices=[{"id": settings.voice_id, "name": "Test Voice", "language": "en"}],
    )
