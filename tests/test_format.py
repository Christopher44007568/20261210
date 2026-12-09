import math
import unittest

from stochround.format import LPFormat, bits_to_f64, f64_to_bits
from stochround.prng import counter_word


class TestFormat(unittest.TestCase):
    def test_grid_roundtrip_and_on_grid(self):
        for m in (10, 16, 23, 52):
            fmt = LPFormat(m)
            for value in (0.0, 1.0, -1.0, 0.37, 12.5, -0.001, 1e-6, 1e3):
                rounded = fmt.truncate_scalar(value)
                self.assertTrue(fmt.is_on_grid(rounded), (m, value, rounded))

    def test_truncation_clears_low_bits(self):
        fmt = LPFormat(10)
        x = 1.23456789
        b = f64_to_bits(x)
        out = fmt.truncate_scalar(x)
        self.assertEqual(f64_to_bits(out), fmt.round_bits_truncate(b))
        self.assertEqual(f64_to_bits(out) & fmt.low_mask, 0)
        self.assertLessEqual(abs(out), abs(x) + 1e-12)

    def test_stochastic_round_is_unbiased_on_a_fixed_fraction(self):
        fmt = LPFormat(16)
        target = 1.0 + 0.37 * fmt.grid_spacing(1.0)
        total = 0.0
        trials = 40000
        for i in range(trials):
            word = counter_word(11, 0, i)
            total += fmt.round_scalar(target, word)
        mean = total / trials
        self.assertAlmostEqual(mean, target, delta=2e-5)

    def test_stochastic_decision_matches_integer_rule(self):
        fmt = LPFormat(12)
        value = -2.5
        bits = f64_to_bits(value)
        for i in range(2000):
            word = counter_word(5, i, 11) & fmt.low_mask
            expected = bits_to_f64(fmt.round_bits_stochastic(bits, word))
            self.assertEqual(fmt.round_scalar(value, word), expected)

    def test_signed_symmetry(self):
        fmt = LPFormat(14)
        for value in (0.42, 1.7, -3.3, 100.25):
            for i in range(200):
                word = counter_word(7, 3, i)
                pos = fmt.round_scalar(abs(value), word)
                neg = fmt.round_scalar(-abs(value), word)
                self.assertEqual(neg, -pos)

    def test_special_values_passthrough(self):
        fmt = LPFormat(16)
        for special in (0.0, -0.0, math.inf, -math.inf, math.nan):
            if math.isnan(special):
                self.assertTrue(math.isnan(fmt.round_scalar(special, 123)))
            else:
                self.assertEqual(fmt.round_scalar(special, 123), special)

    def test_invalid_width(self):
        with self.assertRaises(ValueError):
            LPFormat(0)
        with self.assertRaises(ValueError):
            LPFormat(53)


if __name__ == "__main__":
    unittest.main()
