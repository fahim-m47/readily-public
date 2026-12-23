# The part of pysbd the Engine calls: the chunker asks a Segmenter's
# processor for the sentences and finds their offsets itself; the tests
# compare it with `segment`.

# Not exported by pysbd; only `Segmenter.processor` hands one out.
class _Processor:
    # The text's sentences as pysbd's rules leave them. Never called on an
    # empty text, which comes back as itself rather than as a list.
    def process(self) -> list[str]: ...

class Segmenter:
    def __init__(
        self,
        language: str = ...,
        clean: bool = ...,
        doc_type: str | None = ...,
    ) -> None: ...
    def processor(self, text: str) -> _Processor: ...
    def segment(self, text: str) -> list[str]: ...
