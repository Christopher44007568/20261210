"""High-precision stepwise reference implementation.

Every reduction runs in float64 and normalization/activation are separate
steps, mirroring a careful "Python stepwise" pipeline. It is the ground truth
for the <=1e-5 accuracy tests and the performance baseline for benchmarking.
"""

from __future__ import annotations

import numpy as np

from ._kernel import ACT_GELU, ACT_RELU, ACT_SILU, ACT_TANH, ACT_NONE


def _welford_mean_var(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Row-wise Welford mean/variance in float64, processed in element order.

    A plain sum/sumsq formulation loses all significant digits for near-constant
    data, so the reference itself uses Welford to remain trustworthy on the
    tiny-variance test cases.
    """
    x64 = np.ascontiguousarray(x, dtype=np.float64)
    rows, cols = x64.shape
    mean = np.zeros(rows, dtype=np.float64)
    m2 = np.zeros(rows, dtype=np.float64)
    for j in range(cols):
        value = x64[:, j]
        delta = value - mean
        mean += delta / (j + 1)
        delta2 = value - mean
        m2 += delta * delta2
    if cols > 1:
        variance = m2 / cols
    else:
        variance = np.zeros_like(m2)
    return mean, variance


def _apply_activation(x: np.ndarray, activation: int) -> np.ndarray:
    if activation == ACT_GELU:
        return 0.5 * x * (1.0 + _vectorized_erf(x / np.sqrt(2.0)))
    if activation == ACT_RELU:
        return np.maximum(x, 0.0)
    if activation == ACT_SILU:
        return x / (1.0 + np.exp(-x))
    if activation == ACT_TANH:
        return np.tanh(x)
    if activation == ACT_NONE:
        return x
    raise ValueError(f"unsupported activation code {activation}")


def _vectorized_erf(x: np.ndarray) -> np.ndarray:
    # math.erf per element would dominate the baseline runtime; use scipy when
    # available, otherwise a numerically solid libm-backed ufunc.
    try:
        from scipy.special import erf  # type: ignore

        return erf(x)
    except Exception:
        import math

        return np.vectorize(math.erf, otypes=[np.float64])(x)


def reference_fused_norm_act(
    x: np.ndarray,
    weight: np.ndarray | None = None,
    bias: np.ndarray | None = None,
    activation: int = ACT_GELU,
    eps: float = 1e-5,
) -> np.ndarray:
    """Stepwise float64 reference; output dtype matches the input dtype."""
    if x.ndim != 2:
        raise ValueError("reference expects a 2D array")
    rows, cols = x.shape
    if rows == 0 or cols == 0:
        return np.empty_like(x)

    x64 = np.ascontiguousarray(x, dtype=np.float64)

    # Step 1: statistics.
    mean, variance = _welford_mean_var(x64)

    # Step 2: normalize. No variance floor beyond the requested eps.
    denom = variance + eps
    with np.errstate(divide="ignore", invalid="ignore"):
        inv_std = np.where(denom > 0.0, 1.0 / np.sqrt(np.where(denom > 0.0, denom, 1.0)), 0.0)
    normalized = (x64 - mean[:, None]) * inv_std[:, None]

    # Step 3: affine transform.
    if weight is not None:
        normalized = normalized * np.asarray(weight, dtype=np.float64)
    if bias is not None:
        normalized = normalized + np.asarray(bias, dtype=np.float64)

    # Step 4: activation, separately.
    result = _apply_activation(normalized, activation)
    return result.astype(x.dtype, copy=True)
