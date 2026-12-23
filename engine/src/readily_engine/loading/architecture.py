"""The Architecture interface (ADR 0014): what one Voice Model's code
declares to the Engine around it. An Architecture is a package under `loading/`,
registered in `registry.py` under the id a Catalog entry's `architecture`
field names; everything the rest of the Engine needs from an Architecture is a
member here, so adding a member is a change every Architecture must answer and
`tests/architectures/test_registry.py` makes a missing answer a test failure.
What an Architecture must *do* is `tests/architectures/conformance.py`."""

from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel

from readily_engine.catalog import CatalogEntry
from readily_engine.generation import Synthesizer
from readily_engine.loading.references import VoiceReferences

# How a Voice conditions the model: `preset` picks a bundled style by id,
# `reference` conditions on a Voice Reference clip every Voice must carry.
type Conditioning = Literal["preset", "reference"]

# The runtime lane an Architecture runs on (CONTEXT.md). The Engine offers an
# entry to run or download only where `registry.available_backends()`
# includes its Backend.
type Backend = Literal["onnxruntime", "mlx-audio"]


@runtime_checkable
class Architecture(Protocol):
    @property
    def backend(self) -> Backend: ...

    @property
    def conditioning(self) -> Conditioning: ...

    # The text `LazySynthesizer.prewarm` runs through the model at boot.
    @property
    def warmup_text(self) -> str: ...

    # The rate every Block this Architecture makes comes at, which the webview
    # needs before the first Block exists to open its audio output. The MLX
    # lane refuses audio at any other rate, so this is never a guess served.
    @property
    def sample_rate(self) -> int: ...

    # The knobs `synthesize` reads, as the schema it parses the Controls'
    # parameters with. `loading/parameters.py` checks an entry against it at
    # Engine boot.
    @property
    def parameters(self) -> type[BaseModel]: ...

    def expected_files(self, entry: CatalogEntry) -> frozenset[str]:
        """Every path, relative to the promoted directory, that loading
        `entry` reads, sidecars read through a library included; the entry's
        pinned and derived files must cover them."""
        ...

    def load(
        self, model_dir: Path, entry: CatalogEntry, *, references: VoiceReferences
    ) -> Synthesizer:
        """Load the model from its promoted directory. `references` is the
        entry's Voice References, already verified and decoded — empty for a
        `preset` Architecture."""
        ...
