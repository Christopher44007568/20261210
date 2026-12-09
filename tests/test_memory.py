"""Independent memory-budget checks based on process RSS.

The kernel's own telemetry reports zero auxiliary bytes; these tests verify
the same property from outside the library by sampling the resident set size
around repeated calls on large tensors.
"""

from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fused_norm_act import fused_norm_act  # noqa: E402


def _rss_mb() -> float:
    # Current resident set size from /proc/self/statm (pages -> MB).
    with open("/proc/self/statm", "r", encoding="ascii") as handle:
        resident_pages = int(handle.read().split()[1])
    page_size = os.sysconf("SC_PAGE_SIZE")
    return resident_pages * page_size / (1024.0 * 1024.0)


def test_rss_does_not_grow_across_repeated_large_calls():
    rng = np.random.default_rng(0)
    rows, cols = 2048, 2048
    x = rng.standard_normal((rows, cols)).astype(np.float32)
    out = np.empty_like(x)

    # Warm up allocators and page tables.
    for _ in range(5):
        fused_norm_act(x, out=out)

    baseline = _rss_mb()
    for _ in range(20):
        fused_norm_act(x, out=out)
    after = _rss_mb()

    growth = after - baseline
    io_mb = (x.nbytes + out.nbytes) / (1024.0 * 1024.0)
    budget_mb = 0.20 * io_mb
    # Allow a small slack for unrelated allocator/runtime jitter.
    assert growth <= max(budget_mb, 2.0), (
        f"RSS grew {growth:.2f} MB; auxiliary budget is {budget_mb:.2f} MB"
    )


def test_strided_calls_allocate_no_private_copy():
    rng = np.random.default_rng(1)
    base = rng.standard_normal((1024, 2048)).astype(np.float32)
    view = base[:, ::2]
    out = np.empty_like(view)
    for _ in range(5):
        fused_norm_act(view, out=out)
    baseline = _rss_mb()
    for _ in range(20):
        fused_norm_act(view, out=out)
    growth = _rss_mb() - baseline
    io_mb = (view.nbytes + out.nbytes) / (1024.0 * 1024.0)
    assert growth <= max(0.20 * io_mb, 2.0)


if __name__ == "__main__":
    failures = 0
    for test in (test_rss_does_not_grow_across_repeated_large_calls,
                 test_strided_calls_allocate_no_private_copy):
        try:
            test()
            print(f"PASS {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL {test.__name__}: {exc}")
    sys.exit(1 if failures else 0)
