import itertools
import random
import unittest

from infostat import InformationStats, merge_counts, merge_shards


def build_shard(seed, records_per_shard=250):
    rng = random.Random(seed)
    shard = InformationStats(name=f"shard-{seed}")
    for _ in range(records_per_shard):
        shard.update(
            rng.randrange(15),
            rng.randrange(25),
            rng.randrange(1, 5),
        )
    return shard


class TestMergeOrderIndependence(unittest.TestCase):
    def setUp(self):
        self.shards = [build_shard(100 + i) for i in range(5)]
        self.expected_counts = {}
        for shard in self.shards:
            for key, count in shard.joint_counts.items():
                self.expected_counts[key] = self.expected_counts.get(key, 0) + count

    def test_all_permutations_produce_identical_reports(self):
        reference = merge_shards(self.shards).report().as_dict()
        self.assertEqual(dict(merge_shards(self.shards).joint_counts), self.expected_counts)
        for permutation in itertools.permutations(self.shards):
            merged = merge_shards(permutation)
            self.assertEqual(dict(merged.joint_counts), self.expected_counts)
            report = merged.report().as_dict()
            for key, value in reference.items():
                self.assertEqual(report[key], value, f"report section {key} differs for permutation")

    def test_merge_matches_single_stream(self):
        single = InformationStats()
        for shard in self.shards:
            for (x, y), count in shard.joint_counts.items():
                single.update(x, y, count)
        merged = merge_shards(self.shards)
        self.assertEqual(dict(merged.joint_counts), dict(single.joint_counts))
        self.assertAlmostEqual(merged.report().entropy_joint,
                               single.report().entropy_joint, places=15)
        self.assertAlmostEqual(merged.report().mutual_information,
                               single.report().mutual_information, places=15)

    def test_pairwise_tree_orders(self):
        rng = random.Random(9)
        leaves = [build_shard(500 + i, 40) for i in range(8)]
        expected = merge_shards(leaves).report()
        # Balanced tree merge in a fixed but different grouping.
        level = leaves[:]
        while len(level) > 1:
            next_level = []
            for i in range(0, len(level), 2):
                if i + 1 < len(level):
                    next_level.append(level[i] + level[i + 1])
                else:
                    next_level.append(level[i])
            level = next_level
        tree_report = level[0].report()
        self.assertAlmostEqual(tree_report.entropy_joint, expected.entropy_joint, places=14)
        self.assertAlmostEqual(tree_report.mutual_information, expected.mutual_information, places=14)

    def test_merge_snapshots_and_raw_maps(self):
        first = InformationStats()
        first.update("a", "x", 3)
        second = InformationStats()
        second.update("a", "x", 4)
        second.update("b", "y", 5)
        snapshot = first.snapshot()
        raw_map = {("b", "y"): 2}
        merged = merge_shards([snapshot, second, raw_map])
        self.assertEqual(merged.total, 3 + (4 + 5) + 2)
        self.assertEqual(merged.joint_counts[("a", "x")], 7)
        self.assertEqual(merged.joint_counts[("b", "y")], 7)

    def test_add_and_iadd_operators(self):
        left = InformationStats()
        left.update(1, 2, 2)
        right = InformationStats()
        right.update(1, 2, 5)
        combined = left + right
        self.assertIsNot(combined, left)
        self.assertEqual(combined.joint_counts[(1, 2)], 7)
        left += right
        self.assertEqual(left.joint_counts[(1, 2)], 7)

    def test_merge_counts_function_is_order_free(self):
        maps = [
            {("a", "x"): 1, ("b", "y"): 2},
            {("a", "x"): 3, ("c", "z"): 4},
        ]
        self.assertEqual(merge_counts(*maps), {("a", "x"): 4, ("b", "y"): 2, ("c", "z"): 4})
        self.assertEqual(merge_counts(maps[1], maps[0]), merge_counts(*maps))

    def test_merge_rejects_policy_mismatch(self):
        from infostat.core import POLICY_CATEGORY

        with self.assertRaises(ValueError):
            merge_shards([InformationStats(missing_policy="exclude"),
                          InformationStats(missing_policy=POLICY_CATEGORY)])

    def test_merge_rejects_bad_shard_type(self):
        with self.assertRaises(TypeError):
            merge_shards([object()])

    def test_merge_rejects_malformed_raw_map_key(self):
        with self.assertRaises(TypeError):
            merge_shards([{"not-a-pair": 1}])


if __name__ == "__main__":
    unittest.main()
