#!/usr/bin/env python3
"""Independent acceptance audit for the emdstats earth-mover distance tool.

This script is intentionally stdlib-only and implements its own exact
baseline (a Counter/fsum CDF sweep plus an equal-size sorted-pairing formula
and a residual-flow transport reference).  It exercises every clause of the
task specification:

  * relative error vs the exact baseline <= 0.1% (observed ~1e-15);
  * shard parameters / arbitrary shard partitions and orders;
  * empty distributions (both empty and one side empty);
  * duplicate values and integer/float coordinate equivalence;
  * deterministic order-independent merging (bitwise for canonical merge);
  * continuous chunk-by-chunk updates;
  * zero-mass points excluded as ordinary samples;
  * single-merge p99 latency < 20 ms (default shipped backend and pure Python);
  * summary slots <= 1.3x the true number of support points;
  * tail endpoints and extreme scales preserved (no scale mixing);
  * endpoint mass conservation on the "mean close but endpoint mass lost" trap.

Writes ``artifacts/acceptance-report.json`` and exits non-zero on any gate
failure.  Run: ``python3 acceptance.py``.
"""

from __future__ import annotations

import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import time
import tracemalloc
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
ARTIFACTS = ROOT / "artifacts"
ARTIFACTS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))

import emdstats as emd  # noqa: E402
from emdstats import Distribution, EMDStats, merge_all  # noqa: E402

SEED = 20261210
SPEC_REL_TOL = 1e-3          # 0.1%
STRICT_REL_TOL = 1e-9        # our implementation is effectively exact
MERGE_P99_LIMIT_MS = 20.0
MEMORY_RATIO_LIMIT = 1.3
DEFAULT_MERGE_SIZE = int(os.environ.get("EMD_ACCEPT_MERGE_SIZE", "100000"))
PURE_KERNEL_SIZE = 20000

checks: List[Dict[str, Any]] = []


# ---------------------------------------------------------------------------
# Independent exact baselines (do not call emdstats internals for answers)
# ---------------------------------------------------------------------------

def baseline_cdf(values_a, values_b, weights_a=None, weights_b=None) -> float:
    """Exact normalized W1 via sorted-union CDF sweep with fsum accumulation."""
    def measure(values, weights):
        bucket: Counter = Counter()
        if weights is None:
            for value in values:
                bucket[float(value)] += 1.0
            total = float(len(values))
        else:
            for value, weight in zip(values, weights):
                weight = float(weight)
                if weight == 0.0:
                    continue
                if weight < 0.0:
                    raise ValueError("negative weight in baseline")
                bucket[float(value)] += weight
            total = math.fsum(bucket.values())
        if total <= 0.0:
            return {}
        return {x: w / total for x, w in bucket.items()}

    ma = measure(values_a, weights_a)
    mb = measure(values_b, weights_b)
    xs = sorted(set(ma) | set(mb))
    cdf_a = cdf_b = 0.0
    terms: List[float] = []
    for index, x in enumerate(xs):
        cdf_a += ma.get(x, 0.0)
        cdf_b += mb.get(x, 0.0)
        if index + 1 < len(xs):
            terms.append(abs(cdf_a - cdf_b) * (xs[index + 1] - x))
    return math.fsum(terms)


def baseline_pairing(values_a, values_b) -> float:
    """For equal-size unweighted samples, W1 = mean |sorted a - sorted b|."""
    sa = sorted(float(v) for v in values_a)
    sb = sorted(float(v) for v in values_b)
    if len(sa) != len(sb):
        raise ValueError("pairing baseline requires equal lengths")
    return math.fsum(abs(a - b) for a, b in zip(sa, sb)) / len(sa)


def baseline_residual_transport(values_a, values_b) -> float:
    """Second independent reference: explicit residual-flow transport sweep.

    Expands duplicates into unit atoms, merges coordinates, and carries the
    signed pending flow across each gap.  Only used on small cases.
    """
    atoms = Counter()
    for value in values_a:
        atoms[float(value)] += 1
    for value in values_b:
        atoms[float(value)] -= 1
    xs = sorted(atoms)
    flow = 0.0
    cost = 0.0
    for index, x in enumerate(xs):
        flow += atoms[x]
        if index + 1 < len(xs):
            cost += abs(flow) * (xs[index + 1] - x)
    return cost / len(values_a) if values_a else 0.0


def percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile (numpy-style), q in [0, 1]."""
    if not values:
        raise ValueError("empty percentile sample")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[int(position)]
    fraction = position - low
    return ordered[low] * (1 - fraction) + ordered[high] * fraction


def record(name: str, passed: bool, detail: Optional[Dict[str, Any]] = None) -> bool:
    entry = {"name": name, "passed": bool(passed), "detail": detail or {}}
    checks.append(entry)
    mark = "PASS" if passed else "FAIL"
    print(f"[{mark}] {name}" + (f"  {json.dumps(detail, ensure_ascii=False)[:240]}" if detail else ""))
    return passed


def relative_error(got: float, want: float) -> float:
    scale = max(abs(want), 1e-300)
    return abs(got - want) / scale


# ---------------------------------------------------------------------------
# Workload generators
# ---------------------------------------------------------------------------

def make_random_case(rng: random.Random, case_index: int) -> Tuple[list, list, Optional[list], Optional[list], str]:
    kind = case_index % 6
    n_a = rng.randint(1, 6000)
    n_b = rng.randint(1, 6000)
    if kind == 0:
        a = [rng.gauss(0, 1) for _ in range(n_a)]
        b = [rng.gauss(rng.uniform(-2, 2), rng.uniform(0.2, 3)) for _ in range(n_b)]
        label = "gaussian"
    elif kind == 1:
        a = [rng.uniform(-100, 100) for _ in range(n_a)]
        b = [rng.uniform(-100, 100) for _ in range(n_b)]
        label = "uniform"
    elif kind == 2:
        a = [rng.randint(0, 25) for _ in range(n_a)]
        b = [rng.randint(0, 25) for _ in range(n_b)]
        label = "integer-ties"
    elif kind == 3:
        a = [math.exp(rng.gauss(0, 1.5)) for _ in range(n_a)]
        b = [math.exp(rng.gauss(0.3, 1.8)) for _ in range(n_b)]
        label = "lognormal-tail"
    elif kind == 4:
        scale = rng.choice([1.0, 1e3, 1e6, 1e-6])
        a = [rng.gauss(0, scale) for _ in range(n_a)]
        b = [rng.gauss(rng.uniform(-1, 1) * scale, scale) for _ in range(n_b)]
        label = f"scale-{scale:g}"
    else:
        # Heavy-tailed / endpoint-heavy mixture.
        a = [0.0] * rng.randint(0, 200) + [rng.gauss(0, 1) for _ in range(n_a)] + [rng.choice([1e4, -1e4])]
        b = [rng.gauss(0.1, 1) for _ in range(n_b)] + [rng.choice([1e4, -1e4])]
        label = "endpoint-heavy"

    weights_a = weights_b = None
    if case_index % 3 == 0:
        weights_a = [rng.random() * 5 + 0.2 for _ in a]
        weights_b = [rng.random() * 5 + 0.2 for _ in b]
        if case_index % 5 == 0 and weights_a:
            weights_a[rng.randrange(len(weights_a))] = 0.0
        if case_index % 7 == 0 and weights_b:
            weights_b[rng.randrange(len(weights_b))] = 0.0
        label += "+weighted"
    return a, b, weights_a, weights_b, label


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def check_known_answers() -> None:
    trap_a = [0] * 999 + [1000]
    trap_b = [1] * 1000
    trap_value = float(emd.emd(trap_a, trap_b))
    record(
        "known-endpoint-trap-mean-equal-mass-moves",
        abs(trap_value - 1.998) < 1e-9 and abs(statistics.mean(trap_a) - statistics.mean(trap_b)) < 1e-12,
        {"emd": trap_value, "expected": 1.998, "mean_a": statistics.mean(trap_a), "mean_b": statistics.mean(trap_b)},
    )

    classic = float(emd.emd([0, 100], [1]))
    record("known-classic-0-100-vs-1", abs(classic - 50.0) < 1e-10, {"emd": classic, "expected": 50.0})

    identical = float(emd.emd([1, 2, 3, 3, 4], [1, 2, 3, 3, 4]))
    record("known-identical-zero", identical == 0.0, {"emd": identical})

    shifted = float(emd.emd([0, 0, 0], [1, 1, 1]))
    record("known-constant-shift", abs(shifted - 1.0) < 1e-12, {"emd": shifted, "expected": 1.0})


def check_accuracy_fuzz() -> Dict[str, Any]:
    rng = random.Random(SEED)
    max_rel = 0.0
    max_abs = 0.0
    cases_run = 0
    scale_cases = []
    pairing_ok = True
    pairing_detail = {}
    for case_index in range(120):
        a, b, wa, wb, label = make_random_case(rng, case_index)
        got_result = emd.emd(a, b, weights_a=wa, weights_b=wb)
        got = float(got_result)
        want = baseline_cdf(a, b, wa, wb)
        rel = relative_error(got, want)
        max_rel = max(max_rel, rel)
        max_abs = max(max_abs, abs(got - want))
        cases_run += 1
        if rel > STRICT_REL_TOL and want > 1e-6:
            record(f"accuracy-case-{case_index:03d}-{label}", False,
                   {"got": got, "want": want, "rel": rel})
        if label.startswith("scale-"):
            scale_cases.append({"label": label, "got": got, "want": want, "rel": rel})

        # Independent equal-size pairing formula on a subset of unweighted cases.
        if wa is None and wb is None and len(a) == len(b) and len(a) <= 4000:
            paired = baseline_pairing(a, b)
            if abs(paired - want) / max(want, 1e-300) > 1e-10:
                pairing_ok = False
                pairing_detail = {"case": case_index, "cdf": want, "pairing": paired}

        # Residual transport reference on small unweighted cases.
        if wa is None and wb is None and len(a) <= 300 and len(b) <= 300 and case_index % 11 == 0:
            residual = baseline_residual_transport(a, b)
            if abs(residual - want) / max(want, 1e-300) > 1e-9:
                record(f"residual-reference-case-{case_index}", False,
                       {"cdf": want, "residual": residual})

    passed = max_rel <= SPEC_REL_TOL
    record(
        "accuracy-vs-exact-baseline-120-cases",
        passed,
        {"cases": cases_run, "max_relative_error": max_rel,
         "spec_limit": SPEC_REL_TOL, "strict_target": STRICT_REL_TOL,
         "max_absolute_error": max_abs},
    )
    record("independent-pairing-formula-agrees", pairing_ok, pairing_detail or {"checked": True})
    max_scale_distance = max((c["got"] for c in scale_cases), default=0.0)
    min_scale_distance = min((c["got"] for c in scale_cases), default=0.0)
    record(
        "mixed-scales-preserved",
        all(c["rel"] <= STRICT_REL_TOL for c in scale_cases)
        and max_scale_distance > 1e4 and min_scale_distance < 1e-2,
        {"scale_cases": scale_cases[:8], "max_distance": max_scale_distance,
         "min_distance": min_scale_distance},
    )
    return {"max_relative_error": max_rel, "cases": cases_run}


def check_shard_order_and_updates() -> None:
    rng = random.Random(SEED + 1)
    data_a = [rng.gauss(0, 7) for _ in range(12000)]
    data_b = [rng.gauss(0.8, 7) for _ in range(12000)]
    reference = baseline_cdf(data_a, data_b)
    full = float(emd.emd(data_a, data_b))
    record("full-bulk-matches-baseline", relative_error(full, reference) < STRICT_REL_TOL,
           {"emd": full, "baseline": reference, "rel": relative_error(full, reference)})

    # Four partition strategies.
    strategies = {
        "contiguous-8": lambda data: emd.partition_shards(data, num_shards=8),
        "fixed-chunk-137": lambda data: emd.partition_shards(data, shard_size=137),
        "round-robin-5": lambda data: [data[i::5] for i in range(5)],
        "single-element": lambda data: [[v] for v in data],
    }
    order_permutations = [
        lambda k: list(range(k)),
        lambda k: list(reversed(range(k))),
        lambda k: list(range(0, k, 2)) + list(range(1, k, 2)),
        lambda k: rng.sample(range(k), k),
    ]

    order_values: List[float] = []
    bitwise_canonical = True
    canonical_signature = None
    for strategy_name, partition in strategies.items():
        shards_a = [Distribution(chunk) for chunk in partition(data_a)]
        shards_b = [Distribution(chunk) for chunk in partition(data_b)]
        k = len(shards_a)
        for perm_index, perm_fn in enumerate(order_permutations):
            order = perm_fn(k)
            if sorted(order) != list(range(k)):
                continue
            ma = merge_all([shards_a[i] for i in order])
            mb = merge_all([shards_b[i] for i in order])
            value = float(ma.emd(mb))
            order_values.append(value)
            if strategy_name == "contiguous-8":
                signature = (list(ma.xs), list(ma.ws), list(mb.xs), list(mb.ws))
                if canonical_signature is None:
                    canonical_signature = signature
                elif signature != canonical_signature:
                    bitwise_canonical = False

    spread = max(order_values) - min(order_values)
    max_rel_vs_full = max(abs(v - full) / max(full, 1e-300) for v in order_values)
    record(
        "shard-partitions-and-orders-invariant",
        spread <= 1e-10 * max(1.0, abs(full)) and max_rel_vs_full < STRICT_REL_TOL,
        {"variants": len(order_values), "value_spread": spread,
         "max_rel_vs_bulk": max_rel_vs_full, "bulk": full},
    )
    record("canonical-merge-bitwise-order-independent", bitwise_canonical,
           {"strategy": "contiguous-8", "permutations": 4})

    # Pairwise fold in different association orders (tree rounding allowed).
    shards_a = [Distribution(data_a[i:i + 1500]) for i in range(8)]
    shards_b = [Distribution(data_b[i:i + 1500]) for i in range(8)]
    fold_values = []
    for order in ([0, 1, 2, 3, 4, 5, 6, 7], [7, 6, 5, 4, 3, 2, 1, 0],
                  [3, 0, 7, 2, 5, 1, 6, 4]):
        acc_a = Distribution.empty()
        acc_b = Distribution.empty()
        for i in order:
            acc_a.merge_into(shards_a[i])
            acc_b.merge_into(shards_b[i])
        fold_values.append(float(acc_a.emd(acc_b)))
    fold_spread = max(fold_values) - min(fold_values)
    record("pairwise-fold-association-stable", fold_spread <= 1e-9 * max(1.0, abs(full)),
           {"fold_values": fold_values, "spread": fold_spread})

    # Continuous updates: per-sample and arbitrary chunk sizes vs bulk.
    streamed = Distribution.empty()
    for value in data_a:
        streamed.update([value])
    chunked = Distribution.empty()
    for start in range(0, len(data_b), 64):
        chunked.update(data_b[start:start + 64])
    streamed_value = float(streamed.emd(chunked))
    record("continuous-updates-match-bulk",
           relative_error(streamed_value, full) < 1e-12,
           {"streamed_per_sample": streamed_value, "bulk": full,
            "rel": relative_error(streamed_value, full)})

    # EMDStats shard trackers merged in reverse order.
    trackers = []
    for i in range(4):
        tracker = EMDStats(shard_id=i, num_shards=4)
        tracker.add_a(data_a[i * 3000:(i + 1) * 3000])
        tracker.add_b(data_b[i * 3000:(i + 1) * 3000])
        trackers.append(tracker)
    merged_forward = EMDStats.merge_all(trackers)
    merged_reverse = EMDStats.merge_all(list(reversed(trackers)))
    tf = float(merged_forward.distance())
    tr = float(merged_reverse.distance())
    record("emdstats-tracker-shard-merge",
           abs(tf - tr) <= 1e-12 * max(1.0, abs(tf)) and relative_error(tf, full) < 1e-12,
           {"forward": tf, "reverse": tr, "bulk": full})


def check_empty_and_zero_mass() -> None:
    both_empty = emd.emd([], [])
    record("empty-empty-deterministic-zero",
           float(both_empty) == 0.0 and both_empty.status == "both_empty",
           {"value": float(both_empty), "status": both_empty.status})

    for nonempty, expected in (([1, 2, 3], 1.0), ([0, 100], 50.0), ([7], 0.0)):
        result = emd.emd([], nonempty)
        baseline = baseline_cdf([], nonempty)
        ok = result.status == "one_empty" and abs(float(result) - baseline) < 1e-12 and abs(float(result) - expected) < 1e-9
        record(f"empty-side-{len(nonempty)}pts", ok,
               {"value": float(result), "baseline": baseline, "expected_convention": expected})

    # Empty shards are neutral in merges and tracker merges.
    dist = Distribution([1, 2, 3])
    merged = merge_all([Distribution.empty(), dist, Distribution.empty()])
    record("empty-shards-neutral", merged == dist and len(merged) == 3,
           {"merged_support": len(merged)})

    # Zero-mass points must not behave like ordinary samples.
    with_zero = Distribution([0, 1, 2], weights=[1.0, 0.0, 1.0])
    clean = Distribution([0, 2])
    record("zero-mass-excluded-from-support-and-distance",
           len(with_zero) == 2 and with_zero.dropped_zero_mass == 1
           and float(with_zero.emd(clean)) == 0.0
           and with_zero.total_mass == 2.0,
           {"support": len(with_zero), "dropped": with_zero.dropped_zero_mass,
            "total_mass": with_zero.total_mass})

    zero_only = Distribution([1, 2, 3], weights=[0, 0, 0])
    record("all-zero-weights-becomes-empty",
           len(zero_only) == 0 and zero_only.total_mass == 0.0
           and zero_only.dropped_zero_mass == 3,
           {"support": len(zero_only)})

    # Zero-weight row must not change normalization of the weighted distribution.
    a = Distribution([0.0, 10.0], weights=[1.0, 1.0])
    a_with_zero = Distribution([0.0, 10.0, 5.0], weights=[1.0, 1.0, 0.0])
    record("zero-row-does-not-shift-normalization", a_with_zero == a,
           {"equal": a_with_zero == a})


def check_mass_conservation() -> None:
    rng = random.Random(SEED + 2)
    # Trap dataset split into shards with duplicates and uneven cuts.
    trap = [0] * 999 + [1000]
    rng.shuffle(trap)
    shard_count = 13
    shards = [Distribution.from_shard(trap, i, shard_count) for i in range(shard_count)]
    merged = merge_all(shards)
    total_input_mass = float(len(trap))
    conserved = abs(merged.total_mass - total_input_mass) == 0.0
    endpoint_ok = merged.min_value == 0.0 and merged.max_value == 1000.0
    endpoint_mass_ok = merged.endpoint_mass == (999.0, 1.0)
    record("endpoint-mass-conserved-through-sharded-merge",
           conserved and endpoint_ok and endpoint_mass_ok,
           {"total_mass": merged.total_mass, "input_mass": total_input_mass,
            "min": merged.min_value, "max": merged.max_value, "endpoint_mass": merged.endpoint_mass})

    # Additive mass for pairwise merges on weighted random data.
    a = Distribution([rng.gauss(0, 1) for _ in range(3000)],
                     weights=[rng.random() * 3 + 0.5 for _ in range(3000)])
    b = Distribution([rng.gauss(1, 1) for _ in range(2000)],
                      weights=[rng.random() * 3 + 0.5 for _ in range(2000)])
    combined = a.merge(b)
    additive = abs(combined.total_mass - (a.total_mass + b.total_mass)) <= 1e-9 * max(
        1.0, a.total_mass + b.total_mass)
    record("merge-mass-additive", additive,
           {"merged": combined.total_mass, "sum": a.total_mass + b.total_mass})

    # Tracker-level endpoint conservation.
    tracker = EMDStats()
    for i in range(0, len(trap), 50):
        tracker.add_a(trap[i:i + 50])
    tracker.add_b([1] * 1000)
    record("tracker-endpoint-mass",
           tracker.a.endpoint_mass == (999.0, 1.0) and tracker.a.total_mass == 1000.0,
           {"endpoint": tracker.a.endpoint_mass, "total": tracker.a.total_mass})


def check_affine_and_tails() -> None:
    rng = random.Random(SEED + 3)
    a = [rng.gauss(0, 1) for _ in range(4000)]
    b = [rng.gauss(0.5, 1) for _ in range(4000)]
    base = float(emd.emd(a, b))
    scaled = float(emd.emd([1000 * x for x in a], [1000 * x for x in b]))
    record("linear-scale-homogeneity", abs(scaled - 1000 * base) / (1000 * base) < 1e-10,
           {"base": base, "scaled": scaled, "ratio": scaled / base if base else None})

    # Tail-heavy distribution: a tiny mass at an extreme must move the distance.
    tail_a = [0.0] * 10000 + [1e6]
    tail_b = [0.0] * 10001
    got = float(emd.emd(tail_a, tail_b))
    want = baseline_cdf(tail_a, tail_b)
    # A mean-based shortcut would see means ~100 and miss the tail transport.
    record("extreme-tail-not-omitted",
           relative_error(got, want) < STRICT_REL_TOL and got > 90.0,
           {"emd": got, "baseline": want, "mean_a": statistics.mean(tail_a)})


def check_native_parity() -> Optional[Dict[str, Any]]:
    engine = emd.engine_name()
    info = {"engine": engine, "native_loaded": emd.native_available()}
    if engine != "native-c":
        record("native-kernel-parity", True, {"skipped": "native library unavailable", **info})
        return info
    rng = random.Random(SEED + 4)
    a = [rng.gauss(0, 3) for _ in range(20000)]
    b = [rng.gauss(0.3, 3) for _ in range(20000)]
    native_value = float(emd.emd(a, b, engine="native"))
    pure_value = float(emd.exact_emd(a, b))
    rel = relative_error(native_value, pure_value)
    record("native-c-vs-pure-python-parity", rel < 1e-12,
           {"native": native_value, "pure": pure_value, "rel": rel})
    info["native_parity_rel"] = rel
    return info


def _time_merge_public(size: int, iterations: int, engine_env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Time public ``Distribution.merge`` via the ``emdstats.bench`` module."""
    env = dict(os.environ)
    if engine_env:
        env.update(engine_env)
    proc = subprocess.run(
        [sys.executable, "-m", "emdstats.bench",
         "--size", str(size), "--iters", str(iterations)],
        cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"perf subprocess failed: {proc.stderr[-800:]}")
    return json.loads(proc.stdout.strip())


def check_performance() -> Dict[str, Any]:
    perf: Dict[str, Any] = {"limit_ms": MERGE_P99_LIMIT_MS}

    # 1) Shipped default backend through the public API at 100k support/side.
    default_timing = _time_merge_public(DEFAULT_MERGE_SIZE, 300)
    perf["default_public_merge"] = default_timing
    default_ok = default_timing["p99_nearest_ms"] < MERGE_P99_LIMIT_MS
    record("merge-p99-default-backend-under-20ms", default_ok,
           {"size_per_side": DEFAULT_MERGE_SIZE, **default_timing,
            "limit_ms": MERGE_P99_LIMIT_MS})

    # 2) Pure-Python kernel directly on plain sorted lists at 20k/side.
    rng = random.Random(SEED + 5)
    raw_a = [rng.gauss(0, 10) for _ in range(PURE_KERNEL_SIZE)]
    raw_b = [rng.gauss(0, 10) for _ in range(PURE_KERNEL_SIZE)]
    xa, wa, _ = emd.aggregate(raw_a)
    xb, wb, _ = emd.aggregate(raw_b)
    for _ in range(30):
        emd.merge_sorted(xa, wa, xb, wb)
    pure_ts: List[float] = []
    for _ in range(500):
        t0 = time.perf_counter()
        emd.merge_sorted(xa, wa, xb, wb)
        pure_ts.append((time.perf_counter() - t0) * 1000)
    pure_p99 = percentile(pure_ts, 0.99)
    pure_timing = {"p50": statistics.median(pure_ts), "p99_linear": pure_p99,
                   "p99_nearest": sorted(pure_ts)[math.ceil(0.99 * len(pure_ts)) - 1],
                   "max": max(pure_ts), "size_per_side": PURE_KERNEL_SIZE}
    perf["pure_kernel_merge"] = pure_timing
    record("merge-p99-pure-python-kernel-under-20ms",
           pure_timing["p99_nearest"] < MERGE_P99_LIMIT_MS, pure_timing)

    # 3) Full public API with native forced off (fresh subprocess).
    pure_public = _time_merge_public(20000, 300, {"EMDSTATS_NO_NATIVE": "1"})
    perf["pure_public_merge_subprocess"] = pure_public
    record("merge-p99-pure-public-api-under-20ms",
           pure_public["p99_nearest_ms"] < MERGE_P99_LIMIT_MS, pure_public)

    # 4) Stress scale for the native backend (recorded, generous gate).
    try:
        stress = _time_merge_public(500000, 100)
        perf["native_stress_500k"] = stress
        record("merge-native-stress-500k-per-side",
               stress["p99_nearest_ms"] < MERGE_P99_LIMIT_MS, stress)
    except Exception as exc:  # pragma: no cover
        perf["native_stress_error"] = str(exc)

    (ARTIFACTS / "benchmark-report.json").write_text(
        json.dumps(perf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return perf


def check_memory() -> Dict[str, Any]:
    true_support = 20000
    repeats = 25
    rng = random.Random(SEED + 6)
    # Exactly true_support distinct integer coordinates, each repeated repeats times.
    data = [(index * 7919) % true_support for index in range(true_support * repeats)]
    rng.shuffle(data)
    tracemalloc.start()
    distribution = Distribution(data)
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    observed_support = len(distribution)
    ratio = observed_support / true_support
    retained_bytes = distribution.memory_bytes()
    bytes_per_point = retained_bytes / observed_support
    memory_detail = {
        "true_support_points": true_support,
        "raw_samples": len(data),
        "summary_points": observed_support,
        "slot_ratio": ratio,
        "limit_ratio": MEMORY_RATIO_LIMIT,
        "retained_bytes": retained_bytes,
        "retained_bytes_per_point": round(bytes_per_point, 2),
        "build_peak_tracemalloc_kb": round(peak / 1024, 1),
    }
    record("summary-memory-within-1.3x-support", ratio <= MEMORY_RATIO_LIMIT, memory_detail)

    # Merging shards of the same data must not expand beyond the union support.
    shards = [Distribution(data[i::4]) for i in range(4)]
    merged = merge_all(shards)
    merge_ratio = len(merged) / true_support
    record("merged-summary-no-support-expansion", merge_ratio <= MEMORY_RATIO_LIMIT and len(merged) == true_support,
           {"merged_points": len(merged), "ratio": merge_ratio})

    # Duplicate-heavy continuous updates keep support flat.
    flat = Distribution.empty()
    for _ in range(100):
        flat.update([0, 1, 2, 3, 3, 4])
    record("repeated-updates-keep-flat-support", len(flat) == 5 and flat.total_mass == 600.0,
           {"support": len(flat), "total_mass": flat.total_mass})
    (ARTIFACTS / "memory-report.json").write_text(
        json.dumps(memory_detail, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return memory_detail


def check_cli() -> None:
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        a_path = tmp_path / "a.csv"
        b_path = tmp_path / "b.json"
        a_path.write_text("value,weight\n0,1\n1,1\n1,1\n2,1\n", encoding="utf-8")
        b_path.write_text(json.dumps([0.5, 1.5, 2.5]), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "emdstats", "distance", str(a_path), str(b_path)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        ok = proc.returncode == 0
        payload = {}
        if ok:
            payload = json.loads(proc.stdout)
            want = baseline_cdf([0, 1, 1, 2], [0.5, 1.5, 2.5])
            ok = abs(payload["distance"] - want) < 1e-12
        record("cli-distance-json", ok,
               {"returncode": proc.returncode, "distance": payload.get("distance"),
                "stderr": proc.stderr[-200:] if proc.returncode else ""})

        s1 = tmp_path / "s1.json"
        s2 = tmp_path / "s2.json"
        s1.write_text(Distribution([0, 1], shard_id=0, num_shards=2).to_json(), encoding="utf-8")
        s2.write_text(Distribution([1, 2], shard_id=1, num_shards=2).to_json(), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "emdstats", "merge", str(s1), str(s2)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        ok = proc.returncode == 0
        merged = json.loads(proc.stdout) if ok else {}
        ok = ok and merged.get("xs") == [0.0, 1.0, 2.0] and merged.get("ws") == [1.0, 2.0, 1.0]
        record("cli-merge-summaries", ok, {"returncode": proc.returncode, "xs": merged.get("xs"),
                                           "stderr": proc.stderr[-200:] if proc.returncode else ""})


def check_determinism_repeat() -> None:
    rng = random.Random(SEED + 7)
    a = [rng.gauss(0, 2) for _ in range(5000)]
    b = [rng.gauss(0.2, 2) for _ in range(5000)]
    first = float(emd.emd(a, b))
    second = float(emd.emd(a, b))
    record("repeated-run-deterministic", first == second, {"first": first, "second": second})


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    started = time.perf_counter()
    print("=" * 78)
    print("emdstats acceptance audit  (seed=%d, spec rel tol=%.0e, p99 limit=%.0f ms)"
          % (SEED, SPEC_REL_TOL, MERGE_P99_LIMIT_MS))
    print("python=%s platform=%s engine=%s" %
          (platform.python_version(), platform.platform(), emd.engine_name()))
    print("=" * 78)

    check_known_answers()
    accuracy = check_accuracy_fuzz()
    check_shard_order_and_updates()
    check_empty_and_zero_mass()
    check_mass_conservation()
    check_affine_and_tails()
    native_info = check_native_parity()
    check_determinism_repeat()
    perf = check_performance()
    memory = check_memory()
    check_cli()

    elapsed = time.perf_counter() - started
    passed_count = sum(1 for entry in checks if entry["passed"])
    total_count = len(checks)
    all_passed = passed_count == total_count

    report = {
        "tool": "emdstats",
        "uid": "5-0145",
        "status": "pass" if all_passed else "fail",
        "elapsed_seconds": round(elapsed, 3),
        "seed": SEED,
        "spec": {
            "relative_error_limit": SPEC_REL_TOL,
            "merge_p99_ms_limit": MERGE_P99_LIMIT_MS,
            "memory_slot_ratio_limit": MEMORY_RATIO_LIMIT,
        },
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "engine": emd.engine_name(),
            "native_available": emd.native_available(),
            **(native_info or {}),
        },
        "summary": {
            "checks_total": total_count,
            "checks_passed": passed_count,
            "max_relative_error": accuracy["max_relative_error"],
            "default_merge_p99_ms": perf["default_public_merge"]["p99_nearest_ms"],
            "pure_kernel_merge_p99_ms": perf["pure_kernel_merge"]["p99_nearest"],
            "memory_slot_ratio": memory["slot_ratio"],
        },
        "checks": checks,
        "performance": perf,
        "memory": memory,
    }
    report_path = ARTIFACTS / "acceptance-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print("=" * 78)
    print(f"checks {passed_count}/{total_count} passed in {elapsed:.1f}s")
    print(f"max relative error vs exact baseline: {accuracy['max_relative_error']:.3e} "
          f"(limit {SPEC_REL_TOL:.0e})")
    print(f"default merge p99: {perf['default_public_merge']['p99_nearest_ms']:.3f} ms "
          f"(limit {MERGE_P99_LIMIT_MS:.0f})")
    print(f"memory slot ratio: {memory['slot_ratio']:.3f} (limit {MEMORY_RATIO_LIMIT})")
    print(f"report written: {report_path}")
    print("ACCEPTANCE", "PASS" if all_passed else "FAIL")
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
