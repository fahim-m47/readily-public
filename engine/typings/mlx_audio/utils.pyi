# The part of mlx_audio.utils that `loading.mlx_lane.load_without_hook` calls.
from collections.abc import Callable, Mapping
from typing import Protocol

class ModelConfig(Protocol):
    @classmethod
    def from_dict(cls, config: Mapping[str, object]) -> ModelConfig: ...

# The module an mlx-audio model type lives in. Which model its `Model` builds
# depends on the config.json, so the caller names it by annotating the result.
class ModelModule[M]:
    Model: Callable[[ModelConfig], M]
    ModelConfig: type[ModelConfig]

def load_config(model_path: object) -> dict[str, object]: ...
def load_weights(model_path: object) -> dict[str, object]: ...
def get_model_class[M](
    model_type: str,
    model_name: list[str] | None,
    category: str,
    model_remapping: Mapping[str, str],
) -> tuple[ModelModule[M], str]: ...
def apply_quantization(
    model: object,
    config: Mapping[str, object],
    weights: Mapping[str, object],
    class_predicate: object,
) -> None: ...
