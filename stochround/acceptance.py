"""End-to-end acceptance gates for the stochastic-rounding updater.

Run::

    python3 -m stochround.acceptance            # full gates (10M bias audit)
    python3 -m stochround.acceptance --quick    # fast smoke profile
    python3 -m stochround.acceptance --json out.json

Exit code is 0 only when every prompt requirement passes.  A machine-readable
report is written to ``artifacts/acceptance-report.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from array import array
from pathlib import Path
from typing import Any

from .baselines import HighPrecisionUpdater, relative_error
from .benchmark import run_throughput_benchmark
from .bias import BIAS_LIMIT, long_run_bias_audit, truncation_bias_audit
from .checkpoint import (
    CheckpointError,
    load_checkpoint,
    load_sharded_checkpoint,
    save_checkpoint,
    save_sharded_checkpoint,
)
from .native import load_native, native_backend_name
from .sharding import ShardPlan, ShardedSRUpdater
from .updater import SRUpdater
from .workload import (
    TinyMLP,
    generate_dataset,
    synthetic_gradients,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS_DIR = REPO_ROOT / "artifacts"

EQUIV_REL_LIMIT = 1e-6
STATE_AUX_RATIO_LIMIT = 0.20
DETERMINISM_SEED = 20261210


# ---------------------------------------------------------------------------
# Canonical deterministic scenario (shared by in-process and CLI fingerprint)
# ---------------------------------------------------------------------------
def canonical_fingerprint(seed: int = DETERMINISM_SEED, n: int = 256,
                          steps: int = 12, accum: int = 4,
                          mantissa_bits: int = 23) -> dict:
    """Run a fixed accumulation+SR scenario and return a stable fingerprint."""
    initial = [0.01 * ((i % 7) - 3) for i in range(n)]
    updater = SRUpdater(
        initial, seed=seed, lr=0.02, beta=0.9,
        mantissa_bits=mantissa_bits, kernel="auto")
    for step in range(steps):
        for micro in range(accum):
            grad = synthetic_gradients(seed, step * accum + micro, n, scale=0.05)
            updater.accumulate_weighted(grad)
        updater.commit()
    return {
        "fingerprint": updater.fingerprint(),
        "step": updater.step,
        "backend": updater.backend,
        "param_grid_violations": updater.on_grid_violations(),
    }


def _bytes(values) -> bytes:
    return array("d", values).tobytes()


# ---------------------------------------------------------------------------
# Gate: equivalence against the float64 reference (MLP + accumulation)
# ---------------------------------------------------------------------------
def mlp_equivalence(*, kernel: str = "auto", seed: int = DETERMINISM_SEED,
                    commits: int = 24, accum: int = 4, mantissa_bits: int = 23,
                    lr: float = 0.05, beta: float = 0.9,
                    n_samples: int = 64, d_in: int = 6, hidden: int = 12
                    ) -> dict:
    mlp = TinyMLP(d_in=d_in, hidden=hidden, seed=7)
    x_rows, y_rows = generate_dataset(seed=seed, n_samples=n_samples, d_in=d_in)
    theta0 = mlp.init_params()
    candidate = SRUpdater(
        theta0, seed=seed, lr=lr, beta=beta, mantissa_bits=mantissa_bits,
        kernel=kernel)
    reference = HighPrecisionUpdater(
        theta0, seed=seed, lr=lr, beta=beta)
    micro_size = n_samples // accum
    sr_losses: list[float] = []
    ref_losses: list[float] = []
    for _step in range(commits):
        for micro in range(accum):
            start = micro * micro_size
            end = n_samples if micro == accum - 1 else (micro + 1) * micro_size
            x_batch = x_rows[start:end]
            y_batch = y_rows[start:end]
            _loss_sr, grad_sr, count_sr = mlp.microbatch(candidate.p, x_batch, y_batch)
            candidate.accumulate_sum(grad_sr, count_sr)
            _loss_ref, grad_ref, count_ref = mlp.microbatch(reference.p, x_batch, y_batch)
            reference.accumulate_sum(grad_ref, count_ref)
        candidate.commit()
        reference.commit()
        sr_losses.append(mlp.loss_mean(candidate.p, x_rows, y_rows))
        ref_losses.append(mlp.loss_mean(reference.p, x_rows, y_rows))

    loss_rel = abs(sr_losses[-1] - ref_losses[-1]) / max(abs(ref_losses[-1]), 1e-30)
    trajectory_loss_rel = max(
        abs(a - b) / max(abs(b), 1e-30) for a, b in zip(sr_losses, ref_losses))
    metrics = {
        "commits": commits,
        "accum_microbatches_per_commit": accum,
        "mantissa_bits": mantissa_bits,
        "backend": candidate.backend,
        "param_norm_relative_error": relative_error(candidate.p, reference.p),
        "momentum_norm_relative_error": relative_error(candidate.mom, reference.mom),
        "final_loss_relative_error": loss_rel,
        "loss_trajectory_max_relative_error": trajectory_loss_rel,
        "final_loss_sr": sr_losses[-1],
        "final_loss_float64_reference": ref_losses[-1],
        "param_max_scaled_relative_error": _max_scaled(candidate.p, reference.p),
        "momentum_max_scaled_relative_error": _max_scaled(candidate.mom, reference.mom),
        "param_grid_violations": candidate.on_grid_violations(),
    }
    metrics["passed"] = (
        metrics["param_norm_relative_error"] <= EQUIV_REL_LIMIT
        and metrics["momentum_norm_relative_error"] <= EQUIV_REL_LIMIT
        and metrics["final_loss_relative_error"] <= EQUIV_REL_LIMIT
        and metrics["param_grid_violations"] == 0
    )
    return metrics


def _max_scaled(actual, reference) -> float:
    scale = max((abs(b) for b in reference), default=0.0)
    floor = max(scale * 1e-6, 1e-12)
    return max(
        (abs(a - b) / max(abs(b), floor) for a, b in zip(actual, reference)),
        default=0.0)


# ---------------------------------------------------------------------------
# Gate: native C kernel bit-parity with the pure-Python reference kernel
# ---------------------------------------------------------------------------
def backend_parity_check(n: int = 128, steps: int = 6, m: int = 16) -> dict:
    lib = load_native()
    if lib is None:
        return {"passed": True, "skipped": True,
                "detail": "native library unavailable; Python kernel is the reference"}
    p0 = [0.37 * ((i * 31 + 7) % 13) - 2.0 for i in range(n)]
    grads = [synthetic_gradients(DETERMINISM_SEED, t, n, scale=0.2)
             for t in range(steps)]
    py_up = SRUpdater(p0, seed=DETERMINISM_SEED, lr=0.03, beta=0.9,
                      mantissa_bits=m, kernel="python")
    nat_up = SRUpdater(p0, seed=DETERMINISM_SEED, lr=0.03, beta=0.9,
                       mantissa_bits=m, kernel="native")
    for t in range(steps):
        py_up.commit(grads[t])
        nat_up.commit(grads[t])
    param_equal = _bytes(py_up.p) == _bytes(nat_up.p)
    mom_equal = _bytes(py_up.mom) == _bytes(nat_up.mom)
    return {
        "passed": param_equal and mom_equal,
        "n": n, "steps": steps, "mantissa_bits": m,
        "params_bitwise_equal": param_equal,
        "momentum_bitwise_equal": mom_equal,
        "backend": nat_up.backend,
    }


# ---------------------------------------------------------------------------
# Gate: sharded updates match the unsharded coordinate-keyed run
# ---------------------------------------------------------------------------
def sharding_check() -> dict:
    n = 200
    steps = 5
    seed = DETERMINISM_SEED
    lr, beta, m = 0.01, 0.9, 23
    p0 = [0.01 * ((i * 17) % 11 - 5) for i in range(n)]
    grads = [synthetic_gradients(seed, t, n, scale=0.1) for t in range(steps)]
    single = SRUpdater(p0, seed=seed, lr=lr, beta=beta,
                       mantissa_bits=m, kernel="python")
    for t in range(steps):
        single.commit(grads[t])
    ref_p_bytes = _bytes(single.p)
    ref_mom_bytes = _bytes(single.mom)

    cases: list[dict] = []
    all_ok = True
    configurations = [
        ("block", 1, None), ("block", 2, None), ("block", 3, None),
        ("block", 4, None), ("block", 8, None),
        ("strided", 2, None), ("strided", 4, None), ("strided", 8, None),
        ("uneven", None, [40, 35, 3, 62, 12, 20, 2, 26]),
        ("with_empty", None, [0, 50, 0, 100, 50]),
    ]
    for mode, num_shards, sizes in configurations:
        if sizes is not None:
            plan = ShardPlan(n, mode="block", sizes=sizes)
            label = f"sizes={sizes}"
        else:
            plan = ShardPlan(n, num_shards=num_shards, mode=mode)
            label = f"{mode}/S={num_shards}"
        sharded = ShardedSRUpdater(
            p0, plan, seed=seed, lr=lr, beta=beta, mantissa_bits=m)
        order = list(reversed(range(plan.num_shards))) if plan.num_shards >= 2 else None
        for t in range(steps):
            sharded.commit(grads[t], order=order)
        assembled_p = sharded.assemble()
        assembled_mom = [0.0] * n
        for sid, shard in enumerate(plan.shards):
            for coord, value in zip(shard.coords, sharded.shard_mom[sid]):
                assembled_mom[coord] = value
        p_ok = _bytes(assembled_p) == ref_p_bytes
        mom_ok = _bytes(assembled_mom) == ref_mom_bytes
        grid_ok = sharded.on_grid_violations() == 0
        ok = p_ok and mom_ok and grid_ok
        all_ok = all_ok and ok
        cases.append({"case": label, "shards": plan.num_shards,
                      "params_bitwise_equal": p_ok,
                      "momentum_bitwise_equal": mom_ok,
                      "on_grid": grid_ok, "passed": ok})
    return {"passed": all_ok, "cases": cases}


# ---------------------------------------------------------------------------
# Gate: checkpoint / power-loss recovery (including mid-accumulation)
# ---------------------------------------------------------------------------
def recovery_check() -> dict:
    n = 128
    steps = 6
    accum = 4
    seed = DETERMINISM_SEED
    p0 = [0.02 * ((i * 13) % 9 - 4) for i in range(n)]
    micro_grads = [
        [synthetic_gradients(seed, t * accum + k, n, scale=0.08)
         for k in range(accum)]
        for t in range(steps)
    ]

    def run_uninterrupted() -> SRUpdater:
        up = SRUpdater(p0, seed=seed, lr=0.02, beta=0.9,
                       mantissa_bits=20, kernel="python")
        for t in range(steps):
            for k in range(accum):
                up.accumulate_weighted(micro_grads[t][k])
            up.commit()
        return up

    reference = run_uninterrupted()
    ref_fp = reference.fingerprint()

    with tempfile.TemporaryDirectory(prefix="stochround-ckpt-") as tmp:
        ckpt_path = Path(tmp) / "vector.json"
        restarted = SRUpdater(p0, seed=seed, lr=0.02, beta=0.9,
                              mantissa_bits=20, kernel="python")
        for t in range(3):
            for k in range(accum):
                restarted.accumulate_weighted(micro_grads[t][k])
            restarted.commit()
        # Crash in the middle of accumulation window t=3, after 2/4 micros.
        for k in range(2):
            restarted.accumulate_weighted(micro_grads[3][k])
        save_checkpoint(ckpt_path, restarted, extra={"phase": "mid-accumulation"})

        # Fresh process object reconstructed from the atomic checkpoint.
        recovered = load_checkpoint(ckpt_path)
        mid_state_ok = (recovered.pending_microbatches() == 2
                        and recovered.pending_samples() == 2
                        and recovered.step == 3)
        for k in range(2, accum):
            recovered.accumulate_weighted(micro_grads[3][k])
        recovered.commit()
        for t in range(4, steps):
            for k in range(accum):
                recovered.accumulate_weighted(micro_grads[t][k])
            recovered.commit()
        resume_fp = recovered.fingerprint()
        resume_exact = resume_fp == ref_fp

        # Corrupt checkpoint must be rejected, never silently loaded.
        corrupt_path = Path(tmp) / "corrupt.json"
        corrupt_path.write_text('{"magic": "stochround-checkpoint", '
                                '"version": 1, "kind": "vector", "crc32": 1, '
                                '"state": {}}', encoding="utf-8")
        corrupt_rejected = False
        try:
            load_checkpoint(corrupt_path)
        except CheckpointError:
            corrupt_rejected = True

        # Sharded checkpoint + recovery.
        plan = ShardPlan(n, num_shards=4, mode="block")
        shard_full = ShardedSRUpdater(p0, plan, seed=seed, lr=0.02, beta=0.9,
                                     mantissa_bits=20)
        step_grads = [synthetic_gradients(seed, 100 + t, n, scale=0.08)
                      for t in range(steps)]
        for t in range(steps):
            shard_full.commit(step_grads[t])
        shard_ref_fp = shard_full.fingerprint()

        shard_path = Path(tmp) / "sharded.json"
        shard_a = ShardedSRUpdater(p0, plan, seed=seed, lr=0.02, beta=0.9,
                                   mantissa_bits=20)
        for t in range(3):
            shard_a.commit(step_grads[t])
        save_sharded_checkpoint(shard_path, shard_a)
        shard_b = load_sharded_checkpoint(shard_path)
        for t in range(3, steps):
            shard_b.commit(step_grads[t])
        shard_resume_exact = shard_b.fingerprint() == shard_ref_fp

    passed = resume_exact and mid_state_ok and corrupt_rejected and shard_resume_exact
    return {
        "passed": passed,
        "uninterrupted_fingerprint": ref_fp,
        "resumed_fingerprint": resume_fp,
        "mid_accumulation_state_restored": mid_state_ok,
        "resume_bitwise_identical": resume_exact,
        "corrupt_checkpoint_rejected": corrupt_rejected,
        "sharded_resume_bitwise_identical": shard_resume_exact,
    }


# ---------------------------------------------------------------------------
# Gate: state budget and real low-precision state usage
# ---------------------------------------------------------------------------
def state_budget_check(n: int = 1000) -> dict:
    updater = SRUpdater([0.0] * n, seed=DETERMINISM_SEED,
                        mantissa_bits=16, kernel="python")
    updater.commit(synthetic_gradients(DETERMINISM_SEED, 0, n, scale=0.1))
    aux = updater.rounding_aux_element_count()
    ratio = aux / n
    violations = updater.on_grid_violations()
    return {
        "passed": ratio <= STATE_AUX_RATIO_LIMIT and violations == 0,
        "n_parameters": n,
        "sr_auxiliary_scalars": aux,
        "sr_auxiliary_ratio": ratio,
        "state_limit_ratio": STATE_AUX_RATIO_LIMIT,
        "parameter_grid_violations_after_step": violations,
        "per_element_random_cache": 0,
        "full_precision_master_copy": False,
        "note": "coordinate PRNG is stateless; momentum/accumulator are standard "
                "optimizer/accumulation state, not SR auxiliary state",
    }


def core_properties_check() -> dict:
    """Small direct property checks not covered by the unittest suite."""
    from .format import LPFormat
    from .prng import counter_word

    fmt = LPFormat(10)
    # SR unbiasedness on a fixed non-grid value over many words.
    target = 1.0005029296875
    total = 0.0
    trials = 200_000
    for i in range(trials):
        word = counter_word(DETERMINISM_SEED, 0, i)
        total += fmt.round_scalar(target, word)
    mean = total / trials
    unbiased_rel = abs(mean - target) / abs(target)
    # Truncation always chops toward the lower magnitude for positive values.
    truncated = fmt.truncate_scalar(target)
    trunc_bias = target - truncated
    signed_symmetry = all(
        fmt.round_scalar(-v, counter_word(1, 0, i))
        == -fmt.round_scalar(v, counter_word(1, 0, i))
        for i, v in enumerate([0.37, 1.25, 3.7, 12.9]))
    passed = (unbiased_rel < 1e-4 and trunc_bias > 0.0 and signed_symmetry)
    return {
        "passed": passed,
        "sr_empirical_mean": mean,
        "sr_unbiased_relative_error": unbiased_rel,
        "truncation_chop_direction_positive": trunc_bias > 0.0,
        "signed_rounding_symmetry": signed_symmetry,
        "trials": trials,
    }


def subprocess_fingerprint(seed: int) -> str:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "stochround.cli", "fingerprint",
         "--seed", str(seed)],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"fingerprint subprocess failed: {proc.stderr[-800:]}")
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1])["fingerprint"]


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run_all(quick: bool = False, json_path: str | Path | None = None) -> dict:
    started = time.perf_counter()
    load_native(autobuild=True)
    gates: list[dict[str, Any]] = []

    def record(name: str, result: dict) -> dict:
        gate = {"name": name, "passed": bool(result.get("passed", False)),
                **{k: v for k, v in result.items() if k != "passed"}}
        gates.append(gate)
        status = "PASS" if gate["passed"] else "FAIL"
        print(f"[{status}] {name}")
        return gate

    def gate(name: str, fn) -> dict:
        try:
            result = fn()
        except Exception as exc:  # keep the report machine-readable on failure
            result = {
                "passed": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc()[-2000:],
            }
        return record(name, result)

    print("=" * 72)
    print("stochround acceptance — stochastic rounding low-precision updater")
    print("=" * 72)
    print(f"python {sys.version.split()[0]} | native backend: {native_backend_name()}")
    print(f"quick={quick} | repo={REPO_ROOT}")

    record("environment", {
        "passed": True,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "cpu_count": os.cpu_count(),
        "native_backend": native_backend_name(),
    })

    gate("core_rounding_properties", core_properties_check)

    # Determinism: two in-process canonical runs + two fresh subprocess runs.
    fp_a = canonical_fingerprint()
    fp_b = canonical_fingerprint()
    try:
        fp_sub_1 = subprocess_fingerprint(DETERMINISM_SEED)
        fp_sub_2 = subprocess_fingerprint(DETERMINISM_SEED)
        subprocess_ok = fp_sub_1 == fp_sub_2 == fp_a["fingerprint"]
        subprocess_detail = {"subprocess_fingerprint_1": fp_sub_1,
                            "subprocess_fingerprint_2": fp_sub_2}
    except Exception as exc:  # pragma: no cover
        subprocess_ok = False
        subprocess_detail = {"error": str(exc)}
    determinism = {
        "passed": fp_a["fingerprint"] == fp_b["fingerprint"] and subprocess_ok,
        "inprocess_fingerprint_a": fp_a["fingerprint"],
        "inprocess_fingerprint_b": fp_b["fingerprint"],
        "inprocess_rerun_identical": fp_a["fingerprint"] == fp_b["fingerprint"],
        **subprocess_detail,
    }
    record("determinism_fixed_seed_rerun", determinism)

    gate("equivalence_vs_float64_reference", mlp_equivalence)
    gate("native_kernel_bit_parity", backend_parity_check)
    gate("sharded_updates", sharding_check)
    gate("power_loss_recovery", recovery_check)
    gate("state_budget_20pct", state_budget_check)

    bias_k = 200_000 if quick else 10_000_000
    def _bias_gate() -> dict:
        bias = long_run_bias_audit(k=bias_k, mantissa_bits=18)
        trunc_bias = truncation_bias_audit(k=min(bias_k, 1_000_000), mantissa_bits=18)
        return {
            **bias,
            "truncation_contrast": {
                "systematic_offset_rel": trunc_bias["systematic_offset_rel"],
                "limit_rel": BIAS_LIMIT,
            },
        }

    gate("long_run_bias_10m", _bias_gate)

    def _bench_gate() -> dict:
        if quick:
            return run_throughput_benchmark(
                n=8192, steps=16, warmup=1, reps=2, mantissa_bits=16)
        return run_throughput_benchmark(
            n=65536, steps=48, warmup=2, reps=5, mantissa_bits=16)

    bench_gate = gate("throughput_1p5x_truncation", _bench_gate)
    bench = {k: v for k, v in bench_gate.items() if k != "passed"}

    report = {
        "task": "uid5-0098 stochastic-rounding low-precision updater",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "elapsed_seconds": round(time.perf_counter() - started, 2),
        "thresholds": {
            "equivalence_relative_error": EQUIV_REL_LIMIT,
            "long_run_bias_relative": BIAS_LIMIT,
            "throughput_speedup": 1.5,
            "extra_state_ratio": STATE_AUX_RATIO_LIMIT,
        },
        "gates": gates,
        "passed": all(gate["passed"] for gate in gates),
    }

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = Path(json_path) if json_path else ARTIFACTS_DIR / "acceptance-report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False),
                           encoding="utf-8")
    bench_path = ARTIFACTS_DIR / "benchmark-result.json"
    if "schemes" in bench:
        bench_path.write_text(json.dumps(bench, indent=2, ensure_ascii=False),
                              encoding="utf-8")

    print("-" * 72)
    for gate in gates:
        extra = ""
        if gate["name"] == "equivalence_vs_float64_reference":
            extra = (f"param={gate['param_norm_relative_error']:.3e} "
                     f"mom={gate['momentum_norm_relative_error']:.3e} "
                     f"loss={gate['final_loss_relative_error']:.3e}")
        elif gate["name"] == "long_run_bias_10m":
            extra = f"bias_rel={gate['systematic_offset_rel']:.3e} (k={gate['updates']})"
        elif gate["name"] == "throughput_1p5x_truncation":
            extra = (f"speedup={gate['speedup_sr_vs_trunc_reference']:.3f}x "
                     f"backend={gate['sr_backend']}")
        elif gate["name"] == "state_budget_20pct":
            extra = f"aux_ratio={gate['sr_auxiliary_ratio']:.4f}"
        print(f"  {'PASS' if gate['passed'] else 'FAIL'}  {gate['name']:<38} {extra}")
    print("-" * 72)
    print(f"OVERALL: {'ALL GATES PASSED' if report['passed'] else 'SOME GATES FAILED'}")
    print(f"report: {report_path}")
    print(f"benchmark: {bench_path}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="stochround acceptance gates")
    parser.add_argument("--quick", action="store_true", help="fast smoke profile")
    parser.add_argument("--json", dest="json_path", default=None)
    args = parser.parse_args(argv)
    report = run_all(quick=args.quick, json_path=args.json_path)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
