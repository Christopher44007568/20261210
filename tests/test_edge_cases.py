"""Edge-case behaviour: empty inputs, permutations, empty clusters,
duplicate points, and missing items."""

import pytest

from cluster_compare import (
    PartitionInputError,
    adjusted_mutual_information,
    adjusted_rand_index,
    compare,
    contingency_table,
)


def test_empty_label_sets_are_a_perfect_match():
    result = compare([], [])
    assert result.n_samples == 0
    assert result.ari == 1.0
    assert result.ami == 1.0
    assert result.contingency.cells == {}


def test_empty_mappings_are_a_perfect_match():
    result = compare({}, {})
    assert result.ari == 1.0
    assert result.ami == 1.0


def test_label_name_permutation_is_irrelevant():
    a = ["cat", "cat", "dog", "dog", "fish"]
    b = [7, 7, 9, 9, -3]
    assert adjusted_rand_index(a, b) == 1.0
    assert adjusted_mutual_information(a, b) == 1.0
    # Renaming labels on one side only must not change anything.
    b2 = ["x", "x", "y", "y", "z"]
    assert adjusted_rand_index(a, b2) == 1.0


def test_all_identical_clusters_are_not_random_agreement():
    # Both partitions put every sample in a single cluster: perfect
    # agreement, not "random" (0.0).
    a = [0] * 50
    b = ["only-cluster"] * 50
    assert adjusted_rand_index(a, b) == 1.0
    assert adjusted_mutual_information(a, b) == 1.0


def test_identical_partitions_score_exactly_one():
    import random

    rng = random.Random(9)
    for n, k in [(1000, 1), (1000, 2), (1000, 500), (7, 7)]:
        a = [rng.randrange(k) for _ in range(n)]
        assert adjusted_rand_index(a, list(a)) == 1.0
        assert adjusted_mutual_information(a, list(a)) == 1.0
        # Renamed copy is still the same partition.
        renamed = [f"cluster-{x}" for x in a]
        assert adjusted_rand_index(a, renamed) == 1.0
        assert adjusted_mutual_information(a, renamed) == 1.0


def test_trivial_vs_split_partition_scores_zero():
    a = [0, 0, 0, 0]
    b = [0, 1, 2, 3]
    assert adjusted_rand_index(a, b) == 0.0
    assert adjusted_mutual_information(a, b) == 0.0


def test_empty_clusters_contribute_no_members():
    clusters = [{1, 2}, set(), {3, 4}, []]
    other = ["a", "a", "b", "b"]
    table = contingency_table(clusters, {1: "a", 2: "a", 3: "b", 4: "b"})
    assert table.n == 4
    assert sum(table.row_margins) == 4
    # The two empty clusters left no trace: only two non-empty clusters.
    assert table.n_rows == 2
    result = compare(clusters, {1: "a", 2: "a", 3: "b", 4: "b"})
    assert result.ari == 1.0
    assert result.ami == 1.0
    # Cross-check against the equivalent positional form.
    assert adjusted_rand_index(clusters, {1: "a", 2: "a", 3: "b", 4: "b"}) == (
        adjusted_rand_index([0, 0, 1, 1], other)
    )


def test_duplicate_points_inside_a_cluster_are_counted_once():
    with_dupes = [[1, 1, 2, 2, 2], [3]]
    without_dupes = [[1, 2], [3]]
    labels = {1: "x", 2: "x", 3: "y"}
    assert contingency_table(with_dupes, labels).cells == contingency_table(
        without_dupes, labels
    ).cells
    assert compare(with_dupes, labels).n_samples == 3


def test_sample_in_two_clusters_is_rejected():
    with pytest.raises(PartitionInputError):
        compare([[1, 2], [2, 3]], {1: "a", 2: "a", 3: "b"})


def test_missing_items_are_excluded_and_reported():
    a = {f"s{i}": i % 3 for i in range(100)}
    b = {f"s{i}": (i + 1) % 3 for i in range(40, 140)}
    result = compare(a, b)
    assert result.n_samples == 60
    assert result.dropped_a == 40
    assert result.dropped_b == 40
    # Deleting samples must not change the counts of the remaining ones:
    # comparing only the shared ids directly must give the same table.
    shared = {f"s{i}" for i in range(40, 100)}
    a2 = {k: v for k, v in a.items() if k in shared}
    b2 = {k: v for k, v in b.items() if k in shared}
    assert contingency_table(a, b).cells == contingency_table(a2, b2).cells


def test_deleting_or_duplicating_samples_does_not_change_counts():
    base_a = {i: i % 4 for i in range(200)}
    base_b = {i: (i * 7) % 4 for i in range(200)}
    full = contingency_table(base_a, base_b)
    # Delete a sample from one side only.
    shrunk_b = {k: v for k, v in base_b.items() if k != 5}
    partial = contingency_table(base_a, shrunk_b)
    removed_key = (
        full.row_labels.index(base_a[5]),
        full.col_labels.index(base_b[5]),
    )
    for key, count in partial.cells.items():
        expected = full.cells[key] - (1 if key == removed_key else 0)
        assert count == expected
    assert partial.n == full.n - 1
    # Duplicate the same id->label assignment: dict semantics count it once.
    dup_b = dict(base_b)
    dup_b[7] = base_b[7]
    assert contingency_table(base_a, dup_b).cells == full.cells


def test_mismatched_positional_lengths_are_rejected():
    with pytest.raises(PartitionInputError):
        compare([0, 1, 0], [0, 1])


def test_mixed_input_forms_are_rejected():
    with pytest.raises(PartitionInputError):
        compare([0, 1, 0], {0: 0, 1: 1, 2: 0})


def test_mixed_labels_and_clusters_are_rejected():
    with pytest.raises(PartitionInputError):
        compare([["a"], "b"], [[0], [1]])


def test_single_sample():
    result = compare(["only"], [42])
    assert result.ari == 1.0
    assert result.ami == 1.0


def test_generator_inputs_are_accepted():
    a = (i % 2 for i in range(10))
    b = (i % 2 for i in range(10))
    assert adjusted_rand_index(a, b) == 1.0


def test_results_are_not_rounded():
    # A case whose ARI is a non-terminating decimal; the result must keep
    # full float precision (no rounding that could hide differences).
    a = [0, 0, 0, 1, 1, 2]
    b = [0, 1, 1, 2, 2, 2]
    value = adjusted_rand_index(a, b)
    assert value != round(value, 6)
    assert abs(value - adjusted_rand_index(b, a)) == 0.0
