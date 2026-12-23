# The part of audiostretchy's TDHS binding the Engine calls.
import numpy as np
import numpy.typing as npt

class TDHSAudioStretch:
    STRETCH_FAST_FLAG: int
    STRETCH_DUAL_FLAG: int
    handle: object
    def __init__(
        self, shortest_period: int, longest_period: int, num_chans: int, flags: int
    ) -> None: ...
    def output_capacity(self, max_num_samples: int, max_ratio: float) -> int: ...
    def process_samples(
        self,
        samples: npt.NDArray[np.int16],
        num_samples: int,
        output: npt.NDArray[np.int16],
        ratio: float,
    ) -> int: ...
    def flush(self, output: npt.NDArray[np.int16]) -> int: ...
    def deinit(self) -> None: ...
