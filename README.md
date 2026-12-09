# cluster_compare

Robust comparison of two cluster label assignments (partitions) with the
two standard chance-adjusted agreement metrics:

- **ARI** — Adjusted Rand Index (Hubert & Arabie), computed with exact
  integer pair counts; only the final ratio is a float division.
- **AMI** — Adjusted Mutual Information (Vinh et al.), arithmetic-mean
  normalizer, hypergeometric expected MI.

Both match the scikit-learn reference implementation to better than
`1e-10` (ARI is bit-exact). No rounding is applied anywhere, so
limited precision can never hide a difference.

## Usage

```python
from cluster_compare import compare, adjusted_rand_index, adjusted_mutual_information

result = compare(["a", "a", "b"], [0, 0, 1])
result.ari          # 1.0
result.ami          # 1.0
result.n_samples    # 3
result.contingency  # sparse table: only non-empty combinations
```

### Accepted input forms

Each partition may be given as:

| Form | Example | Alignment |
|---|---|---|
| sequence of labels | `["a", "a", "b"]` | positional (equal length required) |
| mapping `id -> label` | `{"s1": "a", "s2": "b"}` | intersection of ids |
| sequence of clusters | `[{"s1", "s2"}, {"s3"}]` | intersection of ids |

Both partitions must use compatible forms (both positional, or both
id-keyed).

### Edge-case semantics

- **Empty label sets**: two empty partitions agree vacuously — ARI = AMI = 1.0.
- **Label names**: arbitrary hashables; any permutation of names leaves
  both metrics unchanged.
- **Empty clusters** (cluster-list input): allowed, contribute no
  members, and leave no trace in the contingency table.
- **Duplicate points**: a sample listed twice inside one cluster is
  counted once; a sample appearing in two different clusters raises
  `PartitionInputError`. Re-stating the same `id -> label` assignment
  never changes any count.
- **Missing items**: for id-keyed inputs, samples missing from either
  side are excluded from every count and reported as
  `result.dropped_a` / `result.dropped_b`; deleting a sample never
  changes the counts of the remaining ones.
- **Identical partitions** (including all-samples-in-one-cluster):
  exactly 1.0 for both metrics — never mistaken for random agreement.
  A trivial partition compared against a non-trivial one scores 0.0.

### Counting guarantees

- The contingency table is **sparse**: memory grows with the number of
  non-empty `(cluster_a, cluster_b)` combinations, never with the
  product of the cluster counts.
- All counts are exact Python integers; a verification pass checks that
  cells and margins sum to the sample count.

## Performance

Throughput exceeds **2,000,000 points/second** for the full comparison
(contingency + ARI + AMI); measured ~5.7M points/s with numpy and
~4.2M points/s in the pure-Python fallback on 2M points (128/96
clusters). The expected-MI sum evaluates only the significant part of
each hypergeometric support with a certified negligible tail
(`< 1e-24` mass dropped per margin pair), and identical margin pairs
are grouped. Run:

```bash
python3 benchmarks/benchmark.py
```

numpy is an optional accelerator (`pip install .[fast]`); every code
path has a pure-Python fallback with identical semantics.

## Tests

```bash
python3 -m pytest tests/
```

Covers edge cases (empty inputs, permutations, empty clusters,
duplicates, missing items), parity with scikit-learn below `1e-10`
(including the expected-MI core directly), backend agreement, sparse
memory scaling, and the 2M points/s throughput requirement.

## Layout

- `cluster_compare/_normalize.py` — input parsing and alignment
- `cluster_compare/_contingency.py` — sparse contingency table
- `cluster_compare/_metrics.py` — ARI, AMI, expected MI
- `tests/` — pytest suite
- `benchmarks/benchmark.py` — throughput benchmark
