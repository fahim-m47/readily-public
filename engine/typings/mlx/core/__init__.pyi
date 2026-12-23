# The part of mlx.core the Engine calls. mlx installs on Apple silicon only.
import numpy as np
import numpy.typing as npt

from . import random as random

class array:
    def __init__(self, val: npt.NDArray[np.float32]) -> None: ...
    def __getitem__(self, key: tuple[slice | None, ...]) -> array: ...

def clear_cache() -> None: ...
