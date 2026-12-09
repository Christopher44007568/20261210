# 20261210

Repository initialized for 20261210.

## orderstat: exact batch order-statistics selection (C++17)

Header-only component that returns the elements sitting at requested sorted
positions of a large integer array, together with the full tie range of each
value — exactly matching a sort-then-index reference, without sorting.

### Algorithm

MSD radix select: each pass builds a 2^16-bucket histogram of the next
most-significant key digit (signed values are mapped to order-preserving
unsigned keys, so the full range including `min`/`max` extremes is handled
exactly). Ranks are grouped by bucket and narrowed recursively; small buckets
are collected into a bounded buffer and finished with `nth_element`/sort. A
min/max scan short-circuits all-duplicate scopes in a single pass.

- Exact: no approximate quantiles, no truncation, no value-range assumptions.
- Input is `const` and never modified; no state persists between calls.
- Extra memory: `O(threads * 2^16)` counters plus a collect buffer bounded by
  `min(n/8, 2^24)` elements — peak RSS measures ~1.01x the input array.
- Histogram/collect passes are parallelized with `std::thread`.

### API (`include/orderstat/select.hpp`)

```cpp
#include <orderstat/select.hpp>

std::vector<int32_t> data = ...;
std::vector<std::size_t> ranks = {0, data.size() / 2, data.size() - 1};

auto results = orderstat::select_orders(data, ranks);
// results[i].value       -> value at sorted position ranks[i] (0-based)
// results[i].ties.first  -> first sorted index holding that value
// results[i].ties.last   -> last  sorted index holding that value

auto median = orderstat::select_order(data, data.size() / 2);
```

- Empty rank list returns an empty result (even for empty input).
- Empty input with any rank, or any `rank >= n`, throws `std::out_of_range`.
- Null data pointer with `n > 0` throws `std::invalid_argument`.
- Works for all integral types up to 64 bits (`int16_t` … `uint64_t`).
- `orderstat::options{num_threads}` controls parallelism (0 = auto).

### Build & test

```sh
make            # builds build/test_correctness and build/benchmark
make test       # 900+ checks vs. sort-then-index reference
make bench      # default: n=1e8, int32
./build/benchmark --n 1000000000 --type i32   # 1e9 scale
```

CMake (`CMakeLists.txt`) provides the same targets where cmake is available.

### Measured (16-core x86-64, g++ 13, -O3)

| input            | select | full sort + pick | speedup | peak RSS      |
|------------------|--------|------------------|---------|---------------|
| 1e8 x int32      | 0.095s | 5.64s            | 59x     | 1.01x input   |
| 1e8 x int64      | 0.182s | 5.82s            | 32x     | 1.014x input  |
| 1e9 x int32      | 0.828s | 66.3s            | 80x     | 1.003x input  |

All runs verify value + tie ranges against the sorted reference, repeat calls
return identical results, and the input array is left unmodified.
