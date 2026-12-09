"""The five adversarial categories called out in the task statement.

Empty strings, long common prefixes, binary input, tied optimal paths and
extreme length gaps must all return stable (score, end) values that agree
with the independent reference.
"""

import unittest

import _bootstrap  # noqa: F401

from editbatch import batch_score, score_pair, batch_substring_score
from editbatch.reference import (
    prefix_end_naive,
    prefix_end_rolling_naive,
    substring_end_naive,
)
from editbatch import levenshtein


class EmptyStringTests(unittest.TestCase):
    def test_empty_matrix(self):
        cases = [
            (b"", b""),
            (b"", b"abc"),
            (b"", b"\x00\x01\x02"),
            (b"abc", b""),
            (b"\xff\xfe", b""),
        ]
        got = batch_score(cases)
        expected = [prefix_end_naive(a, b) for a, b in cases]
        self.assertEqual([(r.score, r.end) for r in got], expected)
        # Hand-pinned stable values for the primary contract.
        self.assertEqual((got[0].score, got[0].end), (0, 0))
        self.assertEqual((got[1].score, got[1].end), (0, 0))
        self.assertEqual((got[2].score, got[2].end), (0, 0))
        self.assertEqual((got[3].score, got[3].end), (3, 0))
        self.assertEqual((got[4].score, got[4].end), (2, 0))

    def test_empty_query_substring(self):
        self.assertEqual(
            (batch_substring_score([(b"", b"xyz")])[0].score,
             batch_substring_score([(b"", b"xyz")])[0].end),
            (0, 0),
        )


class LongCommonPrefixTests(unittest.TestCase):
    def test_hand_pinned_coordinate_remap(self):
        # LCP = b"abc" (L=3). Stripped query b"def" has its best stripped
        # endpoint at 0 (cost 3), so the original end must be L + 0 = 3,
        # never 0 (the common-prefix coordinate must be added back).
        result = score_pair(b"abcdef", b"abcXYZ")
        self.assertEqual((result.score, result.end), (3, 3))

    def test_query_is_exact_prefix_of_target(self):
        prefix = b"a" * 5000
        target = prefix + b"tail-bytes"
        result = score_pair(prefix, target)
        self.assertEqual((result.score, result.end), (0, 5000))

    def test_target_is_exact_prefix_of_query(self):
        prefix = b"b" * 4000
        query = prefix + b"extra-query"
        result = score_pair(query, prefix)
        self.assertEqual(result.score, len(b"extra-query"))
        self.assertEqual(result.end, 4000)

    def test_long_prefix_with_tail_mutations_matches_oracle(self):
        lcp_length = 3000
        common = bytes((i * 37 + 5) & 0xFF for i in range(lcp_length))
        query = common + b"xyz" + bytes([0, 255, 128])
        target = common + b"xyw" + b"margin" + bytes([9, 9])
        got = score_pair(query, target)
        expected = prefix_end_rolling_naive(query, target)
        self.assertEqual((got.score, got.end), expected)
        self.assertGreaterEqual(got.end, lcp_length)

    def test_very_long_identical_prefix(self):
        data = b"q" * 200000
        result = score_pair(data, data + b"rest")
        self.assertEqual((result.score, result.end), (0, 200000))


class BinaryInputTests(unittest.TestCase):
    def test_all_byte_values_passthrough(self):
        full = bytes(range(256))
        result = score_pair(full, full)
        self.assertEqual((result.score, result.end), (0, 256))

    def test_nul_bytes_are_not_c_string_truncated(self):
        result = score_pair(b"\x00\x00\x00", b"\x00\x00\x01")
        # Two NUL bytes match the target prefix. The remaining query NUL can
        # be deleted (endpoint 2, cost 1) or substituted with 0x01 (endpoint
        # 3, cost 1); the documented earliest-end tie rule selects end 2.
        self.assertEqual((result.score, result.end), (1, 2))
        result2 = score_pair(b"\x00\xff\x00", b"\x00\xfe\x00")
        self.assertEqual(result2.score, 1)

    def test_binary_batch_matches_oracle(self):
        pairs = [
            (bytes(range(0, 32)), bytes(range(1, 33))),
            (b"\xff" * 100, b"\xff" * 99 + b"\x00"),
            (bytes([0, 1, 2, 3, 255]), bytes([0, 1, 2, 4, 254])),
        ]
        got = batch_score(pairs)
        for pair, result in zip(pairs, got):
            self.assertEqual((result.score, result.end),
                             prefix_end_naive(*pair))

    def test_str_is_utf8_but_bytes_are_verbatim(self):
        # "é" is U+00E9 -> UTF-8 two bytes 0xC3 0xA9.
        result = score_pair("\u00e9", "\u00e9")
        self.assertEqual((result.score, result.end), (0, 2))
        # The same numeric bytes compare byte-wise.
        self.assertEqual(score_pair(b"\xc3\xa9", b"\xc3\xa9").end, 2)


class TiedOptimalPathTests(unittest.TestCase):
    def test_prefix_tie_earliest_end_rule(self):
        # For (b"a", b"ba") endpoints k=0,1,2 all have score 1:
        #   k=0: delete the query (cost 1)
        #   k=1: substitute a->b (cost 1)
        #   k=2: insert b then match a (cost 1)
        # The stable rule picks the earliest endpoint -> end 0.
        result = score_pair(b"a", b"ba")
        self.assertEqual((result.score, result.end), (1, 0))

    def test_prefix_tie_between_two_later_endpoints(self):
        # A=b"ab"; scan endpoints and pin a tie where k=0 is worse.
        # Oracle defines the rule; this case is additionally hand checked
        # below against the full DP row.
        a, b = b"ab", b"xaby"
        expected = prefix_end_naive(a, b)
        result = score_pair(a, b)
        self.assertEqual((result.score, result.end), expected)
        last_row = _final_row(a, b)
        minima = [k for k, value in enumerate(last_row)
                  if value == min(last_row)]
        self.assertEqual(result.end, minima[0])

    def test_substring_tie_picks_first_occurrence_end(self):
        # b"xaxa" contains b"a" at offsets [1:2] (exclusive end 2) and
        # [3:4] (exclusive end 4); the earliest minimizing column wins.
        result = batch_substring_score([(b"a", b"xaxa")])[0]
        self.assertEqual((result.score, result.end), (0, 2))
        self.assertEqual(substring_end_naive(b"a", b"xaxa"), (0, 2))
        # In b"ababa" the first 'a' is at offset 0 -> exclusive end 1.
        result2 = batch_substring_score([(b"a", b"ababa")])[0]
        self.assertEqual((result2.score, result2.end), (0, 1))

    def test_ties_are_stable_across_repeats_and_threads(self):
        pairs = [
            (b"a", b"ba"),
            (b"ab", b"xaby"),
            (b"abc", b"xabcy"),
            (b"\x01", b"\x01\x01\x01"),
            (b"\x00\x00\x00", b"\x00\x00\x01"),
        ] * 8
        serial = batch_score(pairs, threads=1)
        parallel = batch_score(pairs, threads=4)
        self.assertEqual([tuple(r) for r in serial],
                         [tuple(r) for r in parallel])
        again = batch_score(pairs, threads=2)
        self.assertEqual([tuple(r) for r in serial],
                         [tuple(r) for r in again])


class ExtremeLengthGapTests(unittest.TestCase):
    def test_short_query_huge_target(self):
        query = b"z" * 6
        target = (b"a" * 400_000) + b"z" * 6 + (b"a" * 400_000)
        # Prefix-end semantics cannot reach a match buried after a long
        # mismatching prefix for free; it agrees with the rolling oracle and
        # keeps the earliest endpoint tie rule.
        prefix_result = score_pair(query, target)
        self.assertEqual(
            (prefix_result.score, prefix_result.end),
            prefix_end_rolling_naive(query, target),
        )
        # The fuzzy-substring mode locates the buried exact run and reports
        # its exclusive end offset.
        window_result = batch_substring_score([(query, target)])[0]
        self.assertEqual((window_result.score, window_result.end),
                         (0, 400_006))

    def test_tiny_query_million_byte_target_no_match(self):
        query = b"\x00\x01\x02\x03\x04"
        target = bytes((i * 1103515245 + 12345) & 0xFF
                       for i in range(1_000_000))
        result = score_pair(query, target)
        expected = prefix_end_rolling_naive(query, target)
        self.assertEqual((result.score, result.end), expected)
        self.assertGreaterEqual(result.score, 1)

    def test_long_query_tiny_target_other_orientation(self):
        query = bytes((i * 7 + 1) & 0xFF for i in range(30_000))
        target = b"\x10\x20\x30\x40\x50\x60"
        result = score_pair(query, target)
        expected = prefix_end_rolling_naive(query, target)
        self.assertEqual((result.score, result.end), expected)

    def test_length_gap_lower_bound(self):
        # The score can never be below the length difference.
        query = b"a" * 10
        target = b"b" * 100_000
        result = score_pair(query, target)
        # The per-endpoint lower bound is |len(query) - end|.
        self.assertGreaterEqual(
            result.score, abs(len(query) - result.end))
        expected = prefix_end_rolling_naive(query, target)
        self.assertEqual((result.score, result.end), expected)
        # Plain full Levenshtein: all characters differ, so the optimum is
        # 10 substitutions plus 99,990 insertions = 100,000 (the raw length
        # gap 99,990 is only the indel lower bound when matches are free).
        self.assertEqual(levenshtein(query, target), 100_000)
        self.assertEqual(
            levenshtein(b"a" * 10, b"a" * 100_000), 99_990)


def _final_row(a: bytes, b: bytes):
    """Return the final DP row of the full-matrix prefix DP (test helper)."""
    previous = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        current = [i] + [0] * len(b)
        ai = a[i - 1]
        for j in range(1, len(b) + 1):
            current[j] = min(
                previous[j - 1] + (0 if ai == b[j - 1] else 1),
                previous[j] + 1,
                current[j - 1] + 1,
            )
        previous = current
    return previous


if __name__ == "__main__":
    unittest.main(verbosity=2)
