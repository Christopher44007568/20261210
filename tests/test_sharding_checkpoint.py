import tempfile
import unittest
from pathlib import Path

from stochround.checkpoint import (
    CheckpointError,
    load_checkpoint,
    load_sharded_checkpoint,
    save_checkpoint,
    save_sharded_checkpoint,
)
from stochround.sharding import ShardPlan, ShardedSRUpdater
from stochround.updater import SRUpdater
from stochround.workload import synthetic_gradients

SEED = 20261210


class TestSharding(unittest.TestCase):
    def test_plan_partitions_cover_all_coords(self):
        for mode, kw in [("block", {"num_shards": 4}),
                         ("strided", {"num_shards": 4})]:
            plan = ShardPlan(100, mode=mode, **kw)
            coords = sorted(c for shard in plan.shards for c in shard.coords)
            self.assertEqual(coords, list(range(100)))
            self.assertEqual(sum(s.size for s in plan.shards), 100)

    def test_uneven_and_empty_shards(self):
        plan = ShardPlan(10, sizes=[0, 3, 0, 7])
        self.assertEqual([s.size for s in plan.shards], [0, 3, 0, 7])
        assembled = plan.assemble([[], [1.0, 2.0, 3.0], [], [4.0] * 7])
        # Non-empty shards own contiguous coordinate blocks in size order:
        # shard 1 -> coords [0, 1, 2], shard 3 -> coords [3..9].
        self.assertEqual(assembled[:3], [1.0, 2.0, 3.0])
        self.assertEqual(assembled[9], 4.0)

    def test_sharded_matches_single_and_order_independent(self):
        n, steps = 160, 4
        p0 = [0.01 * ((i * 11) % 7 - 3) for i in range(n)]
        grads = [synthetic_gradients(SEED, t, n, 0.1) for t in range(steps)]
        single = SRUpdater(p0, seed=SEED, lr=0.01, beta=0.9,
                           mantissa_bits=20, kernel="python")
        for t in range(steps):
            single.commit(grads[t])
        for mode, num in [("block", 1), ("block", 3), ("block", 5),
                          ("strided", 2), ("strided", 7)]:
            plan = ShardPlan(n, num_shards=num, mode=mode)
            sharded = ShardedSRUpdater(p0, plan, seed=SEED, lr=0.01,
                                       beta=0.9, mantissa_bits=20)
            order = list(reversed(range(num)))
            for t in range(steps):
                sharded.commit(grads[t], order=order)
            self.assertEqual(sharded.assemble(), single.p, msg=mode)
            self.assertEqual(sharded.on_grid_violations(), 0)


class TestCheckpointRecovery(unittest.TestCase):
    def test_vector_checkpoint_resumes_bitwise_mid_accumulation(self):
        n, accum, steps = 64, 4, 4
        p0 = [0.02 * ((i * 5) % 5 - 2) for i in range(n)]
        micros = [[synthetic_gradients(SEED, t * accum + k, n)
                   for k in range(accum)] for t in range(steps)]

        full = SRUpdater(p0, seed=SEED, kernel="python", mantissa_bits=20)
        for t in range(steps):
            for k in range(accum):
                full.accumulate_weighted(micros[t][k])
            full.commit()

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ckpt.json"
            part = SRUpdater(p0, seed=SEED, kernel="python", mantissa_bits=20)
            for t in range(2):
                for k in range(accum):
                    part.accumulate_weighted(micros[t][k])
                part.commit()
            for k in range(2):  # crash mid window t=2
                part.accumulate_weighted(micros[2][k])
            save_checkpoint(path, part)

            recovered = load_checkpoint(path)
            self.assertEqual(recovered.step, 2)
            self.assertEqual(recovered.pending_microbatches(), 2)
            for k in range(2, accum):
                recovered.accumulate_weighted(micros[2][k])
            recovered.commit()
            for t in range(3, steps):
                for k in range(accum):
                    recovered.accumulate_weighted(micros[t][k])
                recovered.commit()
            self.assertEqual(recovered.fingerprint(), full.fingerprint())

    def test_corrupt_checkpoint_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text('{"magic":"stochround-checkpoint","version":1,'
                             '"kind":"vector","crc32":0,"state":{}}')
            with self.assertRaises(CheckpointError):
                load_checkpoint(path)

    def test_missing_checkpoint_rejected(self):
        with self.assertRaises(CheckpointError):
            load_checkpoint("/nonexistent/stochround-ckpt.json")

    def test_sharded_checkpoint_roundtrip(self):
        n = 80
        plan = ShardPlan(n, num_shards=4, mode="block")
        p0 = [float(i % 5) * 0.01 for i in range(n)]
        grads = [synthetic_gradients(SEED, t, n) for t in range(3)]
        full = ShardedSRUpdater(p0, plan, seed=SEED, mantissa_bits=18)
        for t in range(3):
            full.commit(grads[t])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shard.json"
            part = ShardedSRUpdater(p0, plan, seed=SEED, mantissa_bits=18)
            part.commit(grads[0])
            save_sharded_checkpoint(path, part)
            restored = load_sharded_checkpoint(path)
            restored.commit(grads[1])
            restored.commit(grads[2])
            self.assertEqual(restored.fingerprint(), full.fingerprint())


if __name__ == "__main__":
    unittest.main()
