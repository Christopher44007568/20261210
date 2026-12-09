import unittest

import torch

from packed_sequences import PackedLayout, pack_padded, unpack_packed


class LayoutTests(unittest.TestCase):
    def test_pack_unpack_preserves_samples_and_targets(self):
        torch.manual_seed(7)
        lengths = torch.tensor([0, 1, 4, 2, 7, 0, 3, 5])
        batch_size, time_length, width = len(lengths), 8, 6
        padded = torch.randn(batch_size, time_length, width)
        targets = torch.randint(0, 10, (batch_size, time_length))

        batch = pack_padded(padded, lengths, targets=targets)
        layout = batch.layout

        self.assertEqual(layout.batch_size, batch_size)
        self.assertEqual(batch.tokens.shape, (int(lengths.sum()), width))
        self.assertEqual(batch.targets.shape, (int(lengths.sum()),))
        self.assertTrue(torch.equal(layout.packed_lengths(), lengths[layout.original_order()]))

        restored = unpack_packed(batch.tokens, layout, max_length=time_length)
        restored_targets = unpack_packed(
            batch.targets.unsqueeze(-1).float(), layout, max_length=time_length, fill_value=-100.0
        ).squeeze(-1).long()
        mask = torch.arange(time_length)[None, :] < lengths[:, None]

        self.assertTrue(torch.allclose(restored[mask], padded[mask], atol=0.0, rtol=0.0))
        self.assertTrue(torch.equal(restored_targets[mask], targets[mask]))
        self.assertTrue(torch.all(restored[~mask] == 0))
        self.assertTrue(torch.all(restored_targets[~mask] == -100))

    def test_empty_batch_and_empty_segments(self):
        lengths = torch.tensor([0, 0, 0])
        layout = PackedLayout.create(lengths)
        self.assertEqual(layout.num_tokens, 0)
        self.assertEqual(layout.groups, ())
        self.assertEqual(layout.position_ids().numel(), 0)

        padded = torch.randn(3, 4, 5)
        batch = pack_padded(padded, lengths)
        self.assertEqual(batch.tokens.shape, (0, 5))
        restored = unpack_packed(batch.tokens, layout, max_length=4)
        self.assertEqual(restored.shape, (3, 4, 5))
        self.assertTrue(torch.count_nonzero(restored).item() == 0)

    def test_unsorted_packed_order_is_supported(self):
        lengths = [4, 1, 4, 2]
        layout = PackedLayout.create(lengths, sort_by_length=False)
        self.assertTrue(torch.equal(layout.order, torch.arange(4)))
        self.assertEqual([group.length for group in layout.groups], [4, 1, 4, 2])

        padded = torch.randn(4, 4, 3)
        batch = pack_padded(padded, lengths, sort_by_length=False)
        restored = unpack_packed(batch.tokens, layout, max_length=4)
        mask = torch.arange(4)[None, :] < torch.tensor(lengths)[:, None]
        self.assertTrue(torch.allclose(restored[mask], padded[mask]))

    def test_index_overhead_for_benchmark_profile(self):
        profile = (2, 4, 8, 12, 16, 24)
        lengths = torch.cat([torch.tensor(profile) for _ in range(400)])
        layout = PackedLayout.create(lengths)
        ratio = layout.index_overhead_ratio()
        self.assertLess(ratio, 0.20)
        self.assertAlmostEqual(ratio, 4813 / 26400, places=4)


if __name__ == "__main__":
    unittest.main()
