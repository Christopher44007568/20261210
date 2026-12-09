"""Item-by-item parity between the C++ engine and the independent Python oracle.

Every generated pair is checked for all three native semantics:
prefix-end scoring (the delivered ``(score, end)`` contract), plain
Levenshtein and substring-end scoring.
"""

import random
import unittest

import _bootstrap  # noqa: F401  (sys.path setup)

from editbatch import (
    batch_levenshtein,
    batch_score,
    batch_substring_score,
)
from editbatch.reference import (
    levenshtein_naive,
    prefix_end_naive,
    substring_end_naive,
)


def all_strings(alphabet: bytes, max_len: int):
    """Yield every byte string over ``alphabet`` with length 0..max_len."""
    yield b""
    if max_len == 0:
        return
    previous = [b""]
    for _ in range(max_len):
        current = []
        for prefix in previous:
            for byte in alphabet:
                current.append(prefix + bytes([byte]))
        yield from current
        previous = current


class ExhaustiveParityTests(unittest.TestCase):
    def _check_pairs(self, pairs, label):
        expected_prefix = [prefix_end_naive(a, b) for a, b in pairs]
        expected_full = [levenshtein_naive(a, b) for a, b in pairs]
        expected_sub = [substring_end_naive(a, b) for a, b in pairs]

        got_prefix = batch_score(pairs)
        got_full = batch_levenshtein(pairs)
        got_sub = batch_substring_score(pairs)

        self.assertEqual(len(got_prefix), len(pairs), label)
        for index, ((a, b), ep, ef, es, gp, gf, gs) in enumerate(zip(
                pairs, expected_prefix, expected_full, expected_sub,
                got_prefix, got_full, got_sub)):
            self.assertEqual(
                (gp.score, gp.end), ep,
                msg=f"prefix mismatch [{label}] pair {index}: "
                    f"a={a!r} b={b!r} got={gp} expected={ep}",
            )
            self.assertEqual(
                gf, ef,
                msg=f"levenshtein mismatch [{label}] pair {index}: "
                    f"a={a!r} b={b!r} got={gf} expected={ef}",
            )
            self.assertEqual(
                (gs.score, gs.end), es,
                msg=f"substring mismatch [{label}] pair {index}: "
                    f"a={a!r} b={b!r} got={gs} expected={es}",
            )

    def test_binary_alphabet_lengths_0_to_6(self):
        strings = list(all_strings(b"\x00\x01", 6))
        pairs = [(a, b) for a in strings for b in strings]
        self.assertGreater(len(pairs), 16000)
        self._check_pairs(pairs, "binary-0..6")

    def test_ternary_alphabet_lengths_0_to_4(self):
        strings = list(all_strings(b"abc", 4))
        pairs = [(a, b) for a in strings for b in strings]
        self.assertGreater(len(pairs), 14000)
        self._check_pairs(pairs, "ternary-0..4")

    def test_random_small_and_medium_pairs(self):
        rng = random.Random(20261210)
        pairs = []
        alphabets = [b"ab", b"abc", b"abcd", bytes(range(8))]
        for _ in range(2500):
            alphabet = alphabets[rng.randrange(len(alphabets))]
            na = rng.randrange(0, 11)
            nb = rng.randrange(0, 11)
            a = bytes(rng.choice(alphabet) for _ in range(na))
            b = bytes(rng.choice(alphabet) for _ in range(nb))
            pairs.append((a, b))
        # Medium pairs exercise the rolling rows, both orientations and the
        # exact length-bound early stop.
        for _ in range(240):
            alphabet = b"abcd"
            if rng.random() < 0.5:
                na, nb = rng.randrange(20, 220), rng.randrange(20, 220)
            else:
                na = rng.randrange(1, 12)
                nb = rng.randrange(200, 1200)
            a = bytes(rng.choice(alphabet) for _ in range(na))
            b = bytes(rng.choice(alphabet) for _ in range(nb))
            pairs.append((a, b))
        self._check_pairs(pairs, "random")

    def test_batch_matches_single_calls(self):
        rng = random.Random(7)
        pairs = [
            (bytes(rng.randrange(4) for _ in range(rng.randrange(0, 9))),
             bytes(rng.randrange(4) for _ in range(rng.randrange(0, 9))))
            for _ in range(64)
        ]
        batched = batch_score(pairs)
        for pair, result in zip(pairs, batched):
            single = batch_score([pair])[0]
            self.assertEqual(result, single)


if __name__ == "__main__":
    unittest.main(verbosity=2)
