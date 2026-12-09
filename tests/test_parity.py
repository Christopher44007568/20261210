"""Differential parity: native scanner vs the independent naive reference."""
import random
import unittest

import _paths  # noqa: F401  (sys.path setup)

from multiscan import Scanner, reference_scan


def native_tuples(patterns, data, ignore_case=False):
    with Scanner(patterns, ignore_case=ignore_case) as sc:
        return [tuple(h) for h in sc.scan(data)]


def assert_parity(testcase, patterns, data, ignore_case=False):
    got = native_tuples(patterns, data, ignore_case)
    expected = reference_scan(patterns, data, default_ignore_case=ignore_case)
    if got != expected:
        first = next((i for i, (g, e) in enumerate(zip(got, expected)) if g != e),
                     min(len(got), len(expected)))
        testcase.fail(
            f"parity mismatch\npatterns={patterns!r}\ndata={data!r}\n"
            f"lengths got={len(got)} ref={len(expected)} first_index={first}\n"
            f"got[{first}:{first+8}]={got[first:first+8]}\n"
            f"exp[{first}:{first+8}]={expected[first:first+8]}"
        )


class StructuredCases(unittest.TestCase):
    def test_longest_first_at_same_start(self):
        # At offset 0 all three patterns match; longest must come first.
        patterns = [b"a", b"ab", b"abc"]
        assert_parity(self, patterns, b"abc")
        self.assertEqual(native_tuples(patterns, b"abc"),
                         [(2, 0, 3), (1, 0, 2), (0, 0, 1)])

    def test_overlapping_runs(self):
        patterns = [b"a", b"aa", b"aaa", b"aaaa"]
        assert_parity(self, patterns, b"aaaaa")
        # Every start 0..4 for "a"; canonical order groups by start then len.
        got = native_tuples(patterns, b"aaaaa")
        self.assertEqual(len(got), 14)
        self.assertEqual(got[0], (3, 0, 4))  # longest at start 0 first

    def test_cross_pattern_overlap(self):
        patterns = [b"abc", b"bcd", b"cde", b"abcd", b"bcde"]
        assert_parity(self, patterns, b"abcde")

    def test_duplicate_patterns_keep_distinct_ids(self):
        patterns = [b"ab", b"ab", b"ab"]
        got = native_tuples(patterns, b"abab")
        # Two positions; at each start ids 0,1,2 in id order (same length).
        self.assertEqual(got, [
            (0, 0, 2), (1, 0, 2), (2, 0, 2),
            (0, 2, 4), (1, 2, 4), (2, 2, 4),
        ])

    def test_case_modes_mixed(self):
        patterns = [b"ABC", (b"abc", "i"), b"abc", (b"XyZ", True)]
        assert_parity(self, patterns, b"abc ABC xyz XYZ AbC")

    def test_ascii_case_fold_is_byte_only(self):
        # High bytes must not be folded or reinterpreted as Unicode.
        patterns = [(b"caf\xc3\xa9", "i")]  # ASCII-insensitive: high bytes exact
        assert_parity(self, patterns, "café CAFÉ caf\xc3\xa9".encode())
        # The uppercase UTF-8 form (c3 89) does NOT match lowercase (c3 a9).
        self.assertEqual(native_tuples(patterns, "CAFÉ".encode()), [])
        # Pure ASCII case folding still works.
        self.assertEqual(native_tuples([(b"cafe", "i")], b"CAFE"),
                         [(0, 0, 4)])

    def test_binary_nul_and_high_bytes(self):
        patterns = [b"\x00", b"\x00\x00", b"\xff\xfe", b"\x80\x81\x82"]
        data = b"\x00\x00\x00\xff\xfe\x80\x81\x82\x00"
        assert_parity(self, patterns, data)

    def test_empty_pattern(self):
        assert_parity(self, [b""], b"abc")
        self.assertEqual(native_tuples([b""], b"ab"),
                         [(0, 0, 0), (0, 1, 1), (0, 2, 2)])
        assert_parity(self, [b"", b"a", b""], b"a")

    def test_empty_input(self):
        assert_parity(self, [b"a", b"abc"], b"")
        assert_parity(self, [b""], b"")

    def test_single_byte_alphabet_all_patterns(self):
        patterns = [bytes([c]) * L for L in range(1, 9) for c in (0x61, 0x41)]
        assert_parity(self, patterns, b"a" * 64 + b"A" * 64)


class ExhaustiveTinyAlphabet(unittest.TestCase):
    """Sweep every short data string against a rich tiny-alphabet set."""

    def test_all_strings_length_0_to_8(self):
        alphabet = b"ab"
        patterns = [b""]
        for length in range(1, 5):
            for value in range(1 << length):
                patterns.append(bytes(alphabet[(value >> j) & 1]
                                     for j in range(length)))
        # Add duplicates and mixed case modes on a couple of variants.
        patterns += [b"a", b"ab", (b"A", "i"), (b"AB", "i")]
        for length in range(0, 9):
            for value in range(1 << length):
                data = bytes(alphabet[(value >> j) & 1] for j in range(length))
                assert_parity(self, patterns, data)


class RandomizedFuzz(unittest.TestCase):
    SEEDS = (11, 22, 33, 44, 55)

    def test_many_random_cases(self):
        alphabets = [b"ab", b"abc", b"abcd", b"ab01", b"abcABC",
                     bytes(range(8)), bytes([0, 1, 127, 128, 255])]
        total = 0
        for seed in self.SEEDS:
            rnd = random.Random(seed)
            for _ in range(220):
                alpha = rnd.choice(alphabets)
                npat = rnd.randint(1, 45)
                patterns = []
                for _ in range(npat):
                    length = rnd.randint(0, 10)
                    text = bytes(rnd.choice(alpha) for _ in range(length))
                    roll = rnd.random()
                    if roll < 0.25:
                        patterns.append((text, rnd.choice([0, 1, True, False,
                                                            "i", "s"])))
                    else:
                        patterns.append(text)
                dlen = rnd.randint(0, 400)
                data = bytes(rnd.choice(alpha) for _ in range(dlen))
                assert_parity(self, patterns, data)
                total += 1
        self.assertGreater(total, 1000)

    def test_large_random_cases(self):
        rnd = random.Random(20261210)
        for t in range(12):
            alpha = b"abcdefghijklmnopqrstuvwxyz0123456789"
            npat = rnd.randint(50, 300)
            patterns = []
            for _ in range(npat):
                length = rnd.randint(1, 24)
                patterns.append(bytes(rnd.choice(alpha) for _ in range(length)))
            data = bytes(rnd.choice(alpha) for _ in range(rnd.randint(20_000, 60_000)))
            assert_parity(self, patterns, data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
