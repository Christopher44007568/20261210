"""stratified_risk 单元测试：整表一致、乱序分片、稀疏语义、边界与错误。"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stratified_risk import StratifiedRisk, RiskDataError, analyze_table  # noqa: E402
from stratified_risk.stats import confidence_z, wilson_interval  # noqa: E402


def base_table():
    """包含常规层与三类边界层的确定性表。"""
    rows = [
        ("L1", "treatment", 80, 100),
        ("L1", "control", 40, 100),
        ("L2", "treatment", 10, 200),
        ("L2", "control", 30, 200),
        ("L3", "A", 5, 10),
        ("L3", "B", 5, 10),
        # 零事件列：分子臂零事件
        ("ZERO_T", "treatment", 0, 500),
        ("ZERO_T", "control", 120, 500),
        # 零事件列：分母臂零事件
        ("ZERO_C", "treatment", 90, 300),
        ("ZERO_C", "control", 0, 300),
        # 两臂都零事件
        ("BOTH_ZERO", "treatment", 0, 80),
        ("BOTH_ZERO", "control", 0, 80),
        # 单样本层：整层只有 1 个暴露（另一臂显式零暴露单元）
        ("SINGLE", "treatment", 1, 1),
        ("SINGLE", "control", 0, 0),
        # 只有一个类别、一条记录的极端单样本层（不得伪造对照单元）
        ("ALONE", "X", 1, 1),
    ]
    return rows


def split_by_layer(rows):
    shards = {}
    for row in rows:
        shards.setdefault(row[0], []).append(row)
    return shards


class CountingTests(unittest.TestCase):
    def test_counts_match_whole_table_under_shuffled_shards(self):
        rows = base_table()
        one_shot = StratifiedRisk().update(rows).result()

        shards = split_by_layer(rows)
        order = list(shards)
        # 确定性乱序（不同种子都应等价）
        for seed in (1, 7, 42):
            import random

            rng = random.Random(seed)
            rng.shuffle(order)
            tool = StratifiedRisk()
            for layer in order:
                shard = shards[layer]
                # 每个层分片再切成随机大小的多个 update
                idx = 0
                while idx < len(shard):
                    size = rng.randint(1, max(1, len(shard) - idx))
                    tool.update(shard[idx:idx + size])
                    idx += size
            report = tool.result()
            self.assertEqual(report["cell_count"], one_shot["cell_count"])
            self.assertEqual(report["record_count"], len(rows))
            self.assertEqual(tool.counts(), StratifiedRisk().update(rows).counts())

    def test_row_order_and_batch_boundaries_do_not_change_counts(self):
        rows = base_table()
        reversed_rows = list(reversed(rows))
        r1 = StratifiedRisk().update(rows).result()
        r2 = StratifiedRisk().update(reversed_rows).result()
        self.assertEqual(r1["layers"], r2["layers"])

    def test_merge_shards_equivalent(self):
        rows = base_table()
        shards = split_by_layer(rows)
        merged = StratifiedRisk()
        for shard in shards.values():
            merged.merge(StratifiedRisk().update(shard))
        self.assertEqual(merged.counts(), StratifiedRisk().update(rows).counts())

    def test_layers_are_not_mixed(self):
        tool = StratifiedRisk()
        tool.update([("L1", "A", 3, 10), ("L2", "A", 7, 10)])
        counts = tool.counts()
        self.assertEqual(counts["L1"]["A"], [3, 10])
        self.assertEqual(counts["L2"]["A"], [7, 10])

    def test_sparse_state_has_no_default_cells(self):
        tool = StratifiedRisk()
        self.assertEqual(tool.layer_count, 0)
        self.assertEqual(tool.cell_count, 0)
        report = tool.result()
        self.assertEqual(report["layers"], [])
        self.assertEqual(report["comparisons"], [])

        tool.update([("ONLY", "cat", 1, 4)])
        self.assertEqual(tool.cell_count, 1)
        self.assertNotIn("OTHER_LAYER", tool.counts())
        self.assertNotIn("OTHER_CAT", tool.counts()["ONLY"])

    def test_binary_rows_accumulate_exposure_per_row(self):
        tool = StratifiedRisk()
        tool.update([("L", "G", 1), ("L", "G", 0), ("L", "G", 1)])
        self.assertEqual(tool.counts()["L"]["G"], [2, 3])

    def test_dict_rows_with_chinese_aliases(self):
        tool = StratifiedRisk()
        tool.update([
            {"分层": "层甲", "组别": "处理", "事件数": 8, "样本数": 10},
            {"layer": "层甲", "category": "对照", "events": 2, "exposure": 10},
        ])
        counts = tool.counts()
        self.assertEqual(counts["层甲"]["处理"], [8, 10])
        self.assertEqual(counts["层甲"]["对照"], [2, 10])

    def test_add_single(self):
        tool = StratifiedRisk()
        tool.add("L", "G", 2, 5).add("L", "G", 1, 3)
        self.assertEqual(tool.counts()["L"]["G"], [3, 8])
        self.assertEqual(tool.record_count, 2)


class StatisticsTests(unittest.TestCase):
    def test_known_rr_interval(self):
        z = confidence_z(0.95)
        self.assertAlmostEqual(z, 1.9599639845, places=6)
        report = analyze_table([("L1", "treatment", 80, 100),
                                ("L1", "control", 40, 100)])
        comp = report["comparisons"][0]
        self.assertEqual(comp["numerator_category"], "treatment")
        self.assertEqual(comp["denominator_category"], "control")
        self.assertAlmostEqual(comp["risk_ratio"], 2.0, places=12)
        self.assertEqual(comp["direction"], "higher")
        self.assertEqual(comp["direction_sign"], 1)
        self.assertEqual(comp["ci_method"], "log_rr_wald")
        self.assertAlmostEqual(comp["ci_low"], 1.543, delta=2e-3)
        self.assertAlmostEqual(comp["ci_high"], 2.592, delta=2e-3)
        self.assertTrue(comp["ci_low"] < comp["risk_ratio"] < comp["ci_high"])

    def test_wilson_zero_events(self):
        z = confidence_z(0.95)
        low, high = wilson_interval(0, 100, z)
        self.assertEqual(low, 0.0)
        self.assertAlmostEqual(high, 3.8414588 / 103.8414588, places=6)
        self.assertGreater(high, 0.0)

    def test_direction_lower_and_equal(self):
        lower = analyze_table([("L", "treatment", 10, 100),
                               ("L", "control", 40, 100)])
        c = lower["comparisons"][0]
        self.assertAlmostEqual(c["risk_ratio"], 0.25)
        self.assertEqual(c["direction"], "lower")
        equal = analyze_table([("L", "A", 5, 10), ("L", "B", 5, 10)])
        ce = equal["comparisons"][0]
        self.assertEqual(ce["direction"], "equal")
        self.assertEqual(ce["direction_sign"], 0)

    def test_zero_event_columns_explicit_and_finite(self):
        report = analyze_table(base_table())
        by_layer = {layer["layer"]: layer for layer in report["layers"]}

        zt = next(c for c in by_layer["ZERO_T"]["comparisons"])
        self.assertEqual(zt["status"], "zero_event")
        self.assertEqual(zt["risk_ratio"], 0.0)
        self.assertEqual(zt["direction"], "lower")
        self.assertTrue(zt["interval_corrected"])
        self.assertTrue(math.isfinite(zt["ci_low"]) and math.isfinite(zt["ci_high"]))
        self.assertGreater(zt["ci_low"], 0.0)
        self.assertGreater(zt["ci_high"], zt["ci_low"])
        self.assertIn("haldane", zt["ci_method"].lower())

        zc = next(c for c in by_layer["ZERO_C"]["comparisons"])
        self.assertEqual(zc["status"], "zero_event")
        self.assertIsNone(zc["risk_ratio"])
        self.assertTrue(zc["risk_ratio_infinite"])
        self.assertEqual(zc["direction"], "higher")
        self.assertTrue(math.isfinite(zc["ci_low"]))
        self.assertTrue(math.isfinite(zc["ci_high"]))

        bz = next(c for c in by_layer["BOTH_ZERO"]["comparisons"])
        self.assertEqual(bz["direction"], "equal")
        self.assertIsNone(bz["risk_ratio"])
        self.assertTrue(math.isfinite(bz["ci_high"]))

    def test_single_sample_layers_explicit(self):
        report = analyze_table(base_table())
        by_layer = {layer["layer"]: layer for layer in report["layers"]}

        single = next(c for c in by_layer["SINGLE"]["comparisons"])
        self.assertEqual(single["status"], "single_sample")
        self.assertTrue(single["single_sample"])
        self.assertTrue(math.isfinite(single["ci_low"]))
        self.assertTrue(math.isfinite(single["ci_high"]))

        alone = by_layer["ALONE"]
        self.assertEqual(len(alone["groups"]), 1)
        comp = alone["comparisons"][0]
        self.assertEqual(comp["status"], "missing_cell")
        self.assertEqual(comp["direction"], "indeterminate")
        self.assertIsNone(comp["ci_high"])
        self.assertIn("未用默认计数补全", comp["warnings"][0])
        # 唯一组的 Wilson 区间仍在 [0,1] 且非退化
        group = alone["groups"][0]
        self.assertEqual(group["events"], 1)
        self.assertAlmostEqual(group["risk"], 1.0)
        self.assertLess(group["risk_ci_low"], 1.0)
        self.assertEqual(group["risk_ci_high"], 1.0)

    def test_report_is_strict_json_serializable(self):
        report = analyze_table(base_table())
        text = json.dumps(report, ensure_ascii=False, allow_nan=False)
        self.assertIn("ZERO_T", text)
        # 没有 NaN/Infinity 字面量
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)

    def test_explicit_pair_and_reference(self):
        tool = StratifiedRisk(reference="control")
        tool.update([("L", "treatment", 8, 10), ("L", "control", 2, 10),
                     ("L", "other", 1, 10)])
        report = tool.result()
        comps = report["comparisons"]
        self.assertEqual({(c["numerator_category"], c["denominator_category"]) for c in comps},
                         {("treatment", "control"), ("other", "control")})

        tool2 = StratifiedRisk(pair=("A", "B"))
        tool2.update([("L", "A", 1, 2), ("L", "B", 1, 2)])
        comp = tool2.result()["comparisons"][0]
        self.assertEqual((comp["numerator_category"], comp["denominator_category"]), ("A", "B"))

    def test_single_category_with_conventional_label_still_explicit(self):
        report = analyze_table([("L", "treatment", 1, 1)])
        layer = report["layers"][0]
        self.assertEqual(len(layer["groups"]), 1)
        self.assertEqual(len(layer["comparisons"]), 1)
        comp = layer["comparisons"][0]
        self.assertEqual(comp["status"], "missing_cell")
        self.assertEqual(comp["numerator_category"], "treatment")
        self.assertIsNone(comp["ci_high"])

        # 显式 reference 缺失时，比较指向配置的参照名
        tool = StratifiedRisk(reference="control")
        tool.update([("L", "treatment", 1, 1)])
        comp = tool.result()["comparisons"][0]
        self.assertEqual(comp["status"], "missing_cell")
        self.assertEqual(comp["denominator_category"], "control")


class ErrorTests(unittest.TestCase):
    def test_negative_aggregate_counts_raise(self):
        tool = StratifiedRisk()
        with self.assertRaises(RiskDataError) as ctx:
            tool.update([("L", "G", -1, 10)])
        self.assertEqual(ctx.exception.layer, "L")
        self.assertEqual(ctx.exception.category, "G")
        with self.assertRaises(RiskDataError):
            StratifiedRisk().update([("L", "G", 1, -5)])

    def test_negative_binary_flag_raises(self):
        with self.assertRaises(RiskDataError):
            StratifiedRisk().update([("L", "G", -1)])

    def test_negative_dict_counts_raise(self):
        with self.assertRaises(RiskDataError):
            StratifiedRisk().update([{"layer": "L", "category": "G",
                                     "events": -2, "exposure": 10}])

    def test_bad_record_shape_raises(self):
        with self.assertRaises(RiskDataError):
            StratifiedRisk().update([("L", "G")])
        with self.assertRaises(RiskDataError):
            StratifiedRisk().update([123])

    def test_empty_update_is_noop(self):
        tool = StratifiedRisk()
        self.assertIs(tool.update([]), tool)
        self.assertEqual(tool.cell_count, 0)


class CliTests(unittest.TestCase):
    def test_cli_csv_analyze_and_error_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "events.csv"
            csv_path.write_text(
                "layer,category,events,exposure\n"
                "L1,treatment,80,100\n"
                "L1,control,40,100\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, "-m", "stratified_risk", "analyze", str(csv_path)],
                cwd=str(ROOT), capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["layer_count"], 1)
            self.assertAlmostEqual(report["comparisons"][0]["risk_ratio"], 2.0, places=10)

            bad = Path(tmp) / "bad.csv"
            bad.write_text("layer,category,events,exposure\nL,G,-1,10\n", encoding="utf-8")
            proc_bad = subprocess.run(
                [sys.executable, "-m", "stratified_risk", "analyze", str(bad)],
                cwd=str(ROOT), capture_output=True, text=True,
            )
            self.assertEqual(proc_bad.returncode, 2)
            self.assertIn("RiskDataError", proc_bad.stderr)

    def test_cli_jsonl_and_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            jsonl = Path(tmp) / "events.jsonl"
            jsonl.write_text(
                '{"layer":"L","category":"treatment","events":3,"exposure":10}\n'
                '{"layer":"L","category":"control","events":1,"exposure":10}\n',
                encoding="utf-8",
            )
            out = Path(tmp) / "report.json"
            proc = subprocess.run(
                [sys.executable, "-m", "stratified_risk", "analyze", str(jsonl),
                 "--output", str(out)],
                cwd=str(ROOT), capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertAlmostEqual(report["comparisons"][0]["risk_ratio"], 3.0, places=10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
