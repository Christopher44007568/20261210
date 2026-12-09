"""Quick start: deterministic SR updater with gradient accumulation."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stochround import SRUpdater, TinyMLP, generate_dataset  # noqa: E402


def main() -> None:
    mlp = TinyMLP(d_in=6, hidden=12, seed=7)
    x_rows, y_rows = generate_dataset(seed=20261210, n_samples=64, d_in=6)
    updater = SRUpdater(
        mlp.init_params(), seed=20261210, lr=0.05, beta=0.9,
        mantissa_bits=23, kernel="auto")
    micro = 16
    for step in range(24):
        for k in range(4):
            start = k * micro
            end = 64 if k == 3 else (k + 1) * micro
            _loss, grad_sum, count = mlp.microbatch(
                updater.p, x_rows[start:end], y_rows[start:end])
            updater.accumulate_sum(grad_sum, count)
        updater.commit()
    loss = mlp.loss_mean(updater.p, x_rows, y_rows)
    print(f"backend={updater.backend} step={updater.step} "
          f"final_loss={loss:.6f} fingerprint={updater.fingerprint()[:16]}")


if __name__ == "__main__":
    main()
