"""Pluggable transport for the collective layer.

``LocalTransport`` is an in-process transport that moves real bytes (actual
copies through a mailbox, i.e. the "wire") and optionally paces itself with
the standard alpha-beta network model:

    message_cost = latency_s  (alpha)  +  nbytes / bandwidth_bps  (beta)

It can shuffle delivery order to prove that the engine's results and
per-element receive counts do not depend on arrival ordering.
"""
from __future__ import annotations

import random
import time

import numpy as np


class LocalTransport:
    def __init__(
        self,
        seed: int | None = None,
        bandwidth_bps: float | None = None,
        latency_s: float = 0.0,
        track_receives: bool = False,
    ) -> None:
        self._rng = random.Random(seed)
        self.bandwidth_bps = bandwidth_bps
        self.latency_s = latency_s
        self.wire_bytes = 0
        self.messages = 0
        self._credit = 0.0
        self.receive_log: list[tuple[int, int, int]] | None = [] if track_receives else None

    def _pace(self, nbytes: int) -> None:
        self.wire_bytes += nbytes
        self.messages += 1
        if self.bandwidth_bps:
            # Accumulate the alpha-beta cost and sleep in coarse slices;
            # per-message sleeps would drown in OS scheduler granularity.
            self._credit += nbytes / self.bandwidth_bps + self.latency_s
            if self._credit >= 1e-3:
                time.sleep(self._credit)
                self._credit = 0.0

    def flush(self) -> None:
        """Sleep off any remaining accumulated wire time."""
        if self._credit > 0.0:
            time.sleep(self._credit)
            self._credit = 0.0

    def exchange(self, messages: list[tuple[int, np.ndarray]]) -> list[tuple[int, np.ndarray]]:
        """Move each (src_rank, payload) message onto the wire.

        Returns the stored messages in delivery order (shuffled when a seed
        is set).  Payloads are copied: the sender may reuse its buffer.
        """
        box = []
        for src, payload in messages:
            stored = payload.copy()
            self._pace(stored.nbytes)
            box.append((src, stored))
        self._rng.shuffle(box)
        return box

    def deliver(self, dst: int, payload: np.ndarray, elem_offset: int) -> None:
        """Deliver a result chunk to rank ``dst`` (the receive side copy is
        performed by the caller into its output buffer)."""
        self._pace(payload.nbytes)
        if self.receive_log is not None:
            self.receive_log.append((dst, elem_offset, int(payload.size)))

    def receive_counts(self, n_ranks: int, numel: int) -> np.ndarray:
        """Per-(rank, element) receive counts gathered from the delivery log."""
        counts = np.zeros((n_ranks, numel), dtype=np.int32)
        for dst, offset, size in self.receive_log or []:
            counts[dst, offset:offset + size] += 1
        return counts
