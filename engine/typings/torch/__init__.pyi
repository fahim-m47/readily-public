"""The slice of torch that `tools/export_pronunciation.py` calls."""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path

from . import export as export
from . import nn as nn
from . import onnx as onnx

class Tensor:
    def tolist(self) -> list[int]: ...
    def __getitem__(self, index: int) -> Tensor: ...

def tensor(data: Sequence[Sequence[int]]) -> Tensor: ...
def load[Checkpoint](f: Path, map_location: str, weights_only: bool) -> Checkpoint: ...
def inference_mode() -> AbstractContextManager[None]: ...
