"""The session contract and runtime policy shared by ONNX loaders."""

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt

# A graph's input or output tensor, whatever its dtype.
type Tensor = npt.NDArray[np.generic]


class Session(Protocol):
    """The one call the loaders make of an ONNX Runtime session."""

    def run(self, outputs: None, inputs: Mapping[str, Tensor], /) -> list[Tensor]: ...


def onnx_session(path: Path) -> Session:
    import onnxruntime as ort  # noqa: PLC0415 -- not loaded at Engine start

    ort.disable_telemetry_events()
    # The ORT arena stays at its defaults deliberately. Measured on macOS:
    # disabling it raises resident RSS (malloc keeps freed pages the
    # arena would reuse) and every cap knob — per-run shrinkage,
    # kSameAsRequested, device-allocator initializers — lands within noise
    # of the default's ~935MB. The real RSS lever is an int8 model, which
    # is a Catalog change, not a session option.
    # Loaded from its path, never from bytes: ORT given a serialised graph
    # holds about a gigabyte more resident memory for Kokoro than ORT
    # given the same graph's file, which is why the store writes the
    # duration-exposing graph to disk (`store/derived.py`).
    return ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
