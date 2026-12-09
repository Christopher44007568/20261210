"""Batch ordering, state isolation, input handling and public API contract."""

import unittest

import _bootstrap  # noqa: F401

import editbatch
from editbatch import (
    EditBatchError,
    ScoreResult,
    batch_edit_distance,
    batch_levenshtein,
    batch_score,
    batch_score_vectors,
    levenshtein,
    native_version,
    score_pair,
)


class BatchContractTests(unittest.TestCase):
    def test_empty_batch(self):
        self.assertEqual(batch_score([]), [])
        self.assertEqual(batch_levenshtein([]), [])

    def test_order_matches_input(self):
        pairs = [
            (b"", b""),
            (b"abc", b"abc"),
            (b"a", b"ba"),
            # 49 common x bytes; deleting the final query x (end 49, cost 1)
            # ties with substituting it to y (end 50, cost 1); earliest wins.
            (b"x" * 50, b"x" * 49 + b"y"),
            (b"\x00\xff", b"\x00\xfe"),
        ]
        results = batch_score(pairs)
        self.assertEqual([r.end for r in results], [0, 3, 0, 49, 1])
        self.assertEqual([r.score for r in results], [0, 0, 1, 1, 1])

    def test_parallel_threads_same_results(self):
        pairs = [(bytes([i % 5]) * (i % 17),
                  bytes([(i + 1) % 5]) * ((i * 3) % 19))
                 for i in range(120)]
        serial = batch_score(pairs, threads=1)
        for threads in (2, 4, 8):
            parallel = batch_score(pairs, threads=threads)
            self.assertEqual([tuple(r) for r in serial],
                             [tuple(r) for r in parallel],
                             msg=f"threads={threads} diverged")

    def test_no_state_leak_between_calls(self):
        tricky = [(b"a", b"ba"), (b"ab", b"ab"), (b"", b"zzz")]
        first = batch_score(tricky)
        for _ in range(5):
            batch_score([(b"completely", b"different-input")])
            again = batch_score(tricky)
            self.assertEqual([tuple(r) for r in first],
                             [tuple(r) for r in again])

    def test_inputs_are_not_modified(self):
        query = bytearray(b"abc\x00\xff")
        target = bytearray(b"abd\x00\xfe")
        query_copy = bytes(query)
        target_copy = bytes(target)
        score_pair(query, target)
        self.assertEqual(bytes(query), query_copy)
        self.assertEqual(bytes(target), target_copy)

    def test_duplicate_pairs_independent(self):
        pair = (b"hello", b"helo-world")
        results = batch_score([pair] * 16)
        self.assertEqual(len(results), 16)
        self.assertTrue(all(r == results[0] for r in results))


class InputConventionTests(unittest.TestCase):
    def test_supported_input_types(self):
        expected = score_pair(b"abc", b"abc")
        self.assertEqual(score_pair("abc", "abc"), expected)
        self.assertEqual(score_pair(bytearray(b"abc"), bytearray(b"abc")),
                         expected)
        self.assertEqual(score_pair(memoryview(b"abc"), memoryview(b"abc")),
                         expected)
        self.assertEqual(score_pair([97, 98, 99], [97, 98, 99]), expected)

    def test_two_parallel_sequences(self):
        queries = [b"a", b"ab"]
        targets = [b"ba", b"ab"]
        via_pairs = batch_score([(q, t) for q, t in zip(queries, targets)])
        via_vectors = batch_score_vectors(queries, targets)
        self.assertEqual(via_pairs, via_vectors)
        with self.assertRaises(ValueError):
            batch_score_vectors([b"a"], [b"a", b"b"])

    def test_bad_input_type_raises(self):
        with self.assertRaises(TypeError):
            batch_score([(12345, b"abc")])


class ApiShapeTests(unittest.TestCase):
    def test_result_is_named_tuple(self):
        result = score_pair(b"abc", b"abc")
        self.assertIsInstance(result, ScoreResult)
        score, end = result
        self.assertEqual((score, end), (0, 3))
        self.assertEqual(result.score, 0)
        self.assertEqual(result.end, 3)
        self.assertEqual(result._asdict(), {"score": 0, "end": 3})

    def test_levenshtein_aliases(self):
        self.assertEqual(levenshtein(b"kitten", b"sitting"), 3)
        self.assertEqual(editbatch.edit_distance(b"kitten", b"sitting"), 3)
        self.assertEqual(batch_levenshtein([(b"kitten", b"sitting")]), [3])
        self.assertEqual(batch_edit_distance([(b"kitten", b"sitting")]), [3])

    def test_version_strings(self):
        self.assertTrue(native_version().startswith("editbatch/"))
        self.assertEqual(editbatch.__version__, "1.0.0")

    def test_error_type_exported(self):
        self.assertTrue(issubclass(EditBatchError, RuntimeError))

    def test_cli_selftest(self):
        import subprocess
        import sys
        from pathlib import Path
        root = Path(_bootstrap.ROOT)
        proc = subprocess.run(
            [sys.executable, "-m", "editbatch", "version"],
            cwd=str(root), capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("editbatch 1.0.0", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
