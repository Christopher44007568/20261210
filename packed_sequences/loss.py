"""Loss normalization that uses the exact valid/non-ignored token count."""

from __future__ import annotations

import torch
import torch.nn.functional as F


class PackedTokenLoss(torch.nn.Module):
    """Cross entropy over packed token logits with unchanged mean denominator."""

    def __init__(self, ignore_index: int = -100, reduction: str = "mean") -> None:
        super().__init__()
        if reduction not in {"mean", "sum", "none"}:
            raise ValueError("reduction must be 'mean', 'sum', or 'none'")
        self.ignore_index = ignore_index
        self.reduction = reduction

    def forward(
        self,
        logits: torch.Tensor,
        targets: torch.Tensor,
        *,
        layout=None,
    ) -> torch.Tensor:
        if logits.ndim != 2:
            raise ValueError("logits must have shape [num_tokens, vocab_size]")
        if targets.shape != logits.shape[:1]:
            raise ValueError("targets must have shape [num_tokens]")

        if self.reduction == "none":
            return F.cross_entropy(
                logits, targets, ignore_index=self.ignore_index, reduction="none"
            )
        return F.cross_entropy(
            logits,
            targets,
            ignore_index=self.ignore_index,
            reduction=self.reduction,
        )


def packed_cross_entropy(
    logits: torch.Tensor,
    targets: torch.Tensor,
    *,
    ignore_index: int = -100,
    reduction: str = "mean",
) -> torch.Tensor:
    return PackedTokenLoss(ignore_index=ignore_index, reduction=reduction)(logits, targets)


def per_sample_token_losses(
    logits: torch.Tensor,
    targets: torch.Tensor,
    layout,
    *,
    ignore_index: int = -100,
) -> torch.Tensor:
    """Return ``[B]`` summed CE for each packed segment.

    Empty segments and segments whose labels are all ignored contribute zero.
    The global mean should divide the sum of these values by the total number
    of non-ignored labels, not by ``B`` or the padded time width.
    """
    losses = F.cross_entropy(
        logits, targets, ignore_index=ignore_index, reduction="none"
    )
    result = logits.new_zeros((layout.batch_size,), dtype=logits.dtype)
    offsets = layout.offsets.to(torch.long).tolist()
    for segment in range(layout.batch_size):
        start = int(offsets[segment])
        end = int(offsets[segment + 1])
        if end > start:
            result[segment] = losses[start:end].sum()
    return result


def valid_label_count(targets: torch.Tensor, ignore_index: int = -100) -> torch.Tensor:
    return torch.count_nonzero(targets != ignore_index)
