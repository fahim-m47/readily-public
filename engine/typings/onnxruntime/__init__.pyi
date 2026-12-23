# The part of onnxruntime the Engine and its tools call.
import os
from collections.abc import Mapping

import numpy as np
import numpy.typing as npt

class NodeArg:
    name: str

class InferenceSession:
    def __init__(
        self,
        path_or_bytes: str | bytes | os.PathLike[str],
        sess_options: object | None = ...,
        providers: list[str] | None = ...,
    ) -> None: ...
    def get_inputs(self) -> list[NodeArg]: ...
    def run(
        self,
        output_names: list[str] | None,
        input_feed: Mapping[str, npt.NDArray[np.generic]],
    ) -> list[npt.NDArray[np.generic]]: ...

def disable_telemetry_events() -> None: ...
