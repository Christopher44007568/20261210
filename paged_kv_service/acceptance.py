from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import KVConfig
from .kernel import compute_logits
from .pages import KVPage
from .service import PagedKVService
from .vectors import DeterministicRandom


LOGIT_TOLERANCE = 1e-5
CAPACITY_SPEEDUP_LIMIT = 2.0
CACHE_PEAK_RATIO_LIMIT = 1.2
P95_LATENCY_LIMIT_MS = 120.0


@dataclass
class CheckResult:
    name: str
    passed: bool
    details: Dict[str, Any] = field(default_factory=dict)
    failures: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class AcceptanceReport:
    passed: bool
    tolerance: float
    checks: List[Dict[str, Any]]
    metrics: Dict[str, Any]
    failures: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def max_abs_difference(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right):
        raise ValueError("logits vectors have different lengths")
    return max(abs(a - b) for a, b in zip(left, right))


def deterministic_tokens(seed: int, length: int, vocab_size: int) -> List[int]:
    rng = DeterministicRandom(seed)
    return [int(rng.random() * vocab_size) % vocab_size for _ in range(length)]


def shared_prefix(length: int, vocab_size: int, seed: int = 20261210) -> List[int]:
    rng = DeterministicRandom(seed)
    return [int(rng.random() * vocab_size) % vocab_size for _ in range(length)]


def percentile(samples: Sequence[float], percent: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    if len(ordered) == 1:
        return ordered[0]
    rank = (percent / 100.0) * (len(ordered) - 1)
    lower = int(math.floor(rank))
    upper = min(lower + 1, len(ordered) - 1)
    fraction = rank - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def _equivalence_topologies(config: KVConfig) -> Dict[str, Dict[str, Any]]:
    prefix = shared_prefix(32, config.vocab_size, seed=918273)
    target_prompt = prefix + [37, 12, 44]
    companion_prompts: Dict[str, List[int]] = {}
    for index in range(8):
        suffix = deterministic_tokens(500 + index, 12 + index % 9, config.vocab_size)
        companion_prompts[f"c{index}"] = prefix + suffix

    topologies: Dict[str, Dict[str, Any]] = {
        "solo": {
            "requests": {"target": target_prompt},
            "schedule": [["target"], ["target"], ["target"], ["target"]],
        },
        "pair": {
            "requests": {"target": target_prompt, "c0": companion_prompts["c0"]},
            "schedule": [["target", "c0"]] * 4,
        },
        "mixed": {
            "requests": {
                "target": target_prompt,
                "c0": companion_prompts["c0"],
                "c1": companion_prompts["c1"],
                "c2": companion_prompts["c2"],
                "c3": companion_prompts["c3"],
            },
            "schedule": [
                ["target", "c0"],
                ["target", "c1", "c2"],
                ["target"],
                ["target", "c0", "c1", "c2", "c3"],
            ],
        },
        "wide": {
            "requests": {"target": target_prompt, **companion_prompts},
            "schedule": [["target"] + [f"c{i}" for i in range(8)]] * 4,
        },
    }
    return topologies


def run_batch_equivalence_check() -> CheckResult:
    config = KVConfig(
        page_tokens=8,
        kv_heads=2,
        head_dim=8,
        vocab_size=48,
        seed=77123,
        max_new_tokens=6,
    )
    topologies = _equivalence_topologies(config)
    trajectories: Dict[str, List[List[float]]] = {}
    target_tokens: Dict[str, List[int]] = {}
    max_diff = 0.0
    failures: List[str] = []

    for topology_name, topology in topologies.items():
        service = PagedKVService(config)
        ids: Dict[str, str] = {}
        for role, tokens in topology["requests"].items():
            request_id = f"{topology_name}-{role}"
            service.submit(tokens, request_id=request_id, max_new_tokens=6)
            ids[role] = request_id

        trajectory: List[List[float]] = []
        tokens: List[int] = []
        for roles in topology["schedule"]:
            result = service.step([ids[role] for role in roles])
            target_result = next(
                item for item in result.results if item.request_id == ids["target"]
            )
            trajectory.append(list(target_result.logits))
            tokens.append(target_result.token)

        trajectories[topology_name] = trajectory
        target_tokens[topology_name] = tokens

    reference = trajectories["solo"]
    for topology_name in ("pair", "mixed", "wide"):
        for step_index, logits in enumerate(trajectories[topology_name]):
            difference = max_abs_difference(reference[step_index], logits)
            max_diff = max(max_diff, difference)
            if difference >= LOGIT_TOLERANCE:
                failures.append(
                    f"{topology_name} step {step_index} logits diff {difference:.3e}"
                )
        if target_tokens[topology_name] != target_tokens["solo"]:
            failures.append(
                f"{topology_name} generated tokens {target_tokens[topology_name]} "
                f"!= solo {target_tokens['solo']}"
            )

    same_service_diff = _same_service_dynamic_batch_check(config)
    max_diff = max(max_diff, same_service_diff)
    if same_service_diff >= LOGIT_TOLERANCE:
        failures.append(f"same-service dynamic batch diff {same_service_diff:.3e}")

    return CheckResult(
        name="batch-composition-logits-equivalence",
        passed=not failures and max_diff < LOGIT_TOLERANCE,
        details={
            "max_abs_logit_diff": max_diff,
            "tolerance": LOGIT_TOLERANCE,
            "topologies": list(topologies),
            "solo_target_tokens": target_tokens["solo"],
            "same_service_max_diff": same_service_diff,
        },
        failures=failures,
    )


def _same_service_dynamic_batch_check(config: KVConfig) -> float:
    prefix = shared_prefix(24, config.vocab_size, seed=4455)
    target_prompt = prefix + [9, 21, 33]
    reference_service = PagedKVService(config)
    reference_service.submit(target_prompt, request_id="reference-target", max_new_tokens=5)
    reference_trajectory: List[List[float]] = []
    for _ in range(5):
        reference_trajectory.append(reference_service.step(["reference-target"]).results[0].logits)

    service = PagedKVService(config)
    service.submit(target_prompt, request_id="target", max_new_tokens=5)
    companion_ids: List[str] = []
    for index in range(6):
        tokens = prefix + deterministic_tokens(900 + index, 10 + index, config.vocab_size)
        request_id = f"companion-{index}"
        service.submit(tokens, request_id=request_id, max_new_tokens=5)
        companion_ids.append(request_id)

    schedules = [
        ["target", "companion-0", "companion-1"],
        ["target", "companion-2"],
        ["target"],
        ["target", "companion-3", "companion-4", "companion-5"],
        ["target", "companion-0"],
    ]
    max_diff = 0.0
    for step_index, roles in enumerate(schedules):
        result = service.step(roles)
        target_logits = result.logits_by_id["target"]
        max_diff = max(
            max_diff,
            max_abs_difference(reference_trajectory[step_index], target_logits),
        )
        if step_index in (1, 3):
            for companion_id in companion_ids[:2]:
                if service.snapshot(companion_id).status == "finished":
                    service.release(companion_id)
    return max_diff


def run_prefix_sharing_check() -> CheckResult:
    config = KVConfig(
        page_tokens=16,
        kv_heads=2,
        head_dim=16,
        vocab_size=64,
        seed=314159,
        max_new_tokens=0,
    )
    prefix = shared_prefix(48, config.vocab_size, seed=271828)
    suffix_a = deterministic_tokens(11, 17, config.vocab_size)
    suffix_b = deterministic_tokens(22, 23, config.vocab_size)

    service = PagedKVService(config)
    service.submit(prefix + suffix_a, request_id="prefix-a", max_new_tokens=0)
    snapshot_b = service.submit(prefix + suffix_b, request_id="prefix-b", max_new_tokens=0)

    state_a = service.sequences["prefix-a"]
    state_b = service.sequences["prefix-b"]
    shared_mappings = state_b.page_table[: snapshot_b.matched_prefix_blocks]
    first_page_ids_a = [mapping.page_id for mapping in state_a.page_table[:3]]
    first_page_ids_b = [mapping.page_id for mapping in shared_mappings]
    shared_identical = first_page_ids_a == first_page_ids_b
    payload_identical = all(
        service.pool.pages[id_a].k == service.pool.pages[id_b].k
        and service.pool.pages[id_a].v == service.pool.pages[id_b].v
        for id_a, id_b in zip(first_page_ids_a, first_page_ids_b)
    )

    reference = PagedKVService(config, enable_prefix_sharing=False)
    reference.submit(prefix + suffix_b, request_id="reference-b", max_new_tokens=0)
    shared_logits = service.logits("prefix-b")
    reference_logits = reference.logits("reference-b")
    logit_diff = max_abs_difference(shared_logits, reference_logits)

    altered = list(prefix)
    altered[0] = (altered[0] + 1) % config.vocab_size
    altered_snapshot = service.submit(
        altered + suffix_b, request_id="prefix-miss", max_new_tokens=0
    )
    miss_is_contiguous = altered_snapshot.matched_prefix_blocks == 0

    failures: List[str] = []
    if not shared_identical:
        failures.append("prefix requests did not map to the same physical pages")
    if not payload_identical:
        failures.append("shared prefix payloads differ")
    if logit_diff >= LOGIT_TOLERANCE:
        failures.append(f"prefix hit logits differ by {logit_diff:.3e}")
    if not miss_is_contiguous:
        failures.append("altered first prefix block incorrectly matched")

    return CheckResult(
        name="shared-prefix-exact-hit",
        passed=not failures,
        details={
            "prefix_tokens": len(prefix),
            "shared_prefix_blocks": snapshot_b.matched_prefix_blocks,
            "shared_page_ids": first_page_ids_b,
            "payload_identical": payload_identical,
            "max_abs_logit_diff": logit_diff,
            "altered_prefix_matched_blocks": altered_snapshot.matched_prefix_blocks,
        },
        failures=failures,
    )


def run_lifecycle_safety_check() -> CheckResult:
    config = KVConfig(
        page_tokens=4,
        kv_heads=1,
        head_dim=8,
        vocab_size=32,
        seed=161803,
        max_new_tokens=3,
    )
    service = PagedKVService(config, enable_prefix_sharing=False)
    prompt_a = deterministic_tokens(77, 9, config.vocab_size)
    service.submit(prompt_a, request_id="departing", max_new_tokens=3)
    for _ in range(2):
        service.step(["departing"])

    departing = service.sequences["departing"]
    old_page_ids = [mapping.page_id for mapping in departing.page_table]
    old_digests = {
        page_id: service.pool.pages[page_id].digest() for page_id in old_page_ids
    }
    reference = PagedKVService(config)
    reference.submit(prompt_a, request_id="reference-departing", max_new_tokens=3)
    for _ in range(2):
        reference.step(["reference-departing"])
    reference_logits = reference.logits("reference-departing")
    departing_logits = service.logits("departing")
    trajectory_diff = max_abs_difference(reference_logits, departing_logits)

    release_report = service.release("departing")
    released_zeroed = all(
        all(value == 0.0 for value in service.pool.pages[page_id].k)
        and all(value == 0.0 for value in service.pool.pages[page_id].v)
        for page_id in old_page_ids
    )
    mappings_cleared = departing.page_table == []
    recycled_before = service.pool.recycled_allocations

    prompt_b = deterministic_tokens(88, 9, config.vocab_size)
    service.submit(prompt_b, request_id="incoming", max_new_tokens=0)
    incoming = service.sequences["incoming"]
    reused_page_ids = [mapping.page_id for mapping in incoming.page_table]
    reused_same_set = set(reused_page_ids) == set(old_page_ids)
    recycled_count = service.pool.recycled_allocations - recycled_before

    reference_b = PagedKVService(config)
    reference_b.submit(prompt_b, request_id="reference-incoming", max_new_tokens=0)
    incoming_diff = max_abs_difference(
        service.logits("incoming"), reference_b.logits("reference-incoming")
    )

    boundary_page = KVPage(999, config)
    boundary_page.write_token(0, [1.0] * config.kv_dim, [2.0] * config.kv_dim)
    boundary_page.valid_tokens = 1
    kernel_before = compute_logits(
        config, service.model, 0, [boundary_page]
    )
    boundary_page.k[10] = 12345.0
    boundary_page.v[10] = -98765.0
    kernel_after = compute_logits(
        config, service.model, 0, [boundary_page]
    )
    boundary_ignores_stale_slots = kernel_before == kernel_after

    failures: List[str] = []
    if trajectory_diff >= LOGIT_TOLERANCE:
        failures.append(f"departing trajectory diff {trajectory_diff:.3e}")
    if release_report.freed_pages != len(old_page_ids):
        failures.append("private departing pages were not all freed")
    if not released_zeroed:
        failures.append("released page payload was not cleared")
    if not mappings_cleared:
        failures.append("departed sequence retained page mappings")
    if not reused_same_set or recycled_count < len(old_page_ids):
        failures.append("released pages were not recycled for incoming request")
    if incoming_diff >= LOGIT_TOLERANCE:
        failures.append(f"incoming read recycled data incorrectly: diff {incoming_diff:.3e}")
    if not boundary_ignores_stale_slots:
        failures.append("kernel read beyond page valid_tokens")

    return CheckResult(
        name="departure-data-isolation-and-recycling",
        passed=not failures,
        details={
            "old_page_ids": old_page_ids,
            "old_digests": old_digests,
            "release_report": asdict(release_report),
            "reused_page_ids": reused_page_ids,
            "recycled_allocations": recycled_count,
            "trajectory_max_diff": trajectory_diff,
            "incoming_max_diff": incoming_diff,
            "boundary_ignores_stale_slots": boundary_ignores_stale_slots,
        },
        failures=failures,
    )


def run_capacity_check() -> CheckResult:
    config = KVConfig(
        page_tokens=8,
        kv_heads=2,
        head_dim=8,
        vocab_size=64,
        seed=20261210,
        max_new_tokens=0,
        prefix_cache_pages=128,
    )
    request_count = 16
    prefix = shared_prefix(32, config.vocab_size, seed=2026)
    specs: List[Tuple[str, List[int]]] = []
    for index in range(request_count):
        suffix_length = 17 + (index % 8)
        suffix = deterministic_tokens(7000 + index, suffix_length, config.vocab_size)
        specs.append((f"cap-{index:02d}", prefix + suffix))

    shared_service = PagedKVService(config, enable_prefix_sharing=True)
    peak_ratio = 0.0
    peak_ratio_at = ""
    for request_id, tokens in specs:
        shared_service.submit(tokens, request_id=request_id, max_new_tokens=0)
        active_true_bytes = sum(
            len(state.tokens) * config.kv_bytes_per_token
            for state in shared_service.sequences.values()
        )
        cache_bytes = shared_service.pool.live_page_count * config.page_bytes
        ratio = cache_bytes / active_true_bytes
        if ratio > peak_ratio:
            peak_ratio = ratio
            peak_ratio_at = request_id

    baseline_service = PagedKVService(config, enable_prefix_sharing=False)
    for request_id, tokens in specs:
        baseline_service.submit(tokens, request_id=f"base-{request_id}", max_new_tokens=0)

    shared_pages = shared_service.pool.live_page_count
    baseline_pages = baseline_service.pool.live_page_count
    capacity_speedup = baseline_pages / shared_pages
    active_true_tokens = sum(
        len(state.tokens) for state in shared_service.sequences.values()
    )
    active_true_bytes = active_true_tokens * config.kv_bytes_per_token
    peak_cache_bytes = shared_service.pool.peak_live_pages * config.page_bytes
    peak_cache_ratio = peak_cache_bytes / active_true_bytes
    instantaneous_peak_ratio = peak_ratio

    failures: List[str] = []
    if capacity_speedup < CAPACITY_SPEEDUP_LIMIT:
        failures.append(
            f"capacity speedup {capacity_speedup:.3f} < {CAPACITY_SPEEDUP_LIMIT:.1f}"
        )
    if instantaneous_peak_ratio > CACHE_PEAK_RATIO_LIMIT:
        failures.append(
            f"cache peak ratio {instantaneous_peak_ratio:.3f} > {CACHE_PEAK_RATIO_LIMIT:.1f}"
        )
    if peak_cache_ratio > CACHE_PEAK_RATIO_LIMIT:
        failures.append(
            f"peak live cache ratio {peak_cache_ratio:.3f} > {CACHE_PEAK_RATIO_LIMIT:.1f}"
        )

    return CheckResult(
        name="capacity-efficiency-and-cache-peak",
        passed=not failures,
        details={
            "request_count": request_count,
            "prefix_tokens": len(prefix),
            "baseline_private_pages": baseline_pages,
            "shared_physical_pages": shared_pages,
            "capacity_speedup": capacity_speedup,
            "required_active_tokens": active_true_tokens,
            "required_active_bytes": active_true_bytes,
            "peak_live_pages": shared_service.pool.peak_live_pages,
            "peak_cache_bytes": peak_cache_bytes,
            "peak_cache_ratio_final_demand": peak_cache_ratio,
            "max_instantaneous_cache_ratio": instantaneous_peak_ratio,
            "max_ratio_at_submit": peak_ratio_at,
            "page_bytes": config.page_bytes,
            "kv_bytes_per_token": config.kv_bytes_per_token,
        },
        failures=failures,
    )


def run_fragmentation_check() -> CheckResult:
    config = KVConfig(
        page_tokens=8,
        kv_heads=1,
        head_dim=8,
        vocab_size=48,
        seed=5551212,
        max_new_tokens=0,
    )
    service = PagedKVService(config)
    request_ids: List[str] = []
    for index in range(24):
        length = 20 + (index % 13)
        tokens = deterministic_tokens(3000 + index, length, config.vocab_size)
        request_id = f"frag-{index:02d}"
        service.submit(tokens, request_id=request_id, max_new_tokens=0)
        request_ids.append(request_id)

    release_reports = [service.release(request_ids[index]) for index in range(0, 24, 2)]
    freed_by_departures = sum(report.freed_pages for report in release_reports)

    before_reclaim = service.cache_stats()["pool"]
    reclaim = service.reclaim_fragments(compact=True)
    after_reclaim = service.cache_stats()["pool"]

    incoming_ids: List[str] = []
    recycled_before_new = service.pool.recycled_allocations
    for index in range(12):
        length = 24 + (index % 17)
        tokens = deterministic_tokens(4000 + index, length, config.vocab_size)
        request_id = f"frag-new-{index:02d}"
        service.submit(tokens, request_id=request_id, max_new_tokens=0)
        incoming_ids.append(request_id)
    recycled_delta = service.pool.recycled_allocations - recycled_before_new

    target_id = "frag-01"
    before_logits = service.logits(target_id)
    target_state = service.sequences[target_id]
    before_digests = [
        (mapping.page_id, service.pool.pages[mapping.page_id].digest())
        for mapping in target_state.page_table
    ]
    live_pages_before_compaction = service.pool.live_page_count
    compaction_started = time.perf_counter()
    compaction_report = service.compact_pages()
    compaction_ms = (time.perf_counter() - compaction_started) * 1000.0
    after_logits = service.logits(target_id)
    after_digests = [
        service.pool.pages[mapping.page_id].digest()
        for mapping in service.sequences[target_id].page_table
    ]
    logit_diff = max_abs_difference(before_logits, after_logits)
    digest_preserved = [digest for _, digest in before_digests] == after_digests
    live_pages_preserved = service.pool.live_page_count == live_pages_before_compaction
    reuse_happened = recycled_delta == freed_by_departures and recycled_delta > 0

    failures: List[str] = []
    if reclaim.remapped_page_ids == 0:
        failures.append("compaction did not remap any page")
    if not reuse_happened:
        failures.append(
            f"freed fragments {freed_by_departures} were not all reused "
            f"(recycled delta {recycled_delta})"
        )
    if logit_diff >= LOGIT_TOLERANCE:
        failures.append(f"compaction changed logits by {logit_diff:.3e}")
    if not digest_preserved:
        failures.append("compaction changed KV payload checksums")
    if not live_pages_preserved:
        failures.append("compaction evicted or dropped live pages")

    return CheckResult(
        name="fragment-reclamation-and-compaction",
        passed=not failures,
        details={
            "reclaim": asdict(reclaim),
            "pool_before_reclaim": before_reclaim,
            "pool_after_reclaim": after_reclaim,
            "compaction_ms": compaction_ms,
            "compaction_remapped_pages": compaction_report.remapped_page_ids,
            "target_logit_max_diff": logit_diff,
            "payload_checksums_preserved": digest_preserved,
            "live_pages_preserved": live_pages_preserved,
            "recycled_allocations": service.pool.recycled_allocations,
            "freed_by_departures": freed_by_departures,
            "recycled_delta": recycled_delta,
        },
        failures=failures,
    )


def run_latency_check(quick: bool = False) -> CheckResult:
    config = KVConfig(
        page_tokens=16,
        kv_heads=4,
        head_dim=16,
        vocab_size=128,
        seed=8675309,
        max_new_tokens=100,
        max_batch_size=24,
    )
    request_count = 12 if quick else 24
    rounds = 12 if quick else 24
    prefix = shared_prefix(64, config.vocab_size, seed=13579)
    service = PagedKVService(config)
    active_ids: List[str] = []
    for index in range(request_count):
        suffix_length = 16 + (index % 24)
        tokens = prefix + deterministic_tokens(9000 + index, suffix_length, config.vocab_size)
        request_id = f"lat-{index:03d}"
        service.submit(tokens, request_id=request_id, max_new_tokens=100)
        active_ids.append(request_id)

    batch_sizes = [1, 2, 3, 5, 8, 12, 16, 20, 24, 32]
    batch_records: List[Dict[str, Any]] = []
    for round_index in range(rounds):
        size = min(batch_sizes[round_index % len(batch_sizes)], len(active_ids))
        start = (round_index * 5) % len(active_ids)
        selected = [
            active_ids[(start + offset) % len(active_ids)] for offset in range(size)
        ]
        started = time.perf_counter()
        result = service.step(selected)
        wall_ms = (time.perf_counter() - started) * 1000.0
        batch_records.append(
            {
                "round": round_index,
                "batch_size": size,
                "elapsed_ms": result.elapsed_ms,
                "wall_ms": wall_ms,
            }
        )

    request_samples = list(service.request_latency_samples_ms)
    batch_samples = list(service.batch_latency_samples_ms)
    request_p95 = percentile(request_samples, 95)
    batch_p95 = percentile(batch_samples, 95)
    request_median = statistics.median(request_samples)
    batch_median = statistics.median(batch_samples)
    max_batch_ms = max(batch_samples)

    failures: List[str] = []
    if request_p95 >= P95_LATENCY_LIMIT_MS:
        failures.append(
            f"request P95 {request_p95:.3f} ms >= {P95_LATENCY_LIMIT_MS:.1f} ms"
        )
    if batch_p95 >= P95_LATENCY_LIMIT_MS:
        failures.append(
            f"batch-step P95 {batch_p95:.3f} ms >= {P95_LATENCY_LIMIT_MS:.1f} ms"
        )

    return CheckResult(
        name="dynamic-batch-p95-latency",
        passed=not failures,
        details={
            "request_count": request_count,
            "rounds": rounds,
            "request_samples": len(request_samples),
            "batch_samples": len(batch_samples),
            "request_p50_ms": request_median,
            "request_p95_ms": request_p95,
            "batch_p50_ms": batch_median,
            "batch_p95_ms": batch_p95,
            "batch_max_ms": max_batch_ms,
            "limit_ms": P95_LATENCY_LIMIT_MS,
            "batch_size_schedule": batch_sizes,
            "batch_records_last": batch_records[-5:],
        },
        failures=failures,
    )


def run_acceptance(quick: bool = False) -> AcceptanceReport:
    checks = [
        run_batch_equivalence_check(),
        run_prefix_sharing_check(),
        run_lifecycle_safety_check(),
        run_capacity_check(),
        run_fragmentation_check(),
        run_latency_check(quick=quick),
    ]
    failures = [
        f"{check.name}: {message}"
        for check in checks
        for message in check.failures
    ]
    metrics: Dict[str, Any] = {}
    for check in checks:
        metrics[check.name] = check.details
    return AcceptanceReport(
        passed=all(check.passed for check in checks),
        tolerance=LOGIT_TOLERANCE,
        checks=[check.to_dict() for check in checks],
        metrics=metrics,
        failures=failures,
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run paged KV service acceptance gates")
    parser.add_argument("--quick", action="store_true", help="reduce latency workload size")
    parser.add_argument("--json", action="store_true", help="print JSON report")
    parser.add_argument("--output", type=str, default="", help="write JSON report to path")
    args = parser.parse_args(argv)

    report = run_acceptance(quick=args.quick)
    payload = json.dumps(report.to_dict(), ensure_ascii=False, indent=2)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(payload + "\n", encoding="utf-8")
    if args.json or args.output:
        print(payload)
    else:
        for check in report.checks:
            status = "PASS" if check["passed"] else "FAIL"
            print(f"[{status}] {check['name']}")
            for failure in check["failures"]:
                print(f"  - {failure}")
        print(f"overall: {'PASS' if report.passed else 'FAIL'}")
        if args.output:
            print(f"report written to {args.output}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
