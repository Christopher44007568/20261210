"""Dynamic pattern sets: atomic updates and no cross-generation leakage."""
import threading
import unittest

import _paths  # noqa: F401

from multiscan import Scanner, reference_scan


class DynamicUpdate(unittest.TestCase):
    def test_update_replaces_set_and_generation_advances(self):
        old = [b"alpha", b"OLD_UNIQUE_MARKER_0126", b"shared"]
        new = [b"beta", b"NEW_UNIQUE_MARKER_0126", b"shared"]
        data = (b"alpha and OLD_UNIQUE_MARKER_0126 plus shared; "
                b"beta and NEW_UNIQUE_MARKER_0126 and shared")
        with Scanner(old) as sc:
            self.assertEqual(sc.generation, 1)
            got = [tuple(h) for h in sc.scan(data)]
            self.assertEqual(got, reference_scan(old, data))
            self.assertTrue(any(pid == 1 for pid, _, _ in got))  # old marker

            gen = sc.update(new)
            self.assertEqual(gen, 2)
            self.assertEqual(sc.generation, 2)
            got = [tuple(h) for h in sc.scan(data)]
            self.assertEqual(got, reference_scan(new, data))
            # The old unique pattern id 1 ("OLD_UNIQUE...") must never appear.
            self.assertFalse(any(
                data[start:end] == b"OLD_UNIQUE_MARKER_0126"
                for _, start, end in got))
            # New marker and shared hits are present and correct.
            self.assertEqual(got, reference_scan(new, data))

    def test_repeated_updates_never_mix_generations(self):
        data = b"marker_A marker_B marker_C marker_D marker_E tail"
        sets = [
            [b"marker_A", b"unused_X"],
            [b"marker_B", b"marker_A"],
            [b"marker_C"],
            [b"marker_D", b"marker_E", b"marker_C"],
            [b"tail", b"marker_E"],
        ]
        with Scanner(sets[0]) as sc:
            for version, patterns in enumerate(sets[1:], start=2):
                sc.update(patterns)
                self.assertEqual(sc.generation, version)
                got = [tuple(h) for h in sc.scan(data)]
                self.assertEqual(got, reference_scan(patterns, data))

    def test_returned_results_are_independent_snapshots(self):
        with Scanner([b"abc"]) as sc:
            first = sc.scan(b"abcabc")
            sc.update([b"xyz"])
            second = sc.scan(b"abcabc xyz")
            # The old result list is untouched and still describes v1.
            self.assertEqual([tuple(h) for h in first],
                             [(0, 0, 3), (0, 3, 6)])
            self.assertEqual([tuple(h) for h in second],
                             reference_scan([b"xyz"], b"abcabc xyz"))

    def test_update_with_empty_set(self):
        with Scanner([b"abc"]) as sc:
            sc.update([])
            self.assertEqual(sc.scan(b"abc"), [])
            sc.update([b"abc"])
            self.assertEqual([tuple(h) for h in sc.scan(b"abc")],
                             [(0, 0, 3)])

    def test_concurrent_scans_during_updates_stay_consistent(self):
        patterns_v1 = [b"alpha", b"beta", b"gamma"]
        patterns_v2 = [b"delta", b"alpha", b"epsilon"]
        data = (b"alpha beta gamma delta epsilon alpha beta "
                b"gamma delta epsilon")
        allowed = {
            tuple((pid, s, e) for pid, s, e in reference_scan(patterns_v1, data)),
            tuple((pid, s, e) for pid, s, e in reference_scan(patterns_v2, data)),
        }
        errors = []
        stop = threading.Event()

        with Scanner(patterns_v1) as sc:
            def worker():
                while not stop.is_set():
                    try:
                        got = tuple(tuple(h) for h in sc.scan(data))
                        if got not in allowed:
                            errors.append(("mixed generation", got))
                            return
                    except Exception as exc:  # pragma: no cover
                        errors.append(repr(exc))
                        return

            threads = [threading.Thread(target=worker) for _ in range(4)]
            for t in threads:
                t.start()
            for _ in range(30):
                sc.update(patterns_v2 if sc.generation % 2 else patterns_v1)
            stop.set()
            for t in threads:
                t.join(timeout=10)
        self.assertFalse(errors, errors[:1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
