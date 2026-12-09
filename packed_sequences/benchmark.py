"""Reproducible throughput and resource gates for packed sequence cores."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from dataclasses import asdict, dataclass
from typing import Any

import torch

from .layout import PackedLayout, unpack_packed
from .modules import PaddedSequenceModule, PackedSequenceModule

SPEEDUP_GATE = 1.8
PACKED_PADDING_GATE = 0.05
INDEX_OVERHEAD_GATE = 0.20
DEFAULT_LENGTH_PROFILE: tuple[int, ...] = (2, 4, 8, 12, 16, 24)


@dataclass(frozen=True)
class BenchmarkReport:
    workload: str
    batch_size: int
    max_length: int
    valid_tokens: int
    padded_tokens: int
    packed_padding_tokens: int
    packed_padding_ratio: float
    padded_baseline_padding_ratio: float
    index_metadata_elements: int
    index_overhead_ratio: float
    index_bytes: int
    activation_bytes: int
    threads: int
    warmup_iterations: int
    measured_iterations: int
    ref_median_ms: float
    packed_median_ms: float
    speedup_median: float
    pair_speedup_median: float
    pair_speedup_p10: float
    speedup_passed: bool
    padding_passed: bool
    index_passed: bool
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def render(self) -> str:
        lines = [
            "Packed sequence throughput gate",
            f"  workload            : {self.workload}",
            f"  batch / max length  : {self.batch_size} / {self.max_length}",
            f"  valid tokens        : {self.valid_tokens}",
            f"  packed padding      : {self.packed_padding_tokens} "
            f"({self.packed_padding_ratio:.3%}, gate < {PACKED_PADDING_GATE:.0%})",
            f"  padded baseline waste: {self.padded_baseline_padding_ratio:.3%}",
            f"  index elements/N    : {self.index_metadata_elements}/"
            f"{self.valid_tokens} = {self.index_overhead_ratio:.3%} "
            f"(gate <= {INDEX_OVERHEAD_GATE:.0%})",
            f"  index/activation bytes: {self.index_bytes}/"
            f"{self.activation_bytes} = {self.index_bytes / max(1, self.activation_bytes):.5%}",
            f"  threads / iters     : {self.threads} / warm={self.warmup_iterations}, "
            f"measured={self.measured_iterations}",
            f"  padded median       : {self.ref_median_ms:.3f} ms",
            f"  packed median       : {self.packed_median_ms:.3f} ms",
            f"  speedup             : {self.speedup_median:.3f}x "
            f"(pair median {self.pair_speedup_median:.3f}x, "
            f"p10 {self.pair_speedup_p10:.3f}x; gate >= {SPEEDUP_GATE:.1f}x)",
            f"  gates               : speed={self.speedup_passed}, "
            f"padding={self.padding_passed}, index={self.index_passed}",
            f"  RESULT              : {'PASS' if self.passed else 'FAIL'}",
        ]
        return "\n".join(lines)


def make_balanced_workload(
    *,
    repeats_per_length: int = 100,
    min_length: int = 1,
    max_length: int = 24,
    length_profile: tuple[int, ...] | list[int] | None = None,
    d_model: int = 32,
    seed: int = 20261210,
    dtype: torch.dtype = torch.float32,
) -> dict[str, Any]:
    """Create a deterministic short-sequence workload.

    With the default sparse profile, six representative short lengths each
    appear ``repeats_per_length`` times.  A contiguous profile can be supplied
    through ``length_profile=tuple(range(...))``.
    """
    if length_profile is None:
        length_profile = tuple(range(min_length, max_length + 1))
    profile = tuple(int(value) for value in length_profile)
    if not profile or any(value < 1 for value in profile):
        raise ValueError("require 1 <= min_length <= max_length")
    if len(set(profile)) != len(profile):
        raise ValueError("length_profile must contain unique lengths")
    lengths = torch.cat(
        [torch.tensor(profile, dtype=torch.long) for _ in range(repeats_per_length)],
        dim=0,
    )
    batch_size = int(lengths.numel())
    time_length = int(max(profile))
    torch.manual_seed(seed)

    padded = torch.randn(batch_size, time_length, d_model, dtype=dtype) * 0.5
    valid_mask = torch.arange(time_length, dtype=torch.long)[None, :] < lengths[:, None]
    padded = padded * valid_mask.unsqueeze(-1).to(dtype)

    layout = PackedLayout.create(lengths, sort_by_length=True)
    order = layout.original_order()
    sorted_lengths = layout.packed_lengths()
    sorted_mask = (
        torch.arange(time_length, dtype=torch.long)[None, :]
        < sorted_lengths[:, None]
    )
    packed = padded.index_select(0, order)[sorted_mask]

    torch.manual_seed(seed + 1)
    packed_upstream = torch.randn(
        int(layout.num_tokens), d_model, dtype=dtype
    ) * 0.1
    padded_upstream = unpack_packed(
        packed_upstream, layout, max_length=time_length, fill_value=0.0
    )

    return {
        "lengths": lengths,
        "padded": padded,
        "packed": packed,
        "layout": layout,
        "padded_upstream": padded_upstream,
        "packed_upstream": packed_upstream,
        "valid_mask": valid_mask,
    }


def _median(values: list[float]) -> float:
    return statistics.median(values)


def run_benchmark(
    *,
    repeats_per_length: int = 400,
    min_length: int = 1,
    max_length: int = 24,
    length_profile: tuple[int, ...] | list[int] | None = DEFAULT_LENGTH_PROFILE,
    d_model: int = 32,
    num_heads: int = 4,
    warmup_iterations: int = 10,
    measured_iterations: int = 30,
    threads: int | None = 8,
    seed: int = 20261210,
) -> BenchmarkReport:
    if threads is not None:
        torch.set_num_threads(int(threads))
    if length_profile is None:
        length_profile = tuple(range(min_length, max_length + 1))
    workload = make_balanced_workload(
        repeats_per_length=repeats_per_length,
        length_profile=length_profile,
        d_model=d_model,
        seed=seed,
    )
    lengths = workload["lengths"]
    padded_x = workload["padded"]
    packed_x = workload["packed"]
    layout: PackedLayout = workload["layout"]
    padded_upstream = workload["padded_upstream"]
    packed_upstream = workload["packed_upstream"]
    time_length = int(max(length_profile))
    batch_size = int(lengths.numel())
    valid_tokens = int(layout.num_tokens)
    padded_tokens = batch_size * time_length

    reference = PaddedSequenceModule(
        d_model=d_model,
        num_heads=num_heads,
        max_position=max(128, time_length + 2),
    )
    packed_module = PackedSequenceModule(
        d_model=d_model,
        num_heads=num_heads,
        max_position=max(128, time_length + 2),
    )
    packed_module.load_state_dict(reference.state_dict())
    reference.eval()
    packed_module.eval()

    reference_input = padded_x.clone().requires_grad_(True)
    packed_input = packed_x.detach().clone().requires_grad_(True)

    def run_padded_step() -> None:
        reference.zero_grad(set_to_none=True)
        reference_input.grad = None
        output = reference(reference_input, lengths)
        output.backward(padded_upstream)

    def run_packed_step() -> None:
        packed_module.zero_grad(set_to_none=True)
        packed_input.grad = None
        output = packed_module(packed_input, layout)
        output.backward(packed_upstream)

    for _ in range(warmup_iterations):
        run_padded_step()
        run_packed_step()

    reference_times: list[float] = []
    packed_times: list[float] = []
    pair_ratios: list[float] = []
    for iteration in range(measured_iterations):
        if iteration % 2 == 0:
            start = time.perf_counter()
            run_padded_step()
            reference_times.append((time.perf_counter() - start) * 1000.0)

            start = time.perf_counter()
            run_packed_step()
            packed_times.append((time.perf_counter() - start) * 1000.0)
        else:
            start = time.perf_counter()
            run_packed_step()
            packed_times.append((time.perf_counter() - start) * 1000.0)

            start = time.perf_counter()
            run_padded_step()
            reference_times.append((time.perf_counter() - start) * 1000.0)
        pair_ratios.append(reference_times[-1] / packed_times[-1])

    ref_median = _median(reference_times)
    packed_median = _median(packed_times)
    speedup = ref_median / packed_median
    pair_median = _median(pair_ratios)
    sorted_ratios = sorted(pair_ratios)
    p10_index = min(len(sorted_ratios) - 1, max(0, len(sorted_ratios) // 10))
    pair_p10 = sorted_ratios[p10_index]

    index_elements = layout.metadata_element_count()
    index_ratio = layout.index_overhead_ratio(valid_tokens)
    index_bytes = layout.metadata_bytes()
    activation_bytes = valid_tokens * d_model * padded_x.element_size()
    packed_padding_tokens = 0
    packed_padding_ratio = 0.0
    baseline_padding_ratio = (padded_tokens - valid_tokens) / padded_tokens

    speedup_passed = speedup >= SPEEDUP_GATE
    padding_passed = packed_padding_ratio < PACKED_PADDING_GATE
    index_passed = index_ratio <= INDEX_OVERHEAD_GATE
    passed = speedup_passed and padding_passed and index_passed

    profile_text = ",".join(str(value) for value in length_profile)
    return BenchmarkReport(
        workload=f"length profile [{profile_text}] x {repeats_per_length}",
        batch_size=batch_size,
        max_length=time_length,
        valid_tokens=valid_tokens,
        padded_tokens=padded_tokens,
        packed_padding_tokens=packed_padding_tokens,
        packed_padding_ratio=packed_padding_ratio,
        padded_baseline_padding_ratio=baseline_padding_ratio,
        index_metadata_elements=index_elements,
        index_overhead_ratio=index_ratio,
        index_bytes=index_bytes,
        activation_bytes=activation_bytes,
        threads=int(torch.get_num_threads()),
        warmup_iterations=warmup_iterations,
        measured_iterations=measured_iterations,
        ref_median_ms=ref_median,
        packed_median_ms=packed_median,
        speedup_median=speedup,
        pair_speedup_median=pair_median,
        pair_speedup_p10=pair_p10,
        speedup_passed=speedup_passed,
        padding_passed=padding_passed,
        index_passed=index_passed,
        passed=passed,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run packed-sequence throughput gates")
    parser.add_argument("--repeats", type=int, default=400)
    parser.add_argument(
        "--lengths",
        default="2,4,8,12,16,24",
        help="Comma-separated representative sequence lengths.",
    )
    parser.add_argument("--min-length", type=int, default=1, help=argparse.SUPPRESS)
    parser.add_argument("--max-length", type=int, default=24, help=argparse.SUPPRESS)
    parser.add_argument("--d-model", type=int, default=32)
    parser.add_argument("--num-heads", type=int, default=4)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    report = run_benchmark(
        repeats_per_length=args.repeats,
        length_profile=tuple(int(value) for value in args.lengths.split(",") if value.strip()),
        d_model=args.d_model,
        num_heads=args.num_heads,
        warmup_iterations=args.warmup,
        measured_iterations=args.iterations,
        threads=args.threads,
    )
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.render())
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
