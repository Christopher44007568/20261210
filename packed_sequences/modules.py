"""Packed and ordinary padded sequence modules with identical parameter names."""

from __future__ import annotations

from typing import Optional

import torch
import torch.nn as nn
import torch.nn.functional as F

from .layout import PackedLayout


class PositionEmbedding(nn.Module):
    """Learned position table indexed by reset per-segment position ids."""

    def __init__(self, max_position: int, d_model: int) -> None:
        super().__init__()
        self.weight = nn.Parameter(torch.empty(max_position, d_model))
        nn.init.normal_(self.weight, mean=0.0, std=0.02)

    def forward(self, position_ids: torch.Tensor) -> torch.Tensor:
        return F.embedding(position_ids, self.weight)


class IsolatedLayerNorm(nn.Module):
    """LayerNorm over the hidden dimension only.

    The reduction axis is always the last dimension, so normalization never
    mixes tokens from different samples or sequence boundaries.
    """

    def __init__(self, d_model: int, eps: float = 1e-5) -> None:
        super().__init__()
        self.weight = nn.Parameter(torch.ones(d_model))
        self.bias = nn.Parameter(torch.zeros(d_model))
        self.eps = eps

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.layer_norm(
            x, (x.shape[-1],), self.weight, self.bias, self.eps
        )


class SegmentedAttention(nn.Module):
    """Block-diagonal attention over length-homogeneous packed groups."""

    def __init__(
        self,
        d_model: int,
        num_heads: int,
        *,
        dropout: float = 0.0,
        causal: bool = False,
    ) -> None:
        super().__init__()
        if d_model % num_heads != 0:
            raise ValueError("d_model must be divisible by num_heads")
        self.d_model = d_model
        self.num_heads = num_heads
        self.head_dim = d_model // num_heads
        self.dropout = dropout
        self.causal = causal
        self.qkv = nn.Linear(d_model, 3 * d_model)
        self.out_proj = nn.Linear(d_model, d_model)

    def forward(self, x: torch.Tensor, layout: PackedLayout) -> torch.Tensor:
        num_tokens, d_model = x.shape
        qkv = self.qkv(x).view(num_tokens, 3, self.num_heads, self.head_dim)
        query, key, value = qkv.unbind(dim=1)
        group_outputs: list[torch.Tensor] = []

        if not layout.groups:
            empty_attended = query.reshape(num_tokens, d_model)
            return self.out_proj(empty_attended)

        for group in layout.groups:
            token_slice = slice(group.start, group.end)
            query_group = (
                query[token_slice]
                .view(group.count, group.length, self.num_heads, self.head_dim)
                .transpose(1, 2)
            )
            key_group = (
                key[token_slice]
                .view(group.count, group.length, self.num_heads, self.head_dim)
                .transpose(1, 2)
            )
            value_group = (
                value[token_slice]
                .view(group.count, group.length, self.num_heads, self.head_dim)
                .transpose(1, 2)
            )
            attended = F.scaled_dot_product_attention(
                query_group,
                key_group,
                value_group,
                dropout_p=self.dropout if self.training else 0.0,
                is_causal=self.causal,
            )
            attended = (
                attended.transpose(1, 2)
                .reshape(group.token_count, d_model)
            )
            group_outputs.append(attended)

        attended_all = torch.cat(group_outputs, dim=0)
        return self.out_proj(attended_all)


class PaddedAttention(nn.Module):
    """Ordinary padded-batch attention with an explicit key padding mask."""

    def __init__(
        self,
        d_model: int,
        num_heads: int,
        *,
        dropout: float = 0.0,
        causal: bool = False,
    ) -> None:
        super().__init__()
        if d_model % num_heads != 0:
            raise ValueError("d_model must be divisible by num_heads")
        self.d_model = d_model
        self.num_heads = num_heads
        self.head_dim = d_model // num_heads
        self.dropout = dropout
        self.causal = causal
        self.qkv = nn.Linear(d_model, 3 * d_model)
        self.out_proj = nn.Linear(d_model, d_model)

    def _padding_mask(
        self, lengths: torch.Tensor, time_length: int, dtype: torch.dtype, device
    ) -> torch.Tensor:
        lengths = lengths.to(device=device, dtype=torch.long).reshape(-1)
        key_positions = torch.arange(time_length, device=device)
        padded_keys = key_positions[None, :] >= lengths[:, None]

        if not self.causal:
            mask = torch.zeros(
                lengths.numel(), 1, 1, time_length, device=device, dtype=dtype
            )
            return mask.masked_fill_(padded_keys[:, None, None, :], float("-inf"))

        query_positions = key_positions[:, None]
        causal_future = key_positions[None, :] > query_positions
        mask = torch.zeros(
            lengths.numel(), 1, time_length, time_length, device=device, dtype=dtype
        )
        mask.masked_fill_(causal_future[None, None, :, :], float("-inf"))
        mask.masked_fill_(padded_keys[:, None, None, :], float("-inf"))
        return mask

    def forward(self, x: torch.Tensor, lengths: torch.Tensor) -> torch.Tensor:
        batch_size, time_length, d_model = x.shape
        qkv = self.qkv(x).view(
            batch_size, time_length, 3, self.num_heads, self.head_dim
        )
        query, key, value = qkv.unbind(dim=2)
        query = query.transpose(1, 2)
        key = key.transpose(1, 2)
        value = value.transpose(1, 2)
        attention_mask = self._padding_mask(
            lengths, time_length, x.dtype, x.device
        )
        attended = F.scaled_dot_product_attention(
            query,
            key,
            value,
            attn_mask=attention_mask,
            dropout_p=self.dropout if self.training else 0.0,
            is_causal=False,
        )
        attended = attended.transpose(1, 2).reshape(batch_size, time_length, d_model)
        return self.out_proj(attended)


class _SequenceModuleBase(nn.Module):
    def __init__(
        self,
        d_model: int = 64,
        num_heads: int = 4,
        max_position: int = 128,
        d_ff: Optional[int] = None,
        eps: float = 1e-5,
        causal: bool = False,
        dropout: float = 0.0,
    ) -> None:
        super().__init__()
        self.num_heads = num_heads
        if d_ff is None:
            d_ff = 4 * d_model
        self.d_model = d_model
        self.position = PositionEmbedding(max_position, d_model)
        self.norm1 = IsolatedLayerNorm(d_model, eps)
        self.norm2 = IsolatedLayerNorm(d_model, eps)
        self.ff1 = nn.Linear(d_model, d_ff)
        self.ff2 = nn.Linear(d_ff, d_model)
        self.causal = causal
        self.dropout = dropout

    def _feed_forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.ff2(F.gelu(self.ff1(x)))


class _CoreModule(nn.Module):
    """Position embedding, isolated norms, and sample-local attention."""

    def __init__(
        self,
        d_model: int = 32,
        num_heads: int = 4,
        max_position: int = 128,
        eps: float = 1e-5,
        causal: bool = False,
        dropout: float = 0.0,
    ) -> None:
        super().__init__()
        self.d_model = d_model
        self.num_heads = num_heads
        self.causal = causal
        self.dropout = dropout
        self.position = PositionEmbedding(max_position, d_model)
        self.norm1 = IsolatedLayerNorm(d_model, eps)
        self.norm2 = IsolatedLayerNorm(d_model, eps)


class PackedSequenceModule(_CoreModule):
    """Packed core: reset positions + block-diagonal attention + token norm."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.attention = SegmentedAttention(
            self.d_model,
            self.num_heads,
            dropout=self.dropout,
            causal=self.causal,
        )

    def forward(self, x: torch.Tensor, layout: PackedLayout) -> torch.Tensor:
        position_ids = layout.position_ids(device=x.device)
        hidden = self.norm1(x + self.position(position_ids))
        residual = x + self.attention(hidden, layout)
        return self.norm2(residual)


class PaddedSequenceModule(_CoreModule):
    """Ordinary padded reference for the same position/attention/norm core."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.attention = PaddedAttention(
            self.d_model,
            self.num_heads,
            dropout=self.dropout,
            causal=self.causal,
        )

    def forward(self, x: torch.Tensor, lengths: torch.Tensor) -> torch.Tensor:
        time_length = int(x.shape[1])
        position_ids = torch.arange(time_length, device=x.device, dtype=torch.long)
        hidden = self.norm1(x + self.position(position_ids))
        residual = x + self.attention(hidden, lengths)
        return self.norm2(residual)


class PackedTransformerBlock(_SequenceModuleBase):
    """Full pre-norm Transformer block using the packed core execution."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.attention = SegmentedAttention(
            self.d_model,
            self.num_heads,
            dropout=self.dropout,
            causal=self.causal,
        )

    def forward(self, x: torch.Tensor, layout: PackedLayout) -> torch.Tensor:
        position_ids = layout.position_ids(device=x.device)
        hidden = self.norm1(x + self.position(position_ids))
        x = x + self.attention(hidden, layout)
        hidden = self.norm2(x)
        return x + self._feed_forward(hidden)


class PaddedTransformerBlock(_SequenceModuleBase):
    """Full padded pre-norm Transformer block reference."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.attention = PaddedAttention(
            self.d_model,
            self.num_heads,
            dropout=self.dropout,
            causal=self.causal,
        )

    def forward(self, x: torch.Tensor, lengths: torch.Tensor) -> torch.Tensor:
        time_length = int(x.shape[1])
        position_ids = torch.arange(time_length, device=x.device, dtype=torch.long)
        hidden = self.norm1(x + self.position(position_ids))
        x = x + self.attention(hidden, lengths)
        hidden = self.norm2(x)
        return x + self._feed_forward(hidden)
