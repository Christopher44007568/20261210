"""Long-run systematic-bias audit for stochastic versus truncation rounding.

The canonical 10-million-update audit repeatedly applies the SR rounding
update to one fixed non-grid target with fresh coordinate random words.  For
SR the empirical mean rounds to the exact target (unbiased); the measured
relative systematic offset shrinks with ``1/sqrt(K)`` and is far below
``1e-7`` at the default width.  Truncation always chops the same fraction in
the same direction, producing a persistent offset of order one grid ULP
(roughly ``2**(-mantissa_bits)`` relative), i.e. linear one-directional drift
in a coupled loop.

The counting loop is deliberately allocation-free: because the target's grid
position is fixed, only the count of "round up" decisions is needed to
reconstruct the empirical mean.
"""

from __future__ import annotations

from .format import LPFormat, f64_to_bits, bits_to_f64
from .prng import splitmix64, GOLDEN2

BIAS_LIMIT = 1e-7


def _fixed_target(mantissa_bits: int, fraction_units: int | None = None
                 ) -> tuple[float, int, int, float, float]:
    """Return ``(target, trunc_bits, remainder, y_lo, grid_step)``."""
    fmt = LPFormat(mantissa_bits=mantissa_bits, name=f"bias-lp{mantissa_bits}")
    d = fmt.discard_bits
    low_mask = fmt.low_mask
    base_bits = f64_to_bits(1.0)  # 0x3FF0000000000000, grid-aligned at any m
    if fraction_units is None:
        # A stable non-integer grid fraction (roughly 1/3 plus a salt).
        fraction_units = ((1 << d) // 3 + 0x5DEECE66D) & low_mask
        if fraction_units == 0:
            fraction_units = 1
    remainder = fraction_units & low_mask
    target_bits = (base_bits & ~low_mask) | remainder
    target = bits_to_f64(target_bits)
    trunc_bits = target_bits & ~low_mask
    y_lo = bits_to_f64(trunc_bits)
    y_hi = bits_to_f64(trunc_bits + fmt.grid_step_bits)
    grid_step = y_hi - y_lo
    return target, trunc_bits, remainder, y_lo, grid_step


def long_run_bias_audit(k: int = 10_000_000, mantissa_bits: int = 18,
                        seed: int = 20261210) -> dict:
    """Run ``k`` deterministic SR rounding updates and measure systematic bias."""
    target, _trunc_bits, remainder, y_lo, grid_step = _fixed_target(mantissa_bits)
    low_mask = LPFormat(mantissa_bits=mantissa_bits).low_mask
    expected_prob = remainder / (1 << LPFormat(mantissa_bits=mantissa_bits).discard_bits)

    ups = 0
    # Tight counter loop: word k is a pure function of the repeat index.
    state_seed = seed & ((1 << 64) - 1)
    for repeat in range(k):
        word = splitmix64((state_seed ^ ((repeat * GOLDEN2) & ((1 << 64) - 1)))
                          & ((1 << 64) - 1))
        if (word & low_mask) < remainder:
            ups += 1

    empirical_mean = y_lo + (ups / k) * grid_step
    bias_abs = abs(empirical_mean - target)
    bias_rel = bias_abs / abs(target)
    expected_ups = expected_prob * k
    z_score = abs(ups - expected_ups) / max(1.0, (k * expected_prob * (1 - expected_prob)) ** 0.5)
    return {
        "kind": "stochastic_long_run_bias",
        "updates": k,
        "mantissa_bits": mantissa_bits,
        "seed": seed,
        "target": target,
        "round_up_count": ups,
        "expected_round_up_count": expected_ups,
        "empirical_mean": empirical_mean,
        "systematic_offset_abs": bias_abs,
        "systematic_offset_rel": bias_rel,
        "z_score_vs_binomial": z_score,
        "limit_rel": BIAS_LIMIT,
        "passed": bias_rel <= BIAS_LIMIT,
    }


def truncation_bias_audit(k: int = 10_000_000, mantissa_bits: int = 18) -> dict:
    """Measure the persistent one-directional offset of truncation."""
    target, _trunc_bits, remainder, y_lo, grid_step = _fixed_target(mantissa_bits)
    offset_abs = abs(y_lo - target)
    offset_rel = offset_abs / abs(target)
    return {
        "kind": "truncation_long_run_bias",
        "updates": k,
        "mantissa_bits": mantissa_bits,
        "target": target,
        "truncated_value": y_lo,
        "systematic_offset_abs": offset_abs,
        "systematic_offset_rel": offset_rel,
        "grid_step": grid_step,
        # Truncation applies the same signed chop on every update; in a
        # coupled trajectory this offset accumulates linearly.
        "linear_drift_after_k_grid_units": offset_abs * k / max(grid_step, 1e-300),
        "passed_sr_contrast": offset_rel > BIAS_LIMIT,
    }
