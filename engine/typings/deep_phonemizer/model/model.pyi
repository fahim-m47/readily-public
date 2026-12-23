"""The slice of DeepPhonemizer that `tools/export_pronunciation.py` calls."""

from collections.abc import Mapping
from typing import Self

import torch

class ForwardTransformer(torch.nn.Module):
    @classmethod
    def from_config(cls, config: Mapping[str, object]) -> Self: ...
    def load_state_dict(self, state_dict: Mapping[str, object]) -> None: ...
    def forward(self, batch: Mapping[str, torch.Tensor]) -> torch.Tensor: ...
