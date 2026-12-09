"""Python ctypes contract tests for the paged index C ABI."""

import os
import random
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from paged_index import PagedIndex, mix, UINT64_MAX  # noqa: E402


class TestPagedIndexAbi(unittest.TestCase):
    def test_empty_contract(self):
        with PagedIndex(page_capacity=4) as idx:
            self.assertEqual(len(idx), 0)
            self.assertIsNone(idx.get(0))
            self.assertFalse(idx.erase(0))
            self.assertEqual(idx.scan(), [])
            ok, report = idx.verify()
            self.assertTrue(ok, report)

    def test_lifecycle_and_ordered_ranges(self):
        for cap in (2, 3, 4, 8):
            with self.subTest(cap=cap):
                idx = PagedIndex(page_capacity=cap)
                n = 3000
                for k in range(n):
                    self.assertTrue(idx.put(k * 7 + 1, mix(k)))
                self.assertEqual(len(idx), n)
                self.assertEqual(idx.get(7 * 123 + 1), mix(123))
                # k=0 maps to key 1 with value mix(0).
                self.assertEqual(idx.get(1), mix(0))
                all_entries = idx.scan()
                self.assertEqual([k for k, _ in all_entries],
                                 [k * 7 + 1 for k in range(n)])
                self.assertEqual([v for _, v in all_entries],
                                 [mix(k) for k in range(n)])
                rng = idx.scan(100, 1000)
                self.assertTrue(all(100 <= k <= 1000 for k, _ in rng))
                # First stored key >= 100 is 15*7+1 = 106.
                self.assertEqual(rng[0][0], 106)
                self.assertEqual(rng[-1][0], 995)  # 142*7+1 = 995
                ok, report = idx.verify()
                self.assertTrue(ok, report)
                for k in range(n):
                    self.assertTrue(idx.erase(k * 7 + 1))
                self.assertEqual(len(idx), 0)
                self.assertEqual(idx.scan(), [])
                ok, _ = idx.verify()
                self.assertTrue(ok)
                idx.close()

    def test_random_differential(self):
        rng = random.Random(20261210)
        idx = PagedIndex(page_capacity=3)
        ref = {}
        for _ in range(4000):
            k = rng.randrange(0, 1500)
            action = rng.randrange(10)
            if action < 5:
                v = mix(k + rng.randrange(0, 1 << 20))
                idx.put(k, v)
                ref[k] = v
            elif action < 7:
                self.assertEqual(idx.get(k), ref.get(k))
            else:
                self.assertEqual(idx.erase(k), k in ref)
                ref.pop(k, None)
        got = idx.scan()
        self.assertEqual(got, sorted(ref.items()))
        ok, report = idx.verify()
        self.assertTrue(ok, report)
        idx.close()

    def test_concurrent_disjoint_shards(self):
        idx = PagedIndex(page_capacity=4)
        n = 4000
        for k in range(n):
            idx.put(k, mix(k))
        errors = []

        def delete_shard(lo, hi):
            try:
                for k in range(lo, hi):
                    if not idx.erase(k):
                        errors.append(("erase", k))
                    if idx.get(k) is not None:
                        errors.append(("visible", k))
            except Exception as exc:  # pragma: no cover
                errors.append(("exception", repr(exc)))

        threads = [threading.Thread(target=delete_shard,
                                    args=(d * (n // 4), (d + 1) * (n // 4)))
                   for d in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(idx), 0)
        self.assertEqual(idx.scan(), [])
        ok, report = idx.verify()
        self.assertTrue(ok, report)
        idx.close()

    def test_invalid_capacity(self):
        with self.assertRaises(Exception):
            PagedIndex(page_capacity=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
