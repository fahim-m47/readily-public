from pathlib import Path

from . import Tensor, nn
from .export import Dim

class ONNXProgram:
    def save(self, destination: Path, *, external_data: bool) -> None: ...

def export(
    model: nn.Module,
    args: tuple[Tensor, ...],
    *,
    dynamo: bool,
    dynamic_shapes: dict[str, dict[int, Dim]],
    input_names: list[str],
    output_names: list[str],
    opset_version: int,
) -> ONNXProgram: ...
