"""The stochastic-rounding low-precision updater."""

from __future__ import annotations

import hashlib
from array import array
from typing import Sequence

from .accumulation import GradientAccumulator
from .format import LPFormat
from .kernels import native_sr_commit, sr_commit_python
from .native import load_native


class BaseVectorUpdater:
    """Common state and accumulation protocol for vector updaters."""

    policy = "base"

    def __init__(
        self,
        params: Sequence[float],
        *,
        seed: int = 20261210,
        lr: float = 0.01,
        beta: float = 0.9,
        mantissa_bits: int = 23,
        format_name: str | None = None,
    ):
        self.p: list[float] = [float(v) for v in params]
        self.n = len(self.p)
        self.mom: list[float] = [0.0] * self.n
        self.acc = GradientAccumulator(self.n)
        self.seed = int(seed) & ((1 << 64) - 1)
        self.lr = float(lr)
        self.beta = float(beta)
        self.fmt = LPFormat(
            mantissa_bits=int(mantissa_bits),
            name=format_name or f"lp{int(mantissa_bits)}",
        )
        self.step = 0

    # -- gradient accumulation (sum-then-divide) -------------------------
    def accumulate_sum(self, grad_sum: Sequence[float], n_samples: int) -> None:
        """Add an unnormalized gradient sum over ``n_samples``."""
        self.acc.add_sum(grad_sum, n_samples)

    def accumulate_weighted(self, grad: Sequence[float], weight: float = 1.0) -> None:
        """Add a weighted gradient vector (synthetic/equal-weight streams)."""
        self.acc.add_weighted(grad, weight)

    def pending_samples(self) -> int:
        return self.acc.total_samples

    def pending_microbatches(self) -> int:
        return self.acc.micro_batches

    def _resolved_grad(self, grad: Sequence[float] | None) -> list[float]:
        if grad is not None:
            if len(grad) != self.n:
                raise ValueError("gradient length mismatch")
            return [float(v) for v in grad]
        return self.acc.normalized()

    # -- optimizer step --------------------------------------------------
    def _apply(self, grad: Sequence[float], lr: float, beta: float) -> None:
        raise NotImplementedError

    def commit(
        self,
        grad: Sequence[float] | None = None,
        *,
        lr: float | None = None,
        beta: float | None = None,
    ) -> int:
        """Apply one optimizer step and return the new global step count."""
        resolved = self._resolved_grad(grad)
        self._apply(resolved, self.lr if lr is None else float(lr),
                    self.beta if beta is None else float(beta))
        self.step += 1
        self.acc.reset()
        return self.step

    # -- reproducibility / state ----------------------------------------
    def canonical_bytes(self) -> bytes:
        """Exact binary encoding of the updater's numeric state."""
        parts = [
            array("d", self.p).tobytes(),
            array("d", self.mom).tobytes(),
            array("d", self.acc.grad_sum).tobytes(),
            int(self.step).to_bytes(8, "little"),
            int(self.acc.total_samples).to_bytes(8, "little"),
            int(self.acc.micro_batches).to_bytes(8, "little"),
            str(self.fmt.mantissa_bits).encode("ascii"),
            str(self.seed).encode("ascii"),
        ]
        return b"|".join(parts)

    def fingerprint(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()

    def on_grid_violations(self) -> int:
        return sum(1 for value in self.p if not self.fmt.is_on_grid(value))

    def rounding_aux_element_count(self) -> int:
        """SR-specific auxiliary scalar state (coordinate PRNG is stateless)."""
        return 2  # seed + global step; the format width is configuration

    def state_dict(self) -> dict:
        return {
            "policy": self.policy,
            "seed": self.seed,
            "lr": self.lr,
            "beta": self.beta,
            "format": self.fmt.as_dict(),
            "step": self.step,
            "p": list(self.p),
            "mom": list(self.mom),
            "accumulator": self.acc.state(),
        }

    def load_state_dict(self, state: dict) -> None:
        if state.get("policy") != self.policy:
            raise ValueError(
                f"checkpoint policy {state.get('policy')!r} != {self.policy!r}")
        fmt = LPFormat.from_dict(state["format"])
        if fmt.mantissa_bits != self.fmt.mantissa_bits:
            self.fmt = fmt
        self.seed = int(state["seed"]) & ((1 << 64) - 1)
        self.lr = float(state["lr"])
        self.beta = float(state["beta"])
        self.step = int(state["step"])
        self.p = [float(v) for v in state["p"]]
        self.mom = [float(v) for v in state["mom"]]
        if len(self.p) != self.n or len(self.mom) != self.n:
            raise ValueError("checkpoint vector length mismatch")
        self.acc.load_state(state["accumulator"])


class SRUpdater(BaseVectorUpdater):
    """Low-precision parameter updater using stochastic rounding.

    Parameters
    ----------
    kernel:
        ``"auto"`` uses the bundled C kernel via ctypes when available and
        falls back to the bit-compatible pure-Python kernel; ``"native"``
        forces the C kernel (raises if unavailable); ``"python"`` forces the
        pure-Python coordinate-keyed kernel.
    """

    policy = "stochastic"

    def __init__(self, params: Sequence[float], *, kernel: str = "auto", **kwargs):
        super().__init__(params, **kwargs)
        if kernel not in ("auto", "native", "python"):
            raise ValueError(f"unknown kernel preference: {kernel!r}")
        self.kernel_pref = kernel
        self._lib = None
        self.backend = "python"
        if kernel in ("auto", "native"):
            self._lib = load_native()
            if self._lib is not None:
                self.backend = "native"
            elif kernel == "native":
                raise RuntimeError(
                    "native SR kernel unavailable; run python -m stochround.build_native")

    def _apply(self, grad: Sequence[float], lr: float, beta: float) -> None:
        if self.backend == "native" and self._lib is not None:
            native_sr_commit(
                self._lib, self.p, self.mom, grad, lr, beta,
                self.fmt.mantissa_bits, self.seed, self.step)
        else:
            sr_commit_python(
                self.p, self.mom, grad, lr, beta, self.fmt, self.seed, self.step)

    def uses_native(self) -> bool:
        return self.backend == "native"
