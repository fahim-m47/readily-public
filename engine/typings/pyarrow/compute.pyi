"""The slice of pyarrow that `tools/reference_clips.py` calls."""

class Expression:
    def __eq__(self, other: object) -> Expression: ...  # type: ignore[override]

def field(*name_or_index: str) -> Expression: ...
