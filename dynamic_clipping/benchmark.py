"""Single-machine benchmark and validation harness.

Runs the reference and the optimized clipper over the same workload and
checks, per step:

- per-step parameter deviation <= 1e-6 (relative);
- effective-element counts identical between both clippers;
- clip scale recomputed fresh from the current step's statistics
  (independently audited -- stale scales are caught);
- every shard (including empty and zero-norm ones) participated in every
  collective;
- scales on normal steps are bit-identical to a counterfactual run without
  the outlier burst (one anomaly must not permanently shrink normal
  elements).

Aggregate checks:

- communication reduced by at least 40%;
- optimized step time at most 1.2x the reference;
- if the parameter trajectories diverge at any step, the network savings
  are declared VOID and the benchmark fails.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from typing import Dict, List, Optional

from .communicator import SimulatedCommunicator
from .core import DynamicThreshold, StepResult, compute_scale
from .optimized import OptimizedClipper
from .reference import ReferenceClipper
from .workload import make_counterfactual, make_workload

TOLERANCE = 1e-6
MIN_COMM_REDUCTION = 0.40
MAX_TIME_RATIO = 1.2
LEARNING_RATE = 1e-3


def _init_params(workload, seed: int = 7) -> List[List[float]]:
    rng = random.Random(seed)
    return [[rng.uniform(-1.0, 1.0) for _ in shard] for shard in workload[0]]


def run_clipper(clipper_cls, workload, params, window: int, gamma: float):
    comm = SimulatedCommunicator(num_shards=len(workload[0]))
    clipper = clipper_cls(comm, window=window, gamma=gamma)
    params = [list(p) for p in params]
    results: List[StepResult] = []
    start = time.perf_counter()
    for shards in workload:
        res = clipper.step(shards)
        for p_shard, g_shard in zip(params, res.clipped):
            for i in range(len(p_shard)):
                p_shard[i] -= LEARNING_RATE * g_shard[i]
        results.append(res)
    elapsed = time.perf_counter() - start
    return params, results, comm, elapsed


def _relative_deviation(a: List[List[float]], b: List[List[float]]) -> float:
    num = 0.0
    den = 1.0
    for pa, pb in zip(a, b):
        for xa, xb in zip(pa, pb):
            num = max(num, abs(xa - xb))
            den = max(den, abs(xb))
    return num / den


def evaluate(steps: int = 120, num_shards: int = 8, shard_elements: int = 4000,
             window: int = 64, gamma: float = 1.5, seed: int = 20261210,
             burst_steps: range = range(40, 45), repeats: int = 3) -> Dict:
    workload = make_workload(steps=steps, num_shards=num_shards,
                             shard_elements=shard_elements, seed=seed)
    counterfactual = make_counterfactual(steps=steps, num_shards=num_shards,
                                         shard_elements=shard_elements,
                                         seed=seed)
    init_params = _init_params(workload)

    _, ref_results, ref_comm, _ = run_clipper(
        ReferenceClipper, workload, init_params, window, gamma)
    _, opt_results, opt_comm, _ = run_clipper(
        OptimizedClipper, workload, init_params, window, gamma)
    _, cf_results, _, _ = run_clipper(
        OptimizedClipper, counterfactual, init_params, window, gamma)

    # Timing: best-of-repeats for both implementations.
    ref_time = min(
        run_clipper(ReferenceClipper, workload, init_params, window, gamma)[3]
        for _ in range(repeats))
    opt_time = min(
        run_clipper(OptimizedClipper, workload, init_params, window, gamma)[3]
        for _ in range(repeats))

    max_deviation = 0.0
    trajectory_ok = True
    counts_ok = True
    fresh_scale_ok = True
    participation_ok = True
    recovery_ok = True

    audit_ref = DynamicThreshold(window=window, gamma=gamma)
    audit_opt = DynamicThreshold(window=window, gamma=gamma)
    opt_params_live = [list(p) for p in init_params]
    ref_params_live = [list(p) for p in init_params]

    for t, (r_ref, r_opt, r_cf) in enumerate(
            zip(ref_results, opt_results, cf_results)):
        for p_shard, g_shard in zip(ref_params_live, r_ref.clipped):
            for i in range(len(p_shard)):
                p_shard[i] -= LEARNING_RATE * g_shard[i]
        for p_shard, g_shard in zip(opt_params_live, r_opt.clipped):
            for i in range(len(p_shard)):
                p_shard[i] -= LEARNING_RATE * g_shard[i]

        dev = _relative_deviation(opt_params_live, ref_params_live)
        max_deviation = max(max_deviation, dev)
        if dev > TOLERANCE:
            trajectory_ok = False

        if r_ref.count != r_opt.count:
            counts_ok = False

        # Independent recomputation of the scale from the reported norm:
        # catches any reuse of a stale scale.
        expected_ref = compute_scale(r_ref.norm, audit_ref.threshold())
        expected_opt = compute_scale(r_opt.norm, audit_opt.threshold())
        audit_ref.observe(r_ref.norm)
        audit_opt.observe(r_opt.norm)
        if r_ref.scale != expected_ref or r_opt.scale != expected_opt:
            fresh_scale_ok = False

        # Normal steps must be unaffected by the burst, permanently.
        if t not in burst_steps and r_opt.scale != r_cf.scale:
            recovery_ok = False

    all_shard_ids = tuple(range(num_shards))
    for comm in (ref_comm, opt_comm):
        if len(comm.participation) != steps:
            participation_ok = False
        for _, _, ids in comm.participation:
            if ids != all_shard_ids:
                participation_ok = False

    comm_reduction = 1.0 - opt_comm.bytes_transferred / max(
        1, ref_comm.bytes_transferred)
    comm_ok = comm_reduction >= MIN_COMM_REDUCTION
    time_ratio = opt_time / ref_time if ref_time > 0 else 1.0
    time_ok = time_ratio <= MAX_TIME_RATIO

    # Diverged trajectories void the network savings.
    savings_void = not trajectory_ok
    effective_reduction = 0.0 if savings_void else comm_reduction

    passed = all([trajectory_ok, counts_ok, fresh_scale_ok, participation_ok,
                  recovery_ok, comm_ok, time_ok])

    return {
        "passed": passed,
        "steps": steps,
        "shards": num_shards,
        "elements_per_shard": shard_elements,
        "per_step": {
            "max_relative_param_deviation": max_deviation,
            "tolerance": TOLERANCE,
            "trajectory_ok": trajectory_ok,
            "effective_counts_consistent": counts_ok,
            "fresh_scale_each_step": fresh_scale_ok,
            "all_shards_participated": participation_ok,
            "normal_steps_unaffected_by_burst": recovery_ok,
        },
        "communication": {
            "reference_bytes": ref_comm.bytes_transferred,
            "optimized_bytes": opt_comm.bytes_transferred,
            "reduction": comm_reduction,
            "required_reduction": MIN_COMM_REDUCTION,
            "reduction_ok": comm_ok,
            "savings_void_due_to_divergence": savings_void,
            "effective_reduction": effective_reduction,
        },
        "timing": {
            "reference_seconds": ref_time,
            "optimized_seconds": opt_time,
            "ratio": time_ratio,
            "max_ratio": MAX_TIME_RATIO,
            "ratio_ok": time_ok,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--steps", type=int, default=120)
    parser.add_argument("--shards", type=int, default=8)
    parser.add_argument("--elements", type=int, default=4000)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    report = evaluate(steps=args.steps, num_shards=args.shards,
                      shard_elements=args.elements)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        p = report["per_step"]
        c = report["communication"]
        t = report["timing"]
        print("dynamic gradient clipping benchmark")
        print(f"  steps={report['steps']} shards={report['shards']} "
              f"elements/shard={report['elements_per_shard']}")
        print(f"  max per-step parameter deviation : "
              f"{p['max_relative_param_deviation']:.3e} "
              f"(limit {p['tolerance']:.0e})")
        print(f"  effective counts consistent      : "
              f"{p['effective_counts_consistent']}")
        print(f"  fresh scale every step           : "
              f"{p['fresh_scale_each_step']}")
        print(f"  all shards participated          : "
              f"{p['all_shards_participated']}")
        print(f"  normal steps unaffected by burst : "
              f"{p['normal_steps_unaffected_by_burst']}")
        print(f"  communication: {c['reference_bytes']} -> "
              f"{c['optimized_bytes']} bytes "
              f"({c['reduction']:.1%} reduction, need "
              f"{c['required_reduction']:.0%})")
        if c["savings_void_due_to_divergence"]:
            print("  ** trajectories diverged: network savings VOID **")
        print(f"  step time ratio (opt/ref)        : {t['ratio']:.3f} "
              f"(limit {t['max_ratio']})")
        print(f"  RESULT: {'PASS' if report['passed'] else 'FAIL'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
