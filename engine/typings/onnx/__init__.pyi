"""The slice of onnx that `tools/export_pronunciation.py` calls."""

from collections.abc import MutableSequence, Sequence
from pathlib import Path

class StringStringEntryProto:
    key: str
    value: str

class NodeProto:
    metadata_props: MutableSequence[StringStringEntryProto]

class GraphProto:
    node: Sequence[NodeProto]

class ModelProto:
    graph: GraphProto

def load(f: Path) -> ModelProto: ...
def save(proto: ModelProto, f: Path) -> None: ...
