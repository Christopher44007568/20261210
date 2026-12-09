# 20261210

Repository initialized for 20261210.

## Dynamic Gradient Clipping (`dynamic_clipping/`)

Sharded-gradient dynamic clipping with a communication-optimized
implementation and a single-machine benchmark. Pure stdlib Python 3.

### Layout

- `dynamic_clipping/core.py` -- shared numerical core: float64/`math.fsum`
  statistics in fixed shard order (high dynamic range safe), rolling-median
  dynamic threshold, fresh-per-step clip scale, O(1) sanity checks.
- `dynamic_clipping/communicator.py` -- deterministic simulated collectives
  (`all_gather`, `all_reduce`) with byte and participation accounting.
- `dynamic_clipping/reference.py` -- baseline: all-gathers every shard's
  `(sumsq, count)` each step, O(S^2) floats.
- `dynamic_clipping/optimized.py` -- optimized: fuses the two sufficient
  statistics into one all-reduce, O(S) floats; scale recomputed locally and
  deterministically on every shard (no broadcast, no stale scale).
- `dynamic_clipping/workload.py` -- sharded workloads with an empty shard,
  zero-norm phases, magnitudes 1e-8..1e4, and a 5-step 1e6x outlier burst.
- `dynamic_clipping/benchmark.py` -- validation harness.
- `tests/test_dynamic_clipping.py` -- unit tests.

### Requirement mapping

- Per-step parameter deviation <= 1e-6: both clippers share one numerical
  core, so trajectories are bit-identical (benchmark reports 0.0).
- Normal elements never permanently shrunk by one anomaly: the threshold is
  `gamma * median(last 64 norms)`; a burst shorter than half the window does
  not move the median and is forgotten after the window. The benchmark
  verifies scales on all non-burst steps equal a no-burst counterfactual run.
- Effective-element counts consistent: finite non-zero elements counted by
  the same core in both implementations and cross-checked every step.
- Communication -40%: all-gather (S*(S-1)*2 floats) replaced by one fused
  all-reduce (2*(S-1)*2 floats); 75% at 8 shards. Gradients themselves stay
  sharded (ZeRO-style) and are never communicated by the module.
- Step time <= 1.2x: measured best-of-3 wall time ratio.
- Forbidden behaviors: outliers are scaled, never deleted (element counts
  and values verified); scales are pure functions of the current step's
  statistics (independently re-audited); empty/zero-norm shards participate
  in every collective (participation log audited).
- If trajectories diverge at any step, the benchmark declares the network
  savings VOID and fails.

### Run

```
python3 -m dynamic_clipping.benchmark          # human-readable report
python3 -m dynamic_clipping.benchmark --json   # machine-readable report
python3 -m unittest discover -s tests          # unit tests
```
