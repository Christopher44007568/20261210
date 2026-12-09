import json
import subprocess
import sys
import unittest
from pathlib import Path

from permutation_tester import permutation_test
from permutation_tester.reference import sequential_canonical_reference
from permutation_tester.dataset import parse_groups

ROOT = Path(__file__).resolve().parents[1]
DATA = {"A": [1, 1, 2, 3, 3, 5, 7], "B": [2, 4, 4, 6, 8, 8, 9, 12]}


class EarlyStopTests(unittest.TestCase):
    def test_early_stop_matches_prefix_reference_and_worker_count(self) -> None:
        config = {"mode": "precision", "min_permutations": 100, "target_half_width": 0.06}
        first = permutation_test(
            groups=DATA,
            alternative="two-sided",
            n_permutations=1600,
            seed=20261210,
            workers=1,
            early_stop=config,
        )
        second = permutation_test(
            groups=DATA,
            alternative="two-sided",
            n_permutations=1600,
            seed=20261210,
            workers=4,
            early_stop=config,
        )
        self.assertTrue(first.early_stopped)
        self.assertLess(first.evaluated_permutations, 1600)
        self.assertEqual(first.fingerprint(), second.fingerprint())

        dataset = parse_groups(DATA)
        reference = sequential_canonical_reference(
            dataset, first.evaluated_permutations, 20261210, "two-sided"
        )
        self.assertEqual(first.extreme_count, reference.count_two_sided)
        expected_p = (reference.count_two_sided + 1) / (first.evaluated_permutations + 1)
        self.assertEqual(first.p_value, expected_p)
        self.assertIsNotNone(first.p_confidence_interval)
        self.assertTrue(first.p_confidence_interval.approximate)
        self.assertEqual(first.p_confidence_interval.method, "wilson_score")

    def test_disabled_early_stop_runs_full_budget(self) -> None:
        result = permutation_test(
            groups=DATA, n_permutations=120, seed=3, early_stop=False
        )
        self.assertFalse(result.early_stopped)
        self.assertEqual(result.evaluated_permutations, 120)
        self.assertEqual(result.stop_reason, None)


class CliTests(unittest.TestCase):
    def test_cli_json_and_quantile(self) -> None:
        csv_path = ROOT / "artifacts" / "validation" / "cli-sample.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        csv_path.write_text("value,group\n1,a\n2,a\n3,a\n10,b\n11,b\n12,b\n", encoding="utf-8")
        command = [
            sys.executable,
            "-m",
            "permutation_tester",
            "run",
            "--csv",
            str(csv_path),
            "--seed",
            "123",
            "-B",
            "80",
            "--alternative",
            "greater",
            "--workers",
            "2",
        ]
        completed = subprocess.run(
            command, cwd=ROOT, text=True, capture_output=True, check=False, timeout=60
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["evaluated_permutations"], 80)
        self.assertIn("p_value", payload)

        number_file = ROOT / "artifacts" / "validation" / "numbers.txt"
        number_file.write_text("\n".join(str(i) for i in range(1000)), encoding="utf-8")
        quantile = subprocess.run(
            [sys.executable, "-m", "permutation_tester", "quantile", "--file", str(number_file), "-q", ".95"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(quantile.returncode, 0, quantile.stderr)
        self.assertAlmostEqual(float(quantile.stdout.strip()), 949.05, places=10)


if __name__ == "__main__":
    unittest.main()
