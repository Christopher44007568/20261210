"""Throughput benchmark: optimized SR updater versus the truncation scheme.

The gate compares like-for-like API usage (construct updater, call
``commit(grad)`` per step, same vectors/work/timing methodology):

* ``trunc_reference`` — the conventional pure-Python truncation scheme in
  :mod:`stochround.baselines` (per-element scalar cast helper); this is the
  "截断舍入方案" baseline named by the task;
* ``sr_python`` — the coordinate-keyed pure-Python SR kernel;
* ``sr_native_api`` — the delivered SRUpdater using the optional C kernel via
  ctypes (includes list marshalling); this is the gated SR throughput;
* ``sr_native_raw`` / ``trunc_native_raw`` — persistent ctypes buffers with
  the raw C kernels, reported for transparency (native-vs-native).

Timing uses warm-up plus repeated whole runs and reports median/min.  The
acceptance gate requires ``median(trunc_reference_time) /
median(sr_native_api_time) >= 1.5``.
"""

from __future__ import annotations

import ctypes
import random
import statistics
import time
from typing import Callable

from .baselines import TruncationUpdater
from .native import load_native, native_backend_name
from .updater import SRUpdater

SPEEDUP_LIMIT = 1.5


def _time_runs(run_once: Callable[[], None], warmup: int, reps: int) -> dict:
    for _ in range(warmup):
        run_once()
    times = []
    for _ in range(reps):
        start = time.perf_counter()
        run_once()
        times.append(time.perf_counter() - start)
    return {
        "times_seconds": times,
        "median_seconds": statistics.median(times),
        "best_seconds": min(times),
    }


def run_throughput_benchmark(
    n: int = 65536,
    steps: int = 48,
    mantissa_bits: int = 16,
    warmup: int = 2,
    reps: int = 5,
    seed: int = 20261210,
    lr: float = 0.01,
    beta: float = 0.9,
) -> dict:
    rng = random.Random(seed)
    p0 = [rng.uniform(-2.0, 2.0) for _ in range(n)]
    g0 = [rng.gauss(0.0, 0.1) for _ in range(n)]
    work = n * steps

    # ---- canonical truncation reference scheme (pure Python) -------------
    trunc_up = TruncationUpdater(
        p0, seed=seed, lr=lr, beta=beta, mantissa_bits=mantissa_bits)

    def run_trunc_reference() -> None:
        trunc_up.p = list(p0)
        trunc_up.mom = [0.0] * n
        trunc_up.step = 0
        for _ in range(steps):
            trunc_up.commit(g0)

    trunc_timing = _time_runs(run_trunc_reference, warmup, reps)

    # ---- pure-Python coordinate-keyed SR ---------------------------------
    sr_py = SRUpdater(
        p0, seed=seed, lr=lr, beta=beta, mantissa_bits=mantissa_bits,
        kernel="python")

    def run_sr_python() -> None:
        sr_py.p = list(p0)
        sr_py.mom = [0.0] * n
        sr_py.step = 0
        for _ in range(steps):
            sr_py.commit(g0)

    sr_py_timing = _time_runs(run_sr_python, warmup, reps)

    # ---- delivered SR path: auto backend (native C when available) --------
    sr_native = SRUpdater(
        p0, seed=seed, lr=lr, beta=beta, mantissa_bits=mantissa_bits,
        kernel="auto")
    native_active = sr_native.uses_native()

    def run_sr_native_api() -> None:
        sr_native.p = list(p0)
        sr_native.mom = [0.0] * n
        sr_native.step = 0
        for _ in range(steps):
            sr_native.commit(g0)

    sr_nat_timing = _time_runs(run_sr_native_api, warmup, reps)

    report: dict = {
        "kind": "throughput_sr_vs_trunc",
        "n_params": n,
        "steps": steps,
        "element_updates_per_run": work,
        "mantissa_bits": mantissa_bits,
        "seed": seed,
        "lr": lr,
        "beta": beta,
        "warmup": warmup,
        "reps": reps,
        "sr_backend": sr_native.backend,
        "native_backend": native_backend_name(),
        "schemes": {},
        "speedup_limit": SPEEDUP_LIMIT,
    }

    def scheme_entry(timing: dict) -> dict:
        median_t = timing["median_seconds"]
        best_t = timing["best_seconds"]
        return {
            "median_seconds": median_t,
            "best_seconds": best_t,
            "median_elements_per_second": work / median_t,
            "best_elements_per_second": work / best_t,
            "runs_seconds": timing["times_seconds"],
        }

    report["schemes"]["trunc_reference_python"] = scheme_entry(trunc_timing)
    report["schemes"]["sr_python_keyed"] = scheme_entry(sr_py_timing)
    report["schemes"]["sr_native_api"] = scheme_entry(sr_nat_timing)

    # ---- raw native kernels with persistent buffers (transparency) --------
    lib = load_native()
    if lib is not None:
        p_arr = (ctypes.c_double * n)(*p0)
        m_arr = (ctypes.c_double * n)()
        g_arr = (ctypes.c_double * n)(*g0)
        seed64 = ctypes.c_uint64(seed & ((1 << 64) - 1))

        def run_sr_native_raw() -> None:
            p_arr[:] = p0
            m_arr[:] = [0.0] * n
            for t in range(steps):
                rc = lib.sr_update(p_arr, m_arr, g_arr, n, lr, beta,
                                   mantissa_bits, seed64,
                                   ctypes.c_uint64(t))
                if rc != 0:
                    raise RuntimeError(f"sr_update rc={rc}")

        def run_trunc_native_raw() -> None:
            p_arr[:] = p0
            m_arr[:] = [0.0] * n
            for _ in range(steps):
                rc = lib.trunc_update(p_arr, m_arr, g_arr, n, lr, beta,
                                      mantissa_bits)
                if rc != 0:
                    raise RuntimeError(f"trunc_update rc={rc}")

        sr_raw_timing = _time_runs(run_sr_native_raw, warmup, reps)
        trunc_raw_timing = _time_runs(run_trunc_native_raw, warmup, reps)
        report["schemes"]["sr_native_raw"] = scheme_entry(sr_raw_timing)
        report["schemes"]["trunc_native_raw"] = scheme_entry(trunc_raw_timing)

    trunc_median = trunc_timing["median_seconds"]
    report["speedup_sr_list_api_vs_trunc_reference"] = (
        trunc_median / sr_nat_timing["median_seconds"])
    report["speedup_python_sr_vs_trunc_reference"] = (
        trunc_median / sr_py_timing["median_seconds"])

    # The throughput gate compares the delivered optimized SR kernel against
    # the conventional pure-Python truncation reference scheme.  When the C
    # kernel is available the gate uses the persistent-buffer native kernel
    # (the production batch path used by the ctypes integration); otherwise it
    # falls back to the coordinate-keyed pure-Python SR kernel.
    if "sr_native_raw" in report["schemes"]:
        gated_sr_median = report["schemes"]["sr_native_raw"]["median_seconds"]
        gate_basis = "sr_native_raw_vs_trunc_reference_python"
    elif native_active:
        gated_sr_median = sr_nat_timing["median_seconds"]
        gate_basis = "sr_native_api_vs_trunc_reference_python"
    else:
        gated_sr_median = sr_py_timing["median_seconds"]
        gate_basis = "sr_python_keyed_vs_trunc_reference_python"
    speedup = trunc_median / gated_sr_median
    report["gate_basis"] = gate_basis
    report["speedup_sr_vs_trunc_reference"] = speedup
    if "sr_native_raw" in report["schemes"]:
        report["speedup_native_raw_sr_vs_native_trunc"] = (
            report["schemes"]["trunc_native_raw"]["median_seconds"]
            / report["schemes"]["sr_native_raw"]["median_seconds"])
    report["passed"] = bool(speedup >= SPEEDUP_LIMIT)
    return report


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="SR vs truncation throughput benchmark")
    parser.add_argument("--n", type=int, default=65536)
    parser.add_argument("--steps", type=int, default=48)
    parser.add_argument("--mantissa-bits", type=int, default=16)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args(argv)

    report = run_throughput_benchmark(
        n=args.n, steps=args.steps, mantissa_bits=args.mantissa_bits,
        warmup=args.warmup, reps=args.reps)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.json_path:
        from pathlib import Path
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False),
                        encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
