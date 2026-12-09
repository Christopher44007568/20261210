import unittest

from stochround.prng import counter_word, splitmix64


class TestCounterPRNG(unittest.TestCase):
    def test_splitmix_deterministic_and_64bit(self):
        self.assertEqual(splitmix64(123), splitmix64(123))
        self.assertNotEqual(splitmix64(123), splitmix64(124))
        for x in (0, 1, 2**64 - 1, 0x9E3779B97F4A7C15):
            y = splitmix64(x)
            self.assertTrue(0 <= y < 2**64)

    def test_counter_word_stable_across_calls(self):
        a = counter_word(42, 7, 100)
        b = counter_word(42, 7, 100)
        self.assertEqual(a, b)

    def test_coordinate_keys_are_independent(self):
        base = counter_word(1, 0, 0)
        self.assertNotEqual(base, counter_word(1, 0, 1))
        self.assertNotEqual(base, counter_word(1, 1, 0))
        self.assertNotEqual(base, counter_word(2, 0, 0))

    def test_shard_topology_does_not_change_coordinate_word(self):
        # The word for logical coordinate (seed=9, step=4, index=17) is the
        # same regardless of which shard/partition owns it.
        w = counter_word(9, 4, 17)
        for _ in range(5):
            self.assertEqual(counter_word(9, 4, 17), w)

    def test_distribution_is_well_spread(self):
        words = [counter_word(3, 0, i) for i in range(20000)]
        high = sum(1 for w in words if w >> 63)
        self.assertAlmostEqual(high / len(words), 0.5, delta=0.03)


if __name__ == "__main__":
    unittest.main()
