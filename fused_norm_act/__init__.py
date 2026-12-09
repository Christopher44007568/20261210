"""Fused normalization + activation via a stateless C++ kernel."""

from .api import fused_norm_act, aux_bytes, aux_bytes_peak, reset_aux_peak
from .reference import reference_fused_norm_act
from ._kernel import (
    ACT_GELU,
    ACT_RELU,
    ACT_SILU,
    ACT_TANH,
    ACT_NONE,
)

__all__ = [
    "fused_norm_act",
    "reference_fused_norm_act",
    "aux_bytes",
    "aux_bytes_peak",
    "reset_aux_peak",
    "ACT_GELU",
    "ACT_RELU",
    "ACT_SILU",
    "ACT_TANH",
    "ACT_NONE",
]
