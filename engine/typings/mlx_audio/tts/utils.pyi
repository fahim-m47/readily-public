# The part of mlx_audio.tts.utils the Engine calls.
from pathlib import Path

MODEL_REMAPPING: dict[str, str]

# What `load` returns depends on the checkpoint's config.json, which no type can
# say, so the caller names it: each Architecture declares the Protocol for the
# one model it loads and annotates the call with it.
def load[Model](model_path: Path, lazy: bool = ...) -> Model: ...
