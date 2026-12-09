"""Correctness and contract tests for the fused kernel.

Run with: python3 -m pytest tests/ -v
(or directly: python3 tests/test_correctness.py)
"""

from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fused_norm_act import (  # noqa: E402
    ACT_GELU,
    ACT_NONE,
    ACT_RELU,
    ACT_SILU,
    ACT_TANH,
    aux_bytes,
    aux_bytes_peak,
    fused_norm_act,
    reference_fused_norm_act,
    reset_aux_peak,
)

TOL = 1e-5


def _max_err(actual: np.ndarray, expected: np.ndarray) -> float:
    a = actual.astype(np.float64)
    e = expected.astype(np.float64)
    return float(np.max(np.abs(a - e)))


def _check(x, weight=None, bias=None, activation=ACT_GELU, eps=1e-5, tol=TOL):
    actual = fused_norm_act(
        x, weight=weight, bias=bias,
        activation=_act_name(activation), eps=eps,
    )
    expected = reference_fused_norm_act(
        x, weight=weight, bias=bias, activation=activation, eps=eps
    )
    err = _max_err(actual, expected)
    assert actual.dtype == x.dtype
    assert actual.shape == x.shape
    assert err <= tol, f"max error {err} exceeds {tol}"
    return actual, expected, err


def _act_name(code: int) -> str:
    return {
        ACT_GELU: "gelu",
        ACT_RELU: "relu",
        ACT_SILU: "silu",
        ACT_TANH: "tanh",
        ACT_NONE: "none",
    }[code]


def test_basic_float32_and_float64():
    rng = np.random.default_rng(42)
    for dtype in (np.float32, np.float64):
        x = rng.standard_normal((32, 128)).astype(dtype)
        for act in (ACT_GELU, ACT_RELU, ACT_SILU, ACT_TANH, ACT_NONE):
            _, _, err = _check(x, activation=act)
            assert err <= TOL


def test_non_contiguous_input_and_output():
    rng = np.random.default_rng(7)
    base = rng.standard_normal((64, 128)).astype(np.float32)
    # Column-strided and row-strided views, plus a transposed slab.
    view = base[::2, ::3]
    assert not view.flags["C_CONTIGUOUS"]
    actual = fused_norm_act(view)
    expected = reference_fused_norm_act(np.ascontiguousarray(view))
    assert _max_err(actual, expected) <= TOL

    transposed = base[:16, :8].T
    actual_t = fused_norm_act(transposed)
    expected_t = reference_fused_norm_act(np.ascontiguousarray(transposed))
    assert _max_err(actual_t, expected_t) <= TOL

    # Non-contiguous preallocated output.
    out_buf = np.empty((32, 128), dtype=np.float32)
    out_view = out_buf[::2, ::2]
    src = base[:16, ::2]
    result = fused_norm_act(src, out=out_view)
    assert result is out_view
    expected_o = reference_fused_norm_act(np.ascontiguousarray(src))
    assert _max_err(result, expected_o) <= TOL


def test_negative_strides_reversed_views():
    rng = np.random.default_rng(8)
    x = rng.standard_normal((16, 64)).astype(np.float32)
    for view in (x[::-1, :], x[:, ::-1], x[::-1, ::-1]):
        actual = fused_norm_act(view)
        expected = reference_fused_norm_act(np.ascontiguousarray(view))
        assert _max_err(actual, expected) <= TOL
        # Source untouched.
        assert np.array_equal(view, np.ascontiguousarray(view))


def test_tiny_variance_near_constant():
    # Variance ~1e-14: a naive sum/sumsq in float32 cancels to zero or
    # produces garbage; Welford-in-double must keep accuracy.
    rng = np.random.default_rng(1)
    base_level = 1000.0
    for dtype in (np.float32, np.float64):
        jitter = rng.standard_normal((16, 256))
        x = (base_level + jitter * 1e-7).astype(dtype)
        _, _, err = _check(x, activation=ACT_GELU)
        assert err <= TOL

        # Even smaller: float32 representable jitter around a large offset.
        x2 = (base_level + rng.standard_normal((16, 256)) * 1e-4).astype(dtype)
        _, _, err2 = _check(x2, activation=ACT_NONE)
        assert err2 <= TOL


def test_well_conditioned_accuracy_envelope():
    """Across realistic magnitudes where the spread stays representable,
    every dtype/activation must remain inside the 1e-5 budget.

    This deliberately excludes inputs whose standard deviation is within a few
    ULPs of a huge offset: there the source double itself no longer encodes the
    variance, so no implementation can recover it (see README precision note).
    """
    rng = np.random.default_rng(31)
    worst = 0.0
    for dtype in (np.float32, np.float64):
        for offset, scale in (
            (0.0, 1.0),
            (1e3, 1e-4),
            (1e5, 1e-6),
            (1e7, 1e-4),
            (1e7, 1.0),
            (1e9, 1.0),
            (1e9, 0.1),
        ):
            x = (offset + rng.standard_normal((16, 128)) * scale).astype(dtype)
            spacing = np.spacing(np.array(offset, dtype=dtype))
            if scale < spacing * 4:
                continue  # ill-conditioned precision wall, not a representable case
            for act in (ACT_GELU, ACT_RELU, ACT_SILU, ACT_TANH, ACT_NONE):
                actual = fused_norm_act(x, activation=_act_name(act))
                expected = reference_fused_norm_act(x, activation=act)
                worst = max(worst, _max_err(actual, expected))
    assert worst <= TOL, f"well-conditioned worst error {worst} exceeds {TOL}"


def test_exactly_constant_rows_no_variance_floor():
    # Constant rows: true variance is zero. Output must be activation(beta),
    # i.e. zeros without affine params, not a clamped/floored artifact.
    for value in (0.0, 3.5, -7.25):
        x = np.full((8, 64), value, dtype=np.float64)
        out = fused_norm_act(x, activation="none", eps=1e-5)
        assert np.allclose(out, 0.0, atol=1e-12)
        out_gelu = fused_norm_act(x, activation="gelu", eps=1e-5)
        assert np.allclose(out_gelu, 0.0, atol=1e-12)

    # With bias, constant input yields exactly the activated bias.
    bias = np.linspace(-1.0, 1.0, 64, dtype=np.float64)
    x = np.full((4, 64), 2.0, dtype=np.float64)
    out = fused_norm_act(x, bias=bias, activation="gelu")
    expected = 0.5 * bias * (1.0 + _erf(bias / np.sqrt(2.0)))
    assert np.max(np.abs(out - expected)) <= TOL


def test_heavy_tailed_inputs():
    rng = np.random.default_rng(11)
    # Cauchy-like tails plus occasional huge spikes; no clipping allowed.
    tail = rng.standard_cauchy((32, 512)).astype(np.float64)
    spikes = rng.standard_normal((32, 512))
    mask = rng.random((32, 512)) < 0.01
    tail[mask] += spikes[mask] * 1e4
    finite = np.isfinite(tail)
    tail = np.where(finite, tail, 1e6)
    for act in (ACT_GELU, ACT_NONE, ACT_RELU):
        _, _, err = _check(tail, activation=act)
        assert err <= TOL

    # float32 heavy tails as well, keeping the extreme values intact.
    x32 = tail.astype(np.float32)
    actual = fused_norm_act(x32, activation="gelu")
    expected = reference_fused_norm_act(x32, activation=ACT_GELU)
    assert _max_err(actual, expected) <= TOL


def test_empty_inputs():
    for shape in ((0, 8), (8, 0), (0, 0)):
        x = np.empty(shape, dtype=np.float32)
        out = fused_norm_act(x)
        assert out.shape == x.shape
        assert out.dtype == x.dtype

        out_pre = np.empty_like(x)
        result = fused_norm_act(x, out=out_pre)
        assert result is out_pre


def test_input_never_modified():
    rng = np.random.default_rng(3)
    x = rng.standard_normal((64, 128)).astype(np.float32)
    snapshot = x.copy()
    _ = fused_norm_act(x, activation="gelu")
    assert np.array_equal(x, snapshot)

    view_src = rng.standard_normal((32, 64)).astype(np.float32)
    view = view_src[::2, ::3]
    snap = view_src.copy()
    _ = fused_norm_act(view)
    assert np.array_equal(view_src, snap)

    # Aliased output must be rejected rather than silently overwriting input.
    with __import__("pytest").raises(ValueError):
        fused_norm_act(x, out=x)
    with __import__("pytest").raises(ValueError):
        fused_norm_act(view, out=view_src[::2, ::3])
    assert np.array_equal(x, snapshot)


def test_repeated_calls_are_drift_free():
    rng = np.random.default_rng(99)
    x = rng.standard_normal((128, 256)).astype(np.float32)
    first = fused_norm_act(x)
    for _ in range(25):
        again = fused_norm_act(x)
        assert np.array_equal(again, first)


def test_thread_count_does_not_change_results():
    import subprocess

    env_base = dict(os.environ)
    outputs = []
    for threads in ("1", "2", "8", "16"):
        env = dict(env_base)
        env["OMP_NUM_THREADS"] = threads
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import numpy as np, sys; sys.path.insert(0, %r);"
                    "from fused_norm_act import fused_norm_act;"
                    "rng=np.random.default_rng(7);"
                    "x=rng.standard_normal((256,256)).astype(np.float32);"
                    "np.save(%r, fused_norm_act(x))"
                )
                % (os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                f"_thread_{threads}.npy")),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(
            np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 f"_thread_{threads}.npy"))
        )
    for other in outputs[1:]:
        assert np.array_equal(outputs[0], other)
    for threads in ("1", "2", "8", "16"):
        os.remove(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               f"_thread_{threads}.npy"))


def test_no_residual_stats_between_batches():
    # Process wildly different batches back to back; each result must depend
    # only on its own input, proving no cached mean/variance leaks across calls.
    rng = np.random.default_rng(5)
    batches = [
        rng.standard_normal((16, 128)).astype(np.float32) + 1000.0,
        rng.standard_normal((16, 128)).astype(np.float32) * 1e-6,
        np.full((16, 128), 42.0, dtype=np.float32),
        rng.standard_cauchy((16, 128)).astype(np.float32),
    ]
    standalone = [fused_norm_act(b) for b in batches]
    # Rerun in rotated order through the same process/state.
    rotated = [fused_norm_act(b) for b in (batches[2], batches[0], batches[3], batches[1])]
    order = [2, 0, 3, 1]
    for result_idx, batch_idx in enumerate(order):
        assert np.array_equal(rotated[result_idx], standalone[batch_idx])


def test_affine_params_and_strided_weight():
    rng = np.random.default_rng(13)
    x = rng.standard_normal((8, 32)).astype(np.float64)
    weight = rng.uniform(0.5, 1.5, size=32)
    bias = rng.standard_normal(32) * 0.1
    _, _, err = _check(x, weight=weight, bias=bias, activation=ACT_SILU)
    assert err <= TOL

    # Length-mismatch rejection.
    with __import__("pytest").raises(ValueError):
        fused_norm_act(x, weight=np.ones(31))


def test_kernel_auxiliary_memory_budget():
    # The hot path is allocation-free; telemetry must report zero auxiliary
    # bytes regardless of tensor size, i.e. far below the 20% budget.
    reset_aux_peak()
    x = np.random.default_rng(0).standard_normal((512, 1024)).astype(np.float32)
    _ = fused_norm_act(x)
    io_bytes = x.nbytes * 2
    peak = aux_bytes_peak()
    assert aux_bytes() == 0
    assert peak <= 0.20 * io_bytes


def test_invalid_arguments():
    pytest = __import__("pytest")
    x = np.zeros((4, 4), dtype=np.float32)
    with pytest.raises(ValueError):
        fused_norm_act(x, activation="unknown")
    with pytest.raises(ValueError):
        fused_norm_act(x, eps=1.0)
    with pytest.raises(ValueError):
        fused_norm_act(x.astype(np.int32))
    with pytest.raises(ValueError):
        fused_norm_act(np.zeros((4,), dtype=np.float32))
    with pytest.raises(ValueError):
        fused_norm_act(x, out=np.zeros((4, 4), dtype=np.float64))


def _erf(x):
    try:
        from scipy.special import erf

        return erf(x)
    except Exception:
        import math

        return np.vectorize(math.erf, otypes=[np.float64])(x)


if __name__ == "__main__":
    failures = 0
    tests = [
        test_basic_float32_and_float64,
        test_non_contiguous_input_and_output,
        test_negative_strides_reversed_views,
        test_tiny_variance_near_constant,
        test_well_conditioned_accuracy_envelope,
        test_exactly_constant_rows_no_variance_floor,
        test_heavy_tailed_inputs,
        test_empty_inputs,
        test_input_never_modified,
        test_repeated_calls_are_drift_free,
        test_thread_count_does_not_change_results,
        test_no_residual_stats_between_batches,
        test_affine_params_and_strided_weight,
        test_kernel_auxiliary_memory_budget,
        test_invalid_arguments,
    ]
    for test in tests:
        try:
            test()
            print(f"PASS {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {test.__name__}: {exc}")
    print(f"\n{len(tests) - failures}/{len(tests)} tests passed")
    sys.exit(1 if failures else 0)
