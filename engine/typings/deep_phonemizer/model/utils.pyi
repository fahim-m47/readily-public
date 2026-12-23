import torch

def get_dedup_tokens(
    logits_batch: torch.Tensor,
) -> tuple[torch.Tensor, torch.Tensor]: ...
