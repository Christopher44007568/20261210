"""Pure-Python hot kernels and ctypes marshalling for the updater."""

from __future__ import annotations

import ctypes
from typing import Sequence

from .format import LPFormat
from .prng import counter_word


def sr_commit_python(
    params: list[float],
    momentum: list[float],
    grad: Sequence[float],
    lr: float,
    beta: float,
    fmt: LPFormat,
    seed: int,
    step: int,
    coords: Sequence[int] | None = None,
) -> None:
    """Fused momentum + coordinate-keyed stochastic rounding (Python).

    ``coords`` optionally maps local array positions to global parameter
    indices (used by sharded updaters) so the random word is a pure function
    of the logical coordinate.  When ``coords is None`` local index equals
    global index.
    """
    n = len(params)
    if len(momentum) != n or len(grad) != n:
        raise ValueError("parameter/momentum/gradient length mismatch")
    for local in range(n):
        global_index = local if coords is None else coords[local]
        momentum_value = beta * momentum[local] + grad[local]
        momentum[local] = momentum_value
        candidate = params[local] - lr * momentum_value
        word = counter_word(seed, step, global_index)
        params[local] = fmt.round_scalar(candidate, word)


def trunc_commit_fused(
    params: list[float],
    momentum: list[float],
    grad: Sequence[float],
    lr: float,
    beta: float,
    fmt: LPFormat,
) -> None:
    """Optimized same-structure truncation kernel (for like-for-like timing)."""
    n = len(params)
    truncate = fmt.truncate_scalar
    for i in range(n):
        momentum_value = beta * momentum[i] + grad[i]
        momentum[i] = momentum_value
        params[i] = truncate(params[i] - lr * momentum_value)


def native_sr_commit(
    lib: ctypes.CDLL,
    params: list[float],
    momentum: list[float],
    grad: Sequence[float],
    lr: float,
    beta: float,
    mantissa_bits: int,
    seed: int,
    step: int,
) -> None:
    """Run the C SR kernel over lists with ctypes marshalling."""
    n = len(params)
    p_arr = (ctypes.c_double * n)(*params)
    m_arr = (ctypes.c_double * n)(*momentum)
    g_arr = (ctypes.c_double * n)(*grad)
    rc = lib.sr_update(p_arr, m_arr, g_arr, n, lr, beta, mantissa_bits,
                       ctypes.c_uint64(seed & ((1 << 64) - 1)),
                       ctypes.c_uint64(step & ((1 << 64) - 1)))
    if rc != 0:
        raise RuntimeError(f"native sr_update returned {rc}")
    params[:] = list(p_arr)
    momentum[:] = list(m_arr)


def native_trunc_commit(
    lib: ctypes.CDLL,
    params: list[float],
    momentum: list[float],
    grad: Sequence[float],
    lr: float,
    beta: float,
    mantissa_bits: int,
) -> None:
    """Run the C truncation kernel over lists with ctypes marshalling."""
    n = len(params)
    p_arr = (ctypes.c_double * n)(*params)
    m_arr = (ctypes.c_double * n)(*momentum)
    g_arr = (ctypes.c_double * n)(*grad)
    rc = lib.trunc_update(p_arr, m_arr, g_arr, n, lr, beta, mantissa_bits)
    if rc != 0:
        raise RuntimeError(f"native trunc_update returned {rc}")
    params[:] = list(p_arr)
    momentum[:] = list(m_arr)
