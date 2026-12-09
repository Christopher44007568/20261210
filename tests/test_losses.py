import unittest

import torch
import torch.nn.functional as F

from multitask_trainer.losses import masked_cross_entropy, masked_mse


class LossTests(unittest.TestCase):
    def test_masked_mse_matches_filtered_mean_and_gradient(self):
        prediction = torch.tensor([[1.0], [2.0], [3.0]], dtype=torch.float64, requires_grad=True)
        target = torch.tensor([[1.0], [0.0], [3.0]], dtype=torch.float64)
        mask = torch.tensor([True, True, False])
        result = masked_mse(prediction, target, mask)
        self.assertAlmostEqual(result.loss.item(), 2.0, places=12)
        result.loss.backward()
        self.assertAlmostEqual(prediction.grad[0, 0].item(), 0.0, places=12)
        self.assertAlmostEqual(prediction.grad[1, 0].item(), 2.0, places=12)
        self.assertEqual(prediction.grad[2, 0].item(), 0.0)

    def test_all_missing_mse_is_zero_with_zero_gradient(self):
        prediction = torch.tensor([[1.0], [2.0]], dtype=torch.float64, requires_grad=True)
        target = torch.zeros(2, 1, dtype=torch.float64)
        mask = torch.tensor([False, False])
        result = masked_mse(prediction, target, mask)
        self.assertEqual(result.loss.item(), 0.0)
        result.loss.backward()
        self.assertTrue(torch.all(prediction.grad == 0.0))

    def test_masked_cross_entropy_matches_filtered_reference(self):
        logits = torch.randn(5, 4, dtype=torch.float64, requires_grad=True)
        targets = torch.tensor([0, 1, 2, 3, 0])
        mask = torch.tensor([True, False, True, True, False])
        result = masked_cross_entropy(logits, targets, mask)
        reference_logits = logits[mask].detach().clone().requires_grad_(True)
        reference_loss = F.cross_entropy(reference_logits, targets[mask])
        self.assertAlmostEqual(result.loss.item(), reference_loss.item(), places=12)
        result_grad = torch.autograd.grad(result.loss, logits)[0]
        reference_grad = torch.autograd.grad(reference_loss, reference_logits)[0]
        self.assertTrue(torch.allclose(result_grad[mask], reference_grad, atol=1e-12))
        self.assertTrue(torch.all(result_grad[~mask] == 0.0))
        column_result = masked_cross_entropy(
            logits.detach(),
            targets.unsqueeze(1),
            mask,
        )
        self.assertAlmostEqual(column_result.loss.item(), result.loss.item(), places=12)


if __name__ == "__main__":
    unittest.main()
