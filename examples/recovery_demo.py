"""Power-loss recovery demo: checkpoint mid-accumulation and resume exactly."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from stochround import (  # noqa: E402
    SRUpdater,
    load_checkpoint,
    save_checkpoint,
)
from stochround.workload import synthetic_gradients  # noqa: E402


def main() -> None:
    n, accum, steps = 64, 4, 6
    p0 = [0.02 * ((i * 5) % 5 - 2) for i in range(n)]
    micros = [
        [synthetic_gradients(20261210, t * accum + k, n) for k in range(accum)]
        for t in range(steps)
    ]

    uninterrupted = SRUpdater(p0, seed=20261210, mantissa_bits=20, kernel="python")
    for t in range(steps):
        for k in range(accum):
            uninterrupted.accumulate_weighted(micros[t][k])
        uninterrupted.commit()

    with tempfile.TemporaryDirectory() as tmp:
        ckpt = Path(tmp) / "training.json"
        crashed = SRUpdater(p0, seed=20261210, mantissa_bits=20, kernel="python")
        for t in range(3):
            for k in range(accum):
                crashed.accumulate_weighted(micros[t][k])
            crashed.commit()
        for k in range(2):  # power loss inside accumulation window
            crashed.accumulate_weighted(micros[3][k])
        save_checkpoint(ckpt, crashed)

        recovered = load_checkpoint(ckpt)  # fresh process
        for k in range(2, accum):
            recovered.accumulate_weighted(micros[3][k])
        recovered.commit()
        for t in range(4, steps):
            for k in range(accum):
                recovered.accumulate_weighted(micros[t][k])
            recovered.commit()

    exact = recovered.fingerprint() == uninterrupted.fingerprint()
    print(f"resume bitwise identical: {exact}")
    print(f"fingerprint: {recovered.fingerprint()}")


if __name__ == "__main__":
    main()
