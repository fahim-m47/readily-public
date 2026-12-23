"""PCM cleanup for the Readily Engine."""

import numpy as np
import numpy.typing as npt

MIN_PLAYBACK_SPEED = 0.5
MAX_PLAYBACK_SPEED = 3.0

# Mono float32 PCM, the one sample format audio passes between Engine modules.
FloatPcm = npt.NDArray[np.float32]
