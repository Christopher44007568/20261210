"""Coordinate-addressed sharded parameter updates.

A :class:`ShardPlan` partitions the logical parameter vector into shards using
contiguous (block) or strided coordinates, optionally with explicit uneven
shard sizes (empty shards allowed).  Every random word is derived from the
*global* coordinate, so assembling shard outputs is bit-identical to a single
unsharded updater, independent of shard count, partition mode or execution
order.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .accumulation import GradientAccumulator
from .format import LPFormat
from .kernels import sr_commit_python


@dataclass(frozen=True)
class Shard:
    shard_id: int
    coords: tuple[int, ...]

    @property
    def size(self) -> int:
        return len(self.coords)


class ShardPlan:
    """Partition ``n`` logical parameters into shards."""

    def __init__(
        self,
        n: int,
        num_shards: int = 1,
        mode: str = "block",
        sizes: Sequence[int] | None = None,
    ):
        if n < 0:
            raise ValueError("n must be non-negative")
        self.n = int(n)
        self.mode = mode
        if sizes is not None:
            sizes = [int(s) for s in sizes]
            if sum(sizes) != self.n or any(s < 0 for s in sizes):
                raise ValueError("explicit shard sizes must be non-negative and sum to n")
            coords_list: list[tuple[int, ...]] = []
            cursor = 0
            for size in sizes:
                coords_list.append(tuple(range(cursor, cursor + size)))
                cursor += size
            self.shards = [Shard(sid, coords) for sid, coords in enumerate(coords_list)]
        elif mode == "block":
            if num_shards < 1:
                raise ValueError("num_shards must be >= 1")
            base, remainder = divmod(self.n, num_shards)
            sizes = [base + (1 if sid < remainder else 0) for sid in range(num_shards)]
            coords_list = []
            cursor = 0
            for size in sizes:
                coords_list.append(tuple(range(cursor, cursor + size)))
                cursor += size
            self.shards = [Shard(sid, coords) for sid, coords in enumerate(coords_list)]
        elif mode == "strided":
            if num_shards < 1:
                raise ValueError("num_shards must be >= 1")
            self.shards = [
                Shard(sid, tuple(range(sid, self.n, num_shards)))
                for sid in range(num_shards)
            ]
        else:
            raise ValueError(f"unknown partition mode: {mode!r}")

    @property
    def num_shards(self) -> int:
        return len(self.shards)

    def global_coords(self) -> list[int]:
        """All logical coordinates in canonical ascending order."""
        return list(range(self.n))

    def assemble(self, shard_params: Sequence[Sequence[float]]) -> list[float]:
        """Place per-shard local vectors back into global coordinate order."""
        if len(shard_params) != self.num_shards:
            raise ValueError("one parameter vector per shard required")
        assembled = [0.0] * self.n
        for shard, values in zip(self.shards, shard_params):
            if len(values) != shard.size:
                raise ValueError(
                    f"shard {shard.shard_id} expected {shard.size} values, got {len(values)}")
            for coord, value in zip(shard.coords, values):
                assembled[coord] = float(value)
        return assembled

    def as_dict(self) -> dict:
        return {
            "n": self.n,
            "mode": self.mode,
            "num_shards": self.num_shards,
            "sizes": [shard.size for shard in self.shards],
        }


class ShardedSRUpdater:
    """Stochastic-rounding updater with one state slice per shard."""

    policy = "sharded-stochastic"

    def __init__(
        self,
        params: Sequence[float],
        plan: ShardPlan,
        *,
        seed: int = 20261210,
        lr: float = 0.01,
        beta: float = 0.9,
        mantissa_bits: int = 23,
    ):
        if len(params) != plan.n:
            raise ValueError("parameter length does not match shard plan")
        self.plan = plan
        self.seed = int(seed) & ((1 << 64) - 1)
        self.lr = float(lr)
        self.beta = float(beta)
        self.fmt = LPFormat(mantissa_bits=int(mantissa_bits),
                            name=f"lp{int(mantissa_bits)}")
        self.step = 0
        self.shard_p: list[list[float]] = [
            [float(params[coord]) for coord in shard.coords] for shard in plan.shards
        ]
        self.shard_mom: list[list[float]] = [
            [0.0] * shard.size for shard in plan.shards
        ]
        self.shard_acc: list[GradientAccumulator] = [
            GradientAccumulator(shard.size) for shard in plan.shards
        ]

    def accumulate_global(self, grad_sum: Sequence[float], n_samples: int) -> None:
        """Distribute a global unnormalized gradient sum to all shards."""
        if len(grad_sum) != self.plan.n:
            raise ValueError("global gradient length mismatch")
        for sid, shard in enumerate(self.plan.shards):
            local_sum = [grad_sum[coord] for coord in shard.coords]
            self.shard_acc[sid].add_sum(local_sum, n_samples)

    def accumulate_shard(self, shard_id: int, grad_sum_local: Sequence[float],
                         n_samples: int) -> None:
        self.shard_acc[shard_id].add_sum(grad_sum_local, n_samples)

    def commit(
        self,
        grad_global: Sequence[float] | None = None,
        *,
        lr: float | None = None,
        beta: float | None = None,
        order: Sequence[int] | None = None,
    ) -> int:
        """Update every shard once.

        ``grad_global`` may be supplied for a direct (already normalized)
        global gradient; otherwise each shard commits its accumulated sum.
        ``order`` permutes shard execution and must not change results.
        """
        use_lr = self.lr if lr is None else float(lr)
        use_beta = self.beta if beta is None else float(beta)
        shard_order = list(range(self.plan.num_shards)) if order is None else list(order)
        if sorted(shard_order) != list(range(self.plan.num_shards)):
            raise ValueError("order must be a permutation of shard ids")
        for sid in shard_order:
            shard = self.plan.shards[sid]
            if grad_global is not None:
                grad_local = [grad_global[coord] for coord in shard.coords]
            else:
                grad_local = self.shard_acc[sid].normalized()
            sr_commit_python(
                self.shard_p[sid], self.shard_mom[sid], grad_local,
                use_lr, use_beta, self.fmt, self.seed, self.step,
                coords=shard.coords)
            self.shard_acc[sid].reset()
        self.step += 1
        return self.step

    def assemble(self) -> list[float]:
        return self.plan.assemble(self.shard_p)

    def on_grid_violations(self) -> int:
        return sum(self.fmt.is_on_grid(v) is False
                   for shard_params in self.shard_p for v in shard_params)

    def fingerprint(self) -> str:
        import hashlib
        from array import array

        assembled = self.assemble()
        digest = hashlib.sha256()
        digest.update(array("d", assembled).tobytes())
        digest.update(int(self.step).to_bytes(8, "little"))
        digest.update(str(self.fmt.mantissa_bits).encode())
        digest.update(str(self.seed).encode())
        return digest.hexdigest()

    def state_dict(self) -> dict:
        return {
            "policy": self.policy,
            "seed": self.seed,
            "lr": self.lr,
            "beta": self.beta,
            "format": self.fmt.as_dict(),
            "step": self.step,
            "plan": self.plan.as_dict(),
            "shards": [
                {
                    "coords": list(shard.coords),
                    "p": list(self.shard_p[sid]),
                    "mom": list(self.shard_mom[sid]),
                    "accumulator": self.shard_acc[sid].state(),
                }
                for sid, shard in enumerate(self.plan.shards)
            ],
        }

    @classmethod
    def from_state_dict(cls, state: dict) -> "ShardedSRUpdater":
        if state.get("policy") != cls.policy:
            raise ValueError("checkpoint policy mismatch for sharded updater")
        plan_info = state["plan"]
        coords_list = [tuple(s["coords"]) for s in state["shards"]]
        sizes = [len(c) for c in coords_list]
        plan = ShardPlan(plan_info["n"], mode=plan_info["mode"], sizes=sizes)
        updater = cls(
            [0.0] * plan.n, plan,
            seed=state["seed"], lr=state["lr"], beta=state["beta"],
            mantissa_bits=state["format"]["mantissa_bits"])
        updater.step = int(state["step"])
        for sid, shard_state in enumerate(state["shards"]):
            updater.shard_p[sid] = [float(v) for v in shard_state["p"]]
            updater.shard_mom[sid] = [float(v) for v in shard_state["mom"]]
            updater.shard_acc[sid].load_state(shard_state["accumulator"])
        return updater
