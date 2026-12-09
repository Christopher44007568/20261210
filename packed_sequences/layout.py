"""Packed layout and bidirectional mapping between padded and compact batches."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

import torch


class PackedLayoutError(ValueError):
    """Raised when lengths, offsets, or mappings are inconsistent."""


@dataclass(frozen=True)
class GroupPlan:
    """One contiguous run of equally long packed segments."""

    length: int
    count: int
    start: int

    @property
    def end(self) -> int:
        return self.start + self.count * self.length

    @property
    def token_count(self) -> int:
        return self.count * self.length


@dataclass(frozen=True)
class PackedLayout:
    """Static routing metadata for a compact token stream.

    ``offsets`` has ``B + 1`` entries.  ``offsets[j]:offsets[j + 1]`` is the
    token range of packed segment ``j``.  An empty sample is represented by
    two equal adjacent offsets, so it still occupies one batch slot.

    Canonical packed order is stable-sorted by length.  ``order[j]`` is the
    original padded-batch sample index represented by packed segment ``j``.
    Sorting makes every equal-length group a single contiguous slice and avoids
    per-token gather/scatter indices.
    """

    offsets: torch.Tensor
    order: torch.Tensor
    groups: tuple[GroupPlan, ...]
    index_dtype: torch.dtype = torch.int32

    @classmethod
    def create(
        cls,
        lengths: Sequence[int] | torch.Tensor,
        *,
        sort_by_length: bool = True,
        index_dtype: torch.dtype = torch.int32,
    ) -> "PackedLayout":
        length_tensor = torch.as_tensor(lengths, dtype=torch.long).reshape(-1)
        if length_tensor.numel() == 0:
            raise PackedLayoutError("lengths must contain at least one sample")
        if torch.any(length_tensor < 0):
            raise PackedLayoutError("sequence lengths must be non-negative")

        if sort_by_length:
            order = torch.argsort(length_tensor, stable=True)
            packed_lengths = length_tensor.index_select(0, order)
        else:
            order = torch.arange(length_tensor.numel(), dtype=torch.long)
            packed_lengths = length_tensor

        offsets_long = torch.zeros(length_tensor.numel() + 1, dtype=torch.long)
        offsets_long[1:] = torch.cumsum(packed_lengths, dim=0)
        offsets = offsets_long.to(index_dtype)
        order_index = order.to(index_dtype)

        groups: list[GroupPlan] = []
        lengths_list = packed_lengths.tolist()
        segment_start = 0
        token_start = 0
        while segment_start < len(lengths_list):
            length = int(lengths_list[segment_start])
            segment_end = segment_start + 1
            while (
                segment_end < len(lengths_list)
                and int(lengths_list[segment_end]) == length
            ):
                segment_end += 1
            count = segment_end - segment_start
            if length > 0:
                groups.append(GroupPlan(length, count, token_start))
                token_start += count * length
            segment_start = segment_end

        if token_start != int(offsets_long[-1]):
            raise PackedLayoutError("internal group offset accounting mismatch")
        return cls(offsets=offsets, order=order_index, groups=tuple(groups),
                   index_dtype=index_dtype)

    @property
    def batch_size(self) -> int:
        return int(self.offsets.numel() - 1)

    @property
    def num_tokens(self) -> int:
        return int(self.offsets[-1])

    @property
    def max_length(self) -> int:
        return max((group.length for group in self.groups), default=0)

    def packed_lengths(self) -> torch.Tensor:
        return self.offsets[1:].to(torch.long) - self.offsets[:-1].to(torch.long)

    def original_order(self) -> torch.Tensor:
        """Return ``order`` as a long tensor."""
        return self.order.to(torch.long)

    def inverse_order(self) -> torch.Tensor:
        order = self.original_order()
        inverse = torch.empty_like(order)
        inverse[order] = torch.arange(order.numel(), dtype=torch.long)
        return inverse

    def position_ids(self, *, device: torch.device | str | None = None,
                     dtype: torch.dtype = torch.long) -> torch.Tensor:
        """Build reset local positions ``0..L-1`` for every packed token."""
        if device is None:
            device = self.offsets.device
        parts: list[torch.Tensor] = []
        for group in self.groups:
            # repeat() places [0, ..., L-1] once per sample in the group.
            parts.append(
                torch.arange(group.length, device=device, dtype=dtype)
                .repeat(group.count)
            )
        if not parts:
            return torch.empty((0,), device=device, dtype=dtype)
        return torch.cat(parts, dim=0)

    def metadata_element_count(self) -> int:
        """Number of routing index values, excluding per-token activations."""
        group_values = 2 * len(self.groups)
        return int(self.offsets.numel() + self.order.numel() + group_values)

    def metadata_bytes(self) -> int:
        group_bytes = 8 * len(self.groups) * 2
        return int(
            self.offsets.element_size() * self.offsets.numel()
            + self.order.element_size() * self.order.numel()
            + group_bytes
        )

    def index_overhead_ratio(self, input_length: Optional[int] = None) -> float:
        """Routing-index values divided by packed input-token count."""
        denominator = self.num_tokens if input_length is None else int(input_length)
        if denominator == 0:
            return 0.0 if self.metadata_element_count() == 0 else float("inf")
        return self.metadata_element_count() / denominator


@dataclass
class PackedBatch:
    """Compact tokens and optional aligned targets."""

    tokens: torch.Tensor
    layout: PackedLayout
    targets: Optional[torch.Tensor] = None
    tail_padding_tokens: int = 0

    @property
    def num_valid_tokens(self) -> int:
        return int(self.tokens.shape[0])

    def index_overhead_ratio(self) -> float:
        return self.layout.index_overhead_ratio(self.num_valid_tokens)


def _lengths_tensor(lengths: Sequence[int] | torch.Tensor, batch_size: int) -> torch.Tensor:
    result = torch.as_tensor(lengths, dtype=torch.long).reshape(-1)
    if result.numel() != batch_size:
        raise PackedLayoutError(
            f"lengths has {result.numel()} entries but batch has {batch_size}"
        )
    if torch.any(result < 0):
        raise PackedLayoutError("sequence lengths must be non-negative")
    return result


def pack_padded(
    padded: torch.Tensor,
    lengths: Sequence[int] | torch.Tensor,
    targets: Optional[torch.Tensor] = None,
    *,
    sort_by_length: bool = True,
    index_dtype: torch.dtype = torch.int32,
) -> PackedBatch:
    """Pack ``[B, T, ...]`` padded tokens and optional ``[B, T]`` targets.

    Padding columns are selected away using ``lengths``.  Samples may be
    reordered by the stable length sort; ``PackedLayout.order`` records the
    permutation needed to restore the original batch order.
    """
    if padded.ndim < 2:
        raise PackedLayoutError("padded must have shape [B, T, ...]")
    batch_size, max_length = int(padded.shape[0]), int(padded.shape[1])
    length_tensor = _lengths_tensor(lengths, batch_size)
    if torch.any(length_tensor > max_length):
        raise PackedLayoutError("a length exceeds the padded time dimension")

    layout = PackedLayout.create(
        length_tensor, sort_by_length=sort_by_length, index_dtype=index_dtype
    )
    order = layout.original_order()
    sorted_lengths = layout.packed_lengths().to(padded.device)
    valid_mask = torch.arange(max_length, device=padded.device)[None, :] < sorted_lengths[:, None]

    ordered = padded.index_select(0, order.to(padded.device))
    packed_tokens = ordered[valid_mask]
    if packed_tokens.shape[0] != layout.num_tokens:
        raise PackedLayoutError("packed token count does not match offsets")

    packed_targets = None
    if targets is not None:
        if targets.shape != (batch_size, max_length):
            raise PackedLayoutError(
                f"targets must have shape {(batch_size, max_length)}, got {tuple(targets.shape)}"
            )
        ordered_targets = targets.index_select(0, order.to(targets.device))
        packed_targets = ordered_targets[valid_mask.to(targets.device)]

    return PackedBatch(
        tokens=packed_tokens,
        layout=layout,
        targets=packed_targets,
        tail_padding_tokens=0,
    )


def unpack_packed(
    packed: torch.Tensor,
    layout: PackedLayout,
    *,
    max_length: Optional[int] = None,
    fill_value: float = 0.0,
) -> torch.Tensor:
    """Restore a packed ``[N, ...]`` tensor to ``[B, T, ...]`` sample order."""
    if packed.ndim != 2:
        raise PackedLayoutError("packed must have shape [N, D]")
    batch_size = layout.batch_size
    width = int(packed.shape[1])
    if max_length is None:
        max_length = layout.max_length
    if max_length < layout.max_length:
        raise PackedLayoutError("max_length is smaller than the longest segment")

    result = packed.new_full((batch_size, max_length, width), fill_value)
    offsets = layout.offsets.to(torch.long).tolist()
    order = layout.original_order().tolist()
    for packed_segment in range(batch_size):
        start = int(offsets[packed_segment])
        end = int(offsets[packed_segment + 1])
        original_sample = int(order[packed_segment])
        result[original_sample, : end - start] = packed[start:end]
    return result
