import unittest

import torch

from packed_sequences import (
    PaddedSequenceModule,
    PackedSequenceModule,
    PaddedTransformerBlock,
    PackedTransformerBlock,
    pack_padded,
    unpack_packed,
)


def run_core_case(lengths, *, time_length=None, dtype=torch.float64, causal=False,
                  d_model=16, num_heads=4, seed=1234, upstream_scale=0.1):
    lengths_tensor = torch.as_tensor(lengths, dtype=torch.long)
    if time_length is None:
        time_length = max(4, int(lengths_tensor.max()) + 3)
    torch.manual_seed(seed)

    padded = torch.randn(len(lengths), time_length, d_model, dtype=dtype) * 0.5
    mask = torch.arange(time_length, dtype=torch.long)[None, :] < lengths_tensor[:, None]
    padded = padded * mask.unsqueeze(-1).to(dtype)

    batch = pack_padded(padded, lengths_tensor)
    reference = PaddedSequenceModule(
        d_model=d_model,
        num_heads=num_heads,
        max_position=max(32, time_length + 2),
        causal=causal,
    ).to(dtype)
    packed = PackedSequenceModule(
        d_model=d_model,
        num_heads=num_heads,
        max_position=max(32, time_length + 2),
        causal=causal,
    ).to(dtype)
    packed.load_state_dict(reference.state_dict())
    reference.eval()
    packed.eval()

    reference_input = padded.clone().requires_grad_(True)
    packed_input = batch.tokens.clone().requires_grad_(True)
    reference_output = reference(reference_input, lengths_tensor)
    packed_output = packed(packed_input, batch.layout)
    packed_restored = unpack_packed(
        packed_output, batch.layout, max_length=time_length
    )
    if bool(mask.any()):
        forward_error = (
            (packed_restored[mask] - reference_output[mask]).abs().max().item()
        )
    else:
        forward_error = 0.0

    packed_upstream = torch.randn(
        int(batch.layout.num_tokens), d_model, dtype=dtype, generator=None
    ) * upstream_scale
    padded_upstream = unpack_packed(
        packed_upstream, batch.layout, max_length=time_length, fill_value=0.0
    )
    reference_output.backward(padded_upstream)
    packed_output.backward(packed_upstream)

    packed_input_grad = unpack_packed(
        packed_input.grad, batch.layout, max_length=time_length
    )
    if bool(mask.any()):
        input_grad_error = (
            packed_input_grad[mask] - reference_input.grad[mask]
        ).abs().max().item()
    else:
        input_grad_error = 0.0

    parameter_errors = []
    for (name, reference_parameter), (packed_name, packed_parameter) in zip(
        reference.named_parameters(), packed.named_parameters()
    ):
        assert name == packed_name, (name, packed_name)
        reference_grad = reference_parameter.grad
        packed_grad = packed_parameter.grad
        if reference_grad is None and packed_grad is None:
            error = 0.0
        elif reference_grad is None:
            error = packed_grad.abs().max().item()
        elif packed_grad is None:
            error = reference_grad.abs().max().item()
        else:
            error = (reference_grad - packed_grad).abs().max().item()
        parameter_errors.append(error)
    return {
        "forward_error": forward_error,
        "input_grad_error": input_grad_error,
        "parameter_grad_error": max(parameter_errors, default=0.0),
    }


class CorrectnessTests(unittest.TestCase):
    def test_float64_boundary_grid(self):
        cases = [
            [0],
            [0, 0, 0],
            [1],
            [0, 1],
            [1, 1],
            [0, 1, 2],
            [2, 3, 5],
            [0, 1, 2, 4, 7, 3, 5],
            [0, 1, 2, 3, 4, 5, 7, 8, 13],
            [1, 2, 4, 8, 12, 16, 24],
        ]
        worst = {"forward_error": 0.0, "input_grad_error": 0.0, "parameter_grad_error": 0.0}
        for index, lengths in enumerate(cases):
            with self.subTest(lengths=lengths):
                result = run_core_case(lengths, seed=1000 + index)
                for key, value in result.items():
                    worst[key] = max(worst[key], value)
                self.assertLess(result["forward_error"], 1e-9, result)
                self.assertLess(result["input_grad_error"], 1e-9, result)
                self.assertLess(result["parameter_grad_error"], 1e-8, result)
        self.assertLess(worst["forward_error"], 1e-10)

    def test_causal_segment_equivalence(self):
        result = run_core_case(
            [0, 1, 3, 5, 2, 7, 4],
            time_length=10,
            causal=True,
            seed=4321,
        )
        self.assertLess(result["forward_error"], 1e-9, result)
        self.assertLess(result["input_grad_error"], 1e-9, result)
        self.assertLess(result["parameter_grad_error"], 1e-8, result)

    def test_float32_contract(self):
        torch.set_float32_matmul_precision("highest")
        result = run_core_case(
            [0, 1, 2, 4, 7, 3, 5],
            time_length=9,
            dtype=torch.float32,
            d_model=16,
            num_heads=4,
            seed=99,
            upstream_scale=1e-2,
        )
        self.assertLess(result["forward_error"], 1e-6, result)
        self.assertLess(result["input_grad_error"], 1e-6, result)
        self.assertLess(result["parameter_grad_error"], 1e-6, result)

    def test_full_transformer_block_equivalence(self):
        torch.manual_seed(2024)
        lengths = torch.tensor([0, 2, 5, 1, 8, 3])
        time_length = 10
        d_model, num_heads = 16, 4
        padded = torch.randn(len(lengths), time_length, d_model, dtype=torch.float64)
        mask = torch.arange(time_length)[None, :] < lengths[:, None]
        padded = padded * mask.unsqueeze(-1)
        batch = pack_padded(padded, lengths)

        reference = PaddedTransformerBlock(d_model, num_heads, max_position=32).double()
        packed = PackedTransformerBlock(d_model, num_heads, max_position=32).double()
        packed.load_state_dict(reference.state_dict())
        reference.eval()
        packed.eval()

        reference_input = padded.clone().requires_grad_(True)
        packed_input = batch.tokens.clone().requires_grad_(True)
        reference_output = reference(reference_input, lengths)
        packed_output = packed(packed_input, batch.layout)
        restored = unpack_packed(packed_output, batch.layout, max_length=time_length)
        self.assertLess((restored[mask] - reference_output[mask]).abs().max().item(), 1e-9)

        upstream_packed = torch.randn(int(lengths.sum()), d_model, dtype=torch.float64)
        upstream_padded = unpack_packed(
            upstream_packed, batch.layout, max_length=time_length
        )
        reference_output.backward(upstream_padded)
        packed_output.backward(upstream_packed)

        restored_grad = unpack_packed(
            packed_input.grad, batch.layout, max_length=time_length
        )
        self.assertLess(
            (restored_grad[mask] - reference_input.grad[mask]).abs().max().item(),
            1e-9,
        )
        for (_, ref_parameter), (_, pack_parameter) in zip(
            reference.named_parameters(), packed.named_parameters()
        ):
            self.assertLess(
                (ref_parameter.grad - pack_parameter.grad).abs().max().item(),
                1e-8,
            )


if __name__ == "__main__":
    unittest.main()
