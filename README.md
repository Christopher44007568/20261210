# Streaming Mann-Whitney Rank-Sum Test

Two-sample Wilcoxon rank-sum (Mann-Whitney U) test built from an empty
repository for data that arrives in shards. Statistics, tie correction,
the Hodges-Lehmann shift interval and the significance decision are
bit-for-bit identical to sorting and testing the complete pooled sample in
one batch, regardless of block arrival order.

## Guarantees

- **Exact batch equivalence.** Each block becomes one sorted run; runs are
  merge-combined at finalize time. Merge is associative and commutative, so
  the final global order equals one full pooled sort, and average ranks are
  assigned in a single final tied scan. Block order cannot change any result.
- **Ties handled explicitly.** Average ranks are used inside every tie group;
  the asymptotic variance carries the standard tie correction
  `sum(t^3 - t)`. Ties are never split. An extra tie pass at finalize time is
  the accepted design; nothing is re-ranked incrementally.
- **Missing values are dropped, never zero.** `None` and `NaN` are counted in
  `Result.n_missing`; `missing="raise"` turns them into an error instead.
- **No dropped tail.** Every non-missing observation is retained through every
  merge; a final empty input raises `RankTestError`.
- **Degenerate groups are explicit.** A group with no valid observation, or an
  entirely empty input, raises `RankTestError`. All-constant / all-tied data
  yields zero corrected variance: `pvalue = NaN`, `reject = None`, NaN interval
  and a recorded warning instead of an unsupported significance claim.
- **Single-observation groups** are supported and cross-checked against the
  batch reference.
- **Linear memory.** Pairwise differences `x_i - y_j` are never materialized;
  order statistics for the interval are located by bisection over a monotone
  `O(nx log ny)` difference counter. Transient merge storage stays under 30%
  of the pooled sample footprint.

## Layout

- `src/rank_core.c` — C engine: sorted-run accumulation, balanced merge,
  tied-rank scan, exact difference counting, Hodges-Lehmann interval.
- `ranktest/engine_c.py` — ctypes binding (auto-builds the shared library).
- `ranktest/engine_py.py` — pure-Python engine with identical semantics, used
  automatically when no C compiler is available.
- `ranktest/api.py` — `MannWhitneyStream`, `mannwhitneyu`, `Result`.
- `ranktest/stats.py` — normal CDF/PPF and exact small-sample distribution.
- `tests/` — full test suite plus an independent complete-sort reference.
- `bench/benchmark.py` — speed and memory benchmark.

## Usage

```python
from ranktest import MannWhitneyStream

stream = MannWhitneyStream(alternative="two-sided", alpha=0.05)
for block in shards:                 # any arrival order
    stream.add_block(block.x, block.y)
result = stream.result()

print(result.pvalue, result.reject)
print(result.estimate, result.ci_low, result.ci_high)
```

One-shot form and a CLI are also available:

```python
from ranktest import mannwhitneyu
result = mannwhitneyu(x, y, alternative="greater")
```

```bash
python3 ranktest/cli.py data.csv -k 20
```

`Result` fields: `u_x`, `u_y`, `rank_sum_x`, `n1`, `n0`, `n_missing`,
`method` (`exact`/`asymptotic`), `z`, `pvalue`, `reject`, `estimate`,
`ci_low`, `ci_high`, `conf_level`, `has_ties`, `tie_term`, `degenerate`,
`warnings`.

## Inference

- Small samples (pooled size <= 50) without ties use the exact rank-sum
  distribution; larger or tied samples use the normal approximation with
  continuity correction and tie-corrected variance. Force either with
  `exact=True/False`.
- The shift estimate is the Hodges-Lehmann median of `x_i - y_j`. Exact and
  asymptotic interval indices follow the rank-sum null distribution; samples
  too small for an exact interval at the requested level return NaN bounds
  with a warning, matching R's behavior.

## Performance

Measured on this machine (`bench/benchmark.py`), C engine vs a same-language
complete `qsort` of every accumulated prefix:

| pooled N | blocks | core sort/merge speedup | merge buffer growth |
| --- | --- | --- | --- |
| 50,000 | 10 | ~4.1x | 10% |
| 100,000 | 20 | ~8x | 5% |
| 200,000 | 40 | ~16x | 2.5% |

A 2,000,000-observation run across 50 blocks finishes in about 1 second with
peak RSS around 155 MB versus a 32 MB pooled footprint (~18% growth).

## Testing

```bash
python3 -m unittest discover -s tests -v
python3 bench/benchmark.py -n 100000 -k 20
```

Tests assert equality with the independent full-sort reference across random
data, heavy ties, missing values, reversed and shuffled block orders,
single-observation groups, all-constant data and long sharded inputs, for
both the C and pure-Python engines.
