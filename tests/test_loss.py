import unittest

import torch
import torch.nn.functional as F

from packed_sequences import (
    PaddedSequenceModule,
    PackedSequenceModule,
    pack_padded,
    unpack_packed,
    packed_cross_entropy,
    per_sample_token_losses,
)


class LossAndGradientIsolationTests(unittest.TestCase):
    def test_mean_loss_denominator_and_full_gradients(self):
        torch.manual_seed(314)
        dtype = torch.float64
        d_model, num_heads, vocab = 12, 4, 13
        lengths = torch.tensor([0, 2, 5, 1, 7, 3])
        time_length = 9
        batch_size = len(lengths)
        mask = torch.arange(time_length)[None, :] < lengths[:, None]

        padded = torch.randn(batch_size, time_length, d_model, dtype=dtype) * 0.5
        padded = padded * mask.unsqueeze(-1)
        targets = torch.randint(0, vocab, (batch_size, time_length))
        targets[~mask] = -100
        targets[2, 0] = -100

        batch = pack_padded(padded, lengths, targets=targets)
        reference_core = PaddedSequenceModule(
            d_model, num_heads, max_position=32
        ).to(dtype)
        packed_core = PackedSequenceModule(
            d_model, num_heads, max_position=32
        ).to(dtype)
        packed_core.load_state_dict(reference_core.state_dict())
        reference_head = torch.nn.Linear(d_model, vocab, dtype=dtype)
        packed_head = torch.nn.Linear(d_model, vocab, dtype=dtype)
        packed_head.load_state_dict(reference_head.state_dict())

        reference_input = padded.clone().requires_grad_(True)
        packed_input = batch.tokens.clone().requires_grad_(True)
        reference_logits = reference_head(reference_core(reference_input, lengths))
        packed_logits = packed_head(packed_core(packed_input, batch.layout))

        reference_loss = F.cross_entropy(
            reference_logits.reshape(-1, vocab),
            targets.reshape(-1),
            ignore_index=-100,
            reduction="mean",
        )
        packed_loss = packed_cross_entropy(
            packed_logits, batch.targets, ignore_index=-100, reduction="mean"
        )
        self.assertLess((reference_loss - packed_loss).abs().item(), 1e-12)

        expected_count = int(torch.count_nonzero(targets != -100))
        self.assertEqual(int(torch.count_nonzero(batch.targets != -100)), expected_count)

        sample_sums = per_sample_token_losses(
            packed_logits, batch.targets, batch.layout, ignore_index=-100
        )
        self.assertAlmostEqual(
            float((sample_sums.sum() / expected_count).detach()),
            float(packed_loss.detach()),
            places=12,
        )

        reference_loss.backward()
        packed_loss.backward()
        restored_input_grad = unpack_packed(
            packed_input.grad, batch.layout, max_length=time_length
        )
        self.assertLess(
            (restored_input_grad[mask] - reference_input.grad[mask]).abs().max().item(),
            1e-9,
        )

        reference_parameters = list(reference_core.parameters()) + list(
            reference_head.parameters()
        )
        packed_parameters = list(packed_core.parameters()) + list(
            packed_head.parameters()
        )
        for reference_parameter, packed_parameter in zip(
            reference_parameters, packed_parameters
        ):
            self.assertLess(
                (reference_parameter.grad - packed_parameter.grad).abs().max().item(),
                1e-8,
            )

    def test_each_sample_gradient_matches_without_boundary_crosstalk(self):
        torch.manual_seed(2718)
        dtype = torch.float64
        d_model, num_heads, vocab = 16, 4, 8
        lengths = torch.tensor([4, 4, 2])
        time_length = 4
        mask = torch.arange(time_length)[None, :] < lengths[:, None]
        padded = torch.randn(3, time_length, d_model, dtype=dtype) * 0.6
        padded = padded * mask.unsqueeze(-1)
        targets = torch.randint(0, vocab, (3, time_length))
        targets[~mask] = -100

        batch = pack_padded(padded, lengths, targets=targets)
        reference_core = PaddedSequenceModule(d_model, num_heads, max_position=16).double()
        packed_core = PackedSequenceModule(d_model, num_heads, max_position=16).double()
        packed_core.load_state_dict(reference_core.state_dict())
        reference_head = torch.nn.Linear(d_model, vocab, dtype=dtype)
        packed_head = torch.nn.Linear(d_model, vocab, dtype=dtype)
        packed_head.load_state_dict(reference_head.state_dict())

        reference_input = padded.clone().requires_grad_(True)
        packed_input = batch.tokens.clone().requires_grad_(True)
        reference_logits = reference_head(reference_core(reference_input, lengths))
        packed_logits = packed_head(packed_core(packed_input, batch.layout))

        offsets = batch.layout.offsets.to(torch.long).tolist()
        order = batch.layout.original_order().tolist()
        for packed_segment, original_sample in enumerate(order):
            start, end = offsets[packed_segment], offsets[packed_segment + 1]
            length = int(lengths[original_sample])

            packed_segment_loss = F.cross_entropy(
                packed_logits[start:end],
                batch.targets[start:end],
                ignore_index=-100,
                reduction="sum",
            )
            packed_grad = torch.autograd.grad(
                packed_segment_loss, packed_input, retain_graph=True
            )[0]
            reference_segment_loss = F.cross_entropy(
                reference_logits[original_sample, :length],
                targets[original_sample, :length],
                ignore_index=-100,
                reduction="sum",
            )
            reference_grad = torch.autograd.grad(
                reference_segment_loss, reference_input, retain_graph=True
            )[0]

            self.assertLess(
                (packed_grad[start:end] - reference_grad[original_sample, :length])
                .abs()
                .max()
                .item(),
                1e-10,
            )
            self.assertEqual(int(torch.count_nonzero(packed_grad[:start])), 0)
            self.assertEqual(int(torch.count_nonzero(packed_grad[end:])), 0)
            other_samples = [b for b in range(3) if b != original_sample]
            self.assertEqual(
                int(torch.count_nonzero(reference_grad[other_samples])), 0
            )


if __name__ == "__main__":
    unittest.main()
