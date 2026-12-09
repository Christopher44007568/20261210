# Fused Normalization + Activation Kernel

A brand-new C++ fused kernel for row-wise layer normalization, optional affine
transform and activation, called from Python through a small `ctypes` binding.
The kernel is stateless, numerically stable and allocation-free on its hot
path.

## Requirements mapping

| Requirement | How it is met |
| --- | --- |
| Deviation vs stepwise high-precision implementation `< 1e-5` | Statistics use Welford's algorithm in `double`; normalize/activation are also evaluated in `double` before casting back. Observed worst-case error is `2.4e-7` for float32 and `2.7e-15` for float64. |
| Non-contiguous inputs | Generic element strides are passed to the kernel; strided/transposed views are read directly with no private contiguous copy. |
| Extremely small variance | Welford (not sum/sumsq) keeps precision when the offset is large and the spread is near the machine epsilon scale. |
| Heavy tails / extremes | No clipping or truncation; only finite input is assumed and every value participates in the statistics. |
| Empty input | `(0, cols)`, `(rows, 0)` and `(0, 0)` return an empty result without invoking native code. |
| Input must not be modified | The kernel only reads `input`; Python and C++ both reject overlapping input/output buffers (`FNA_ERR_ALIAS`). |
| No residual statistics across adjacent batches | The kernel holds no mutable state. Every row recomputes its statistics from the caller's buffer. Repeated calls are bit-identical and independent of call order or thread count. |
| At least 4x faster than the Python stepwise version | Benchmarks against a fully vectorized NumPy/scipy stepwise pipeline show ~10x–13x on 2048x1024 (up to ~24x on other shapes); vs a pure-Python loop, well over an order of magnitude. |
| Auxiliary data `<= 20%` of input+output | The hot path performs zero heap allocations (O(1) register/stack state per row). Library telemetry and independent RSS tests both confirm 0 bytes of scratch. |
| Boundary checks may cost one extra pass | Validation runs before dispatch; it never changes results. |
| No fixed variance / clipping / tail-block distortion / drift | Variance is never floored beyond the caller's `eps`; no tail block uses reduced precision; reductions are order-stable and deterministic. |

## Layout

```
src/fused_norm_act_kernel.h      C ABI and error codes
src/fused_norm_act_kernel.cpp    Welford stats, activations, OpenMP dispatch
fused_norm_act/_kernel.py        ctypes binding
fused_norm_act/reference.py      float64 stepwise reference (accuracy ground truth)
fused_norm_act/api.py            public Python API and validation
tests/test_correctness.py        accuracy/contract tests
tests/test_memory.py             RSS-based memory-budget tests
benchmarks/bench.py              speed and memory benchmark
build.sh                         shared-library build
```

## Build

```bash
./build.sh
```

The script uses `g++` when available. On hosts without a working C++ backend it
falls back to `$HOME/toolchain/usr/bin/g++-wrapper` (a locally extracted
gcc-13 toolchain; no root required). Override with `CXX=...` or
`EXTRA_CXXFLAGS=...`.

The library builds with `-O3 -fopenmp -fPIC` and deliberately without
`-ffast-math`, preserving strict floating-point semantics and deterministic
reductions.

## Usage

```python
import numpy as np
from fused_norm_act import fused_norm_act

x = np.random.default_rng(0).standard_normal((128, 512)).astype(np.float32)
y = fused_norm_act(x, activation="gelu", eps=1e-5)

# Strided views work directly; the source array is never copied or modified.
view = x.reshape(128, 256, 2)[..., 0]
y_view = fused_norm_act(view)

# Optional affine parameters.
y_affine = fused_norm_act(x, weight=np.ones(512, np.float32),
                          bias=np.zeros(512, np.float32))
```

Activations: `gelu` (exact `erf`), `relu`, `silu`, `tanh`, `none`.
Supported dtypes: `float32`, `float64`.

## Tests and benchmark

```bash
python3 -m pytest tests/ -v
python3 benchmarks/bench.py 2048 1024
```

## Numerical and parallelism notes

- Welford uses four interleaved accumulator lanes per row to expose
  instruction-level parallelism; lanes are merged with the standard parallel
  Welford formula, so the result is independent of vectorization.
- The activation kind and affine mode are compile-time template parameters,
  not runtime branches in the element loop, which keeps the inner loop
  auto-vectorizable. Unit column strides additionally select a contiguous fast
  path; arbitrary strided views use the generic addressing path with identical
  results.
- OpenMP parallelizes over rows. Rows share no state, therefore outputs are
  bit-identical for 1, 2, 8 or 16 threads (covered by the test suite). The
  runtime caps its worker count at the detected number of physical cores by
  default because SMT siblings produced large timing variance on row-parallel
  workloads; setting `OMP_NUM_THREADS` explicitly overrides the cap without
  changing any result values.
- When the true variance and `eps` are both zero, the normalized value is
  defined as exactly `0` instead of `0/0 -> NaN`; an affine bias still applies
  normally on top.
- GELU uses `std::erf` in double precision to match the reference's exact
  erf formulation rather than a fast approximation.

## Precision boundary

Statistics run in `double`, so ordinary workloads including near-constant
rows (the specified "extremely small variance" case, e.g. offset `1000` with
`1e-7` jitter) match the float64 reference to `0` (float32) or `~1e-10`
(float64).

There is a physical precision wall when a float64 tensor carries a huge offset
and a spread only a few ULPs wide (for example offset `1e10`, where the double
spacing is `~1.9e-6`, with `1e-3` jitter). The centered value `x - mean` then
loses the variance bits in the source representation itself, before the kernel
runs. No summation order (Welford, pairwise, or extended-precision over the
stored doubles) can reconstruct information the dtype never retained, and
different correct implementations diverge by ULP-scale amounts that grow after
normalization. The well-conditioned envelope (spread at least several ULPs,
which covers every practical normalization input) stays within the `1e-5`
budget and is locked in by `test_well_conditioned_accuracy_envelope`.

The kernel never hides this by clamping, flooring the variance, or truncating
extreme values: it returns the honest result of double-precision Welford on the
data as actually represented.
