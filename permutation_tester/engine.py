"""Core permutation engine, shard accumulation, and deterministic execution."""

from __future__ import annotations

import hashlib
import json
import math
import multiprocessing as mp
import time
from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .dataset import Dataset, parse_groups
from .early import EarlyStopConfig
from .errors import InvalidParameterError
from .interval import ConfidenceInterval, clopper_pearson_interval, wilson_interval
from .prng import permutation_rng
from .quantile import quantile
from .result import PermutationResult

STREAM_ID = "index-addressed-random.Random-MT19937-SplitMix64-seed-v1"


@dataclass(frozen=True)
class RunSpec:
    """Immutable execution specification sent to in-process/worker shards."""

    dataset_fingerprint: str
    values: tuple[float, ...]
    sizes: tuple[int, ...]
    offsets: tuple[int, ...]
    names: tuple[str, ...]
    n_groups: int
    statistic: str
    observed_statistic: float
    total_sum: float
    seed: int
    alternative: str
    keep_distribution: bool = False


@dataclass(frozen=True)
class ShardStatistics:
    """Exact integer tail counts and optional compact-order statistics for one range."""

    shard_id: int
    start: int
    end: int
    evaluated: int
    count_greater: int
    count_less: int
    count_two_sided: int
    distribution: tuple[float, ...] = ()

    def count_for_alternative(self, alternative: str) -> int:
        if alternative == "greater":
            return self.count_greater
        if alternative == "less":
            return self.count_less
        if alternative == "two-sided":
            return self.count_two_sided
        raise InvalidParameterError(f"unknown alternative {alternative!r}")

    def summary(self) -> dict[str, int]:
        return {
            "shard_id": self.shard_id,
            "start": self.start,
            "end": self.end,
            "evaluated": self.evaluated,
            "count_greater": self.count_greater,
            "count_less": self.count_less,
            "count_two_sided": self.count_two_sided,
        }


@dataclass
class MergedStatistics:
    """Order-independent accumulation of shard counts and distributions."""

    evaluated: int = 0
    count_greater: int = 0
    count_less: int = 0
    count_two_sided: int = 0
    distribution: list[float] = field(default_factory=list)

    def add(self, shard: ShardStatistics) -> None:
        self.evaluated += shard.evaluated
        self.count_greater += shard.count_greater
        self.count_less += shard.count_less
        self.count_two_sided += shard.count_two_sided
        if shard.distribution:
            self.distribution.extend(shard.distribution)

    def count_for_alternative(self, alternative: str) -> int:
        if alternative == "greater":
            return self.count_greater
        if alternative == "less":
            return self.count_less
        if alternative == "two-sided":
            return self.count_two_sided
        raise InvalidParameterError(f"unknown alternative {alternative!r}")


def merge_shards(shards: Sequence[ShardStatistics | MergedStatistics]) -> MergedStatistics:
    """Merge shard results using exact integer addition.

    Count merging is commutative.  Raw distributions are concatenated in
    canonical ``(start, end, shard_id)`` order so quantile output and a
    fingerprint do not depend on process completion order.
    """
    merged = MergedStatistics()
    ordered = sorted(
        shards,
        key=lambda item: (
            getattr(item, "start", 0),
            getattr(item, "end", 0),
            getattr(item, "shard_id", 0),
        ),
    )
    for shard in ordered:
        if isinstance(shard, MergedStatistics):
            merged.evaluated += shard.evaluated
            merged.count_greater += shard.count_greater
            merged.count_less += shard.count_less
            merged.count_two_sided += shard.count_two_sided
            merged.distribution.extend(shard.distribution)
        else:
            merged.add(shard)
    return merged


def dataset_fingerprint(dataset: Dataset) -> str:
    payload = json.dumps(
        {"names": dataset.names, "groups": [list(group) for group in dataset.groups]},
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def make_spec(
    dataset: Dataset,
    seed: int | str | bytes | bytearray,
    alternative: str,
    keep_distribution: bool = False,
) -> RunSpec:
    from .prng import normalize_seed

    return RunSpec(
        dataset_fingerprint=dataset_fingerprint(dataset),
        values=dataset.values,
        sizes=dataset.sizes,
        offsets=dataset.offsets,
        names=dataset.names,
        n_groups=dataset.n_groups,
        statistic=dataset.statistic,
        observed_statistic=dataset.observed_statistic,
        total_sum=dataset.total_sum,
        seed=normalize_seed(seed),
        alternative=alternative,
        keep_distribution=keep_distribution,
    )


def _two_group_statistic(spec: RunSpec, order: array[int], small_group: int, m: int) -> float:
    size_zero, size_one = spec.sizes[0], spec.sizes[1]
    sum_small = math.fsum(spec.values[order[index]] for index in range(m))
    total = spec.total_sum
    if spec.statistic == "mean_difference":
        if small_group == 0:
            return sum_small / size_zero - (total - sum_small) / size_one
        return (total - sum_small) / size_zero - sum_small / size_one
    if spec.statistic == "sum_difference":
        if small_group == 0:
            return sum_small - (total - sum_small)
        return (total - sum_small) - sum_small
    raise InvalidParameterError(f"unsupported two-group statistic {spec.statistic!r}")


def compute_permutation_statistic(spec: RunSpec, permutation_index: int) -> float:
    """Compute one permutation statistic from canonical index-addressed RNG."""
    rng = permutation_rng(spec.seed, permutation_index)
    n_samples = len(spec.values)

    if spec.n_groups == 2 and spec.statistic in {"mean_difference", "sum_difference"}:
        small_group = 0 if spec.sizes[0] <= spec.sizes[1] else 1
        m = spec.sizes[small_group]
        order = array("I", range(n_samples))
        # Partial Fisher-Yates: the first m positions are a uniform subset of
        # the pooled indices and therefore a valid fixed-size group assignment.
        for position in range(m):
            swap_with = rng.randrange(position, n_samples)
            if swap_with != position:
                order[position], order[swap_with] = order[swap_with], order[position]
        return _two_group_statistic(spec, order, small_group, m)

    order = array("I", range(n_samples))
    rng.shuffle(order)
    group_sums: list[float] = []
    for group_index, size in enumerate(spec.sizes):
        start = spec.offsets[group_index]
        group_sums.append(
            math.fsum(spec.values[order[position]] for position in range(start, start + size))
        )
    means = [total / size for total, size in zip(group_sums, spec.sizes, strict=True)]
    if spec.statistic == "mean_range":
        return max(means) - min(means)
    raise InvalidParameterError(f"unsupported statistic {spec.statistic!r}")


def evaluate_range(spec: RunSpec, shard_id: int, start: int, end: int) -> ShardStatistics:
    """Evaluate every canonical permutation index in ``[start, end)``."""
    if start < 0 or end < start:
        raise InvalidParameterError(f"invalid shard range [{start}, {end})")
    count_greater = 0
    count_less = 0
    count_two_sided = 0
    distribution: list[float] | None = [] if spec.keep_distribution else None
    observed = spec.observed_statistic
    observed_abs = abs(observed)

    for permutation_index in range(start, end):
        statistic = compute_permutation_statistic(spec, permutation_index)
        if statistic >= observed:
            count_greater += 1
        if statistic <= observed:
            count_less += 1
        if abs(statistic) >= observed_abs:
            count_two_sided += 1
        if distribution is not None:
            distribution.append(statistic)

    return ShardStatistics(
        shard_id=shard_id,
        start=start,
        end=end,
        evaluated=end - start,
        count_greater=count_greater,
        count_less=count_less,
        count_two_sided=count_two_sided,
        distribution=tuple(distribution) if distribution is not None else (),
    )


_WORKER_SPEC: RunSpec | None = None


def _init_worker(spec: RunSpec) -> None:
    global _WORKER_SPEC
    _WORKER_SPEC = spec


def _evaluate_chunk(chunk: tuple[int, int, int]) -> ShardStatistics:
    if _WORKER_SPEC is None:
        raise RuntimeError("worker was not initialized with a RunSpec")
    shard_id, start, end = chunk
    return evaluate_range(_WORKER_SPEC, shard_id, start, end)


def contiguous_ranges(total: int, count: int | None = None, size: int | None = None) -> list[tuple[int, int]]:
    """Split ``[0, total)`` into contiguous canonical ranges."""
    if total <= 0:
        raise InvalidParameterError("total must be positive")
    if count is not None and size is not None:
        raise InvalidParameterError("specify either shard_count or shard_size, not both")
    if count is None and size is None:
        count = 1
    if count is not None:
        if count < 1:
            raise InvalidParameterError("shard_count must be positive")
        base, remainder = divmod(total, count)
        ranges: list[tuple[int, int]] = []
        position = 0
        for index in range(count):
            length = base + (1 if index < remainder else 0)
            ranges.append((position, position + length))
            position += length
        return ranges
    assert size is not None
    if size < 1:
        raise InvalidParameterError("shard_size must be positive")
    return [(start, min(start + size, total)) for start in range(0, total, size)]


def split_range_for_workers(start: int, end: int, workers: int) -> list[tuple[int, int]]:
    """Split one checkpoint shard into at most ``workers`` non-empty chunks."""
    length = end - start
    parts = max(1, min(workers, length))
    base, remainder = divmod(length, parts)
    chunks: list[tuple[int, int]] = []
    position = start
    for index in range(parts):
        chunk_length = base + (1 if index < remainder else 0)
        chunks.append((position, position + chunk_length))
        position += chunk_length
    return chunks


def run_sharded(
    dataset: Dataset,
    ranges: Sequence[tuple[int, int]],
    *,
    seed: int | str | bytes | bytearray,
    alternative: str = "two-sided",
    workers: int = 1,
    keep_distribution: bool = False,
) -> list[ShardStatistics]:
    """Evaluate explicit canonical ranges, optionally in a process pool."""
    if workers < 1:
        raise InvalidParameterError("workers must be at least 1")
    spec = make_spec(dataset, seed, alternative, keep_distribution)
    tasks = [(shard_id, start, end) for shard_id, (start, end) in enumerate(ranges)]
    if workers == 1:
        return [evaluate_range(spec, shard_id, start, end) for shard_id, start, end in tasks]
    context = mp.get_context("fork")
    with context.Pool(processes=workers, initializer=_init_worker, initargs=(spec,)) as pool:
        return list(pool.map(_evaluate_chunk, tasks))


class PermutationTester:
    """Configurable reproducible permutation tester."""

    def __init__(
        self,
        groups: Any = None,
        *,
        values: Sequence[float] | None = None,
        labels: Sequence[Any] | None = None,
        dataset: Dataset | None = None,
        statistic: str | None = None,
        alternative: str = "two-sided",
        n_permutations: int = 10_000,
        seed: int | str | bytes | bytearray = 20261210,
        workers: int = 1,
        shard_count: int | None = None,
        shard_size: int | None = None,
        early_stop: EarlyStopConfig | Mapping[str, Any] | bool | None = None,
        confidence_level: float = 0.95,
        ci_method: str = "wilson",
        keep_distribution: bool = False,
        plus_one: bool = True,
        quantile_method: str = "linear",
        exhaustive: bool = False,
        parallel_processes: bool = True,
    ) -> None:
        if dataset is None:
            dataset = parse_groups(groups, values, labels, statistic=statistic)
        if not isinstance(dataset, Dataset):
            raise InvalidParameterError("dataset must be a permutation_tester.Dataset")
        if alternative not in {"two-sided", "greater", "less"}:
            raise InvalidParameterError("alternative must be 'two-sided', 'greater', or 'less'")
        if dataset.statistic == "mean_range" and alternative != "greater":
            raise InvalidParameterError("mean_range is an upper-tail statistic; use alternative='greater'")
        if not isinstance(n_permutations, int) or isinstance(n_permutations, bool) or n_permutations < 1:
            raise InvalidParameterError("n_permutations must be a positive integer")
        if not isinstance(workers, int) or isinstance(workers, bool) or workers < 1:
            raise InvalidParameterError("workers must be a positive integer")
        if not 0.0 < confidence_level < 1.0:
            raise InvalidParameterError("confidence_level must be in (0, 1)")
        if ci_method not in {"wilson", "clopper_pearson", "none"}:
            raise InvalidParameterError("ci_method must be 'wilson', 'clopper_pearson', or 'none'")
        if quantile_method not in {"linear", "lower", "higher", "nearest", "midpoint"}:
            raise InvalidParameterError(f"unknown quantile_method {quantile_method!r}")
        if exhaustive and EarlyStopConfig.parse(early_stop).enabled:
            raise InvalidParameterError("exhaustive enumeration and early_stop are mutually exclusive")
        if shard_count is not None and (not isinstance(shard_count, int) or shard_count < 1):
            raise InvalidParameterError("shard_count must be a positive integer")
        if shard_size is not None and (not isinstance(shard_size, int) or shard_size < 1):
            raise InvalidParameterError("shard_size must be a positive integer")

        self.dataset = dataset
        self.alternative = alternative
        self.n_permutations = n_permutations
        self.seed = seed
        self.workers = workers
        self.early_config = EarlyStopConfig.parse(early_stop)
        self.confidence_level = float(confidence_level)
        self.ci_method = ci_method
        self.keep_distribution = bool(keep_distribution)
        self.plus_one = bool(plus_one)
        self.quantile_method = quantile_method
        self.exhaustive = bool(exhaustive)
        self.parallel_processes = bool(parallel_processes)

        if shard_count is None and shard_size is None and self.early_config.enabled:
            self.shard_size = max(1, min(1_000, max(1, n_permutations // 10)))
            self.shard_count = None
        else:
            self.shard_count = shard_count
            self.shard_size = shard_size

    def run(self) -> PermutationResult:
        started = time.perf_counter()
        if self.exhaustive:
            result = self._run_exhaustive(started)
        else:
            result = self._run_monte_carlo(started)
        return result

    def _state_budget(self, completed: int) -> dict[str, Any]:
        n_samples = self.dataset.n_samples
        return {
            "sample_count": n_samples,
            "active_index_buffer_slots_per_worker": n_samples,
            "index_buffer_slots_ratio_to_samples": n_samples / n_samples,
            "permutation_matrix_allocated": False,
            "distribution_stored": self.keep_distribution,
            "distribution_slots": completed if self.keep_distribution else 0,
            "workers_requested": self.workers,
            "note": "Each permutation uses one compact unsigned-int index buffer of length N; no B*N permutation matrix is retained.",
        }

    def _result_from_merged(
        self,
        merged: MergedStatistics,
        *,
        requested: int,
        planned_shards: int,
        completed_shards: int,
        chunk_count: int,
        stopped: bool,
        stop_reason: str | None,
        started: float,
        correction: str,
    ) -> PermutationResult:
        completed = merged.evaluated
        extreme = merged.count_for_alternative(self.alternative)
        raw_p = extreme / completed
        corrected_p = (extreme + 1) / (completed + 1)
        p_value = corrected_p if self.plus_one and correction != "exhaustive_enumeration" else raw_p
        if correction == "exhaustive_enumeration":
            p_value = raw_p

        ci: ConfidenceInterval | None = None
        if self.ci_method == "wilson":
            ci = wilson_interval(extreme, completed, self.confidence_level)
        elif self.ci_method == "clopper_pearson":
            ci = clopper_pearson_interval(extreme, completed, self.confidence_level)

        null_quantiles: dict[str, float] = {}
        if self.keep_distribution:
            distribution = merged.distribution
            if len(distribution) != completed:
                raise RuntimeError("distribution length does not match evaluated permutation count")
            tail_probability = (1.0 - self.confidence_level) / 2.0
            null_quantiles[f"quantile_{tail_probability:.6f}"] = quantile(
                distribution, tail_probability, self.quantile_method
            )
            null_quantiles[f"quantile_{1.0 - tail_probability:.6f}"] = quantile(
                distribution, 1.0 - tail_probability, self.quantile_method
            )
            null_quantiles["quantile_0.95"] = quantile(distribution, 0.95, self.quantile_method)

        tail_name = {"greater": "upper", "less": "lower", "two-sided": "both"}[self.alternative]
        spec_seed = make_spec(self.dataset, self.seed, self.alternative).seed
        metadata: dict[str, Any] = {
            "stream": STREAM_ID,
            "groups": list(self.dataset.names),
            "group_sizes": list(self.dataset.sizes),
            "planned_shard_count": planned_shards,
            "completed_shard_count": completed_shards,
            "early_stop": {
                "enabled": self.early_config.enabled,
                "mode": self.early_config.mode,
                "min_permutations": self.early_config.min_permutations,
                "target_half_width": self.early_config.target_half_width,
                "alpha": self.early_config.alpha,
                "confidence": self.early_config.confidence,
            },
            "ci_method_declared": self.ci_method,
            "ci_approximate": bool(ci and ci.approximate),
            "ci_exact_binomial": bool(ci and not ci.approximate),
            "quantile_method": self.quantile_method,
            "plus_one": self.plus_one,
            "correction": correction,
        }
        return PermutationResult(
            statistic=self.dataset.observed_statistic,
            alternative=self.alternative,
            tail=tail_name,
            p_value=p_value,
            p_value_raw=raw_p,
            p_value_corrected=corrected_p,
            correction=correction,
            extreme_count=extreme,
            evaluated_permutations=completed,
            requested_permutations=requested,
            seed=spec_seed,
            stream=STREAM_ID,
            dataset_fingerprint=dataset_fingerprint(self.dataset),
            p_confidence_interval=ci,
            null_quantiles=null_quantiles,
            quantile_method=self.quantile_method,
            workers=self.workers,
            shard_count=planned_shards,
            chunk_count=chunk_count,
            early_stopped=stopped,
            stop_reason=stop_reason,
            elapsed_seconds=time.perf_counter() - started,
            state_budget=self._state_budget(completed),
            metadata=metadata,
        )

    def _run_monte_carlo(self, started: float) -> PermutationResult:
        spec = make_spec(self.dataset, self.seed, self.alternative, self.keep_distribution)
        plan = contiguous_ranges(self.n_permutations, self.shard_count, self.shard_size)
        merged = MergedStatistics()
        chunk_count = 0
        completed_shards = 0
        stopped = False
        stop_reason: str | None = None

        pool: mp.pool.Pool | None = None
        if self.workers > 1 and self.parallel_processes:
            context = mp.get_context("fork")
            pool = context.Pool(processes=self.workers, initializer=_init_worker, initargs=(spec,))

        try:
            for shard_id, (shard_start, shard_end) in enumerate(plan):
                worker_chunks = split_range_for_workers(shard_start, shard_end, self.workers)
                tasks = [
                    (chunk_id, chunk_start, chunk_end)
                    for chunk_id, (chunk_start, chunk_end) in enumerate(worker_chunks, start=chunk_count)
                ]
                if pool is not None:
                    parts = list(pool.map(_evaluate_chunk, tasks))
                else:
                    parts = [
                        evaluate_range(spec, task_shard_id, task_start, task_end)
                        for task_shard_id, task_start, task_end in tasks
                    ]
                for part in parts:
                    merged.add(part)
                chunk_count += len(parts)
                completed_shards += 1

                if self.early_config.enabled:
                    extreme = merged.count_for_alternative(self.alternative)
                    should_stop, reason, _ = self.early_config.evaluate(extreme, merged.evaluated)
                    if should_stop:
                        stopped = True
                        stop_reason = reason
                        break
        finally:
            if pool is not None:
                pool.close()
                pool.join()

        if not stopped and self.early_config.enabled:
            stop_reason = "requested_budget_exhausted"
        return self._result_from_merged(
            merged,
            requested=self.n_permutations,
            planned_shards=len(plan),
            completed_shards=completed_shards,
            chunk_count=chunk_count,
            stopped=stopped,
            stop_reason=stop_reason,
            started=started,
            correction="plus_one_(k+1)/(B+1)",
        )

    def _run_exhaustive(self, started: float) -> PermutationResult:
        from .reference import exhaustive_two_group

        if self.dataset.n_groups != 2:
            raise InvalidParameterError("exhaustive enumeration currently supports exactly two groups")
        merged = exhaustive_two_group(
            self.dataset,
            self.alternative,
            keep_distribution=self.keep_distribution,
        )
        total = merged.evaluated
        return self._result_from_merged(
            merged,
            requested=total,
            planned_shards=1,
            completed_shards=1,
            chunk_count=1,
            stopped=False,
            stop_reason="exhaustive_enumeration",
            started=started,
            correction="exhaustive_enumeration",
        )


def permutation_test(
    groups_or_x: Any = None,
    second: Any = None,
    *,
    groups: Any = None,
    values: Sequence[float] | None = None,
    labels: Sequence[Any] | None = None,
    dataset: Dataset | None = None,
    group_order: Sequence[Any] | None = None,
    statistic: str | None = None,
    alternative: str = "two-sided",
    n_permutations: int = 10_000,
    seed: int | str | bytes | bytearray = 20261210,
    workers: int = 1,
    shard_count: int | None = None,
    shard_size: int | None = None,
    early_stop: EarlyStopConfig | Mapping[str, Any] | bool | None = None,
    confidence_level: float = 0.95,
    ci_method: str = "wilson",
    keep_distribution: bool = False,
    plus_one: bool = True,
    quantile_method: str = "linear",
    exhaustive: bool = False,
    parallel_processes: bool = True,
    input_format: str = "auto",
) -> PermutationResult:
    """Run a reproducible permutation test.

    Common call styles::

        permutation_test({"control": [1, 2], "treatment": [3, 4]})
        permutation_test([1, 2, 3], [4, 5, 6])                # two samples
        permutation_test(values=[1, 2], labels=["a", "b"])   # long format
        permutation_test(groups={"a": [...], "b": [...]})
    """
    if dataset is None:
        if groups is not None or values is not None or labels is not None:
            dataset = parse_groups(
                groups, values, labels, group_order=group_order, statistic=statistic
            )
        elif groups_or_x is None:
            raise InvalidParameterError("provide group samples, a mapping, or values=/labels=")
        elif isinstance(groups_or_x, Dataset):
            dataset = groups_or_x
        elif isinstance(groups_or_x, Mapping):
            dataset = parse_groups(groups_or_x, statistic=statistic)
        elif second is not None:
            if input_format == "long":
                dataset = parse_groups(None, groups_or_x, second, statistic=statistic)
            elif input_format == "two_samples":
                dataset = parse_groups([groups_or_x, second], statistic=statistic)
            else:
                label_like = any(
                    value is None or isinstance(value, (str, bytes, bytearray, bool))
                    for value in second
                )
                if label_like and len(groups_or_x) == len(second):
                    dataset = parse_groups(None, groups_or_x, second, statistic=statistic)
                else:
                    dataset = parse_groups([groups_or_x, second], statistic=statistic)
        else:
            dataset = parse_groups(groups_or_x, statistic=statistic)

    tester = PermutationTester(
        dataset=dataset,
        statistic=statistic,
        alternative=alternative,
        n_permutations=n_permutations,
        seed=seed,
        workers=workers,
        shard_count=shard_count,
        shard_size=shard_size,
        early_stop=early_stop,
        confidence_level=confidence_level,
        ci_method=ci_method,
        keep_distribution=keep_distribution,
        plus_one=plus_one,
        quantile_method=quantile_method,
        exhaustive=exhaustive,
        parallel_processes=parallel_processes,
    )
    return tester.run()


def permutation_pvalue(*args: Any, **kwargs: Any) -> float:
    """Convenience wrapper returning only the reproducible p-value."""
    return permutation_test(*args, **kwargs).p_value


# Readable aliases for callers that prefer an explicit action name.
run_permutation_test = permutation_test
perm_test = permutation_test
PermutationTest = PermutationTester
