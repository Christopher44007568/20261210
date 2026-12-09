from __future__ import annotations

import array
import ctypes
import math
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from ._native import BytesNative, U64Native

UINT64_MAX = (1 << 64) - 1


@dataclass(frozen=True)
class Candidate:
    key: Any
    count: int
    error_bound: int

    @property
    def lower_count(self) -> int:
        return self.count

    @property
    def upper_count(self) -> int:
        return self.count + self.error_bound

    def meets_threshold(self, threshold: int) -> bool:
        return self.count >= threshold

    def possible_at_threshold(self, threshold: int) -> bool:
        return self.upper_count >= threshold


class FrequentCandidateSummary:
    """Bounded Misra-Gries frequent-candidate summary with merge and reset."""

    def __init__(self, candidate_slots: int = 512, key_kind: str = "auto"):
        if not isinstance(candidate_slots, int) or isinstance(candidate_slots, bool):
            raise TypeError("candidate_slots must be an integer")
        if candidate_slots <= 0:
            raise ValueError("candidate_slots must be positive")
        if key_kind not in ("auto", "uint64", "bytes"):
            raise ValueError("key_kind must be 'auto', 'uint64', or 'bytes'")

        self.candidate_slots = candidate_slots
        self.key_kind = key_kind
        self._u64: U64Native | None = None
        self._bytes: BytesNative | None = None
        self._closed = False

        if key_kind == "uint64":
            self._u64 = U64Native(candidate_slots)
        elif key_kind == "bytes":
            self._bytes = BytesNative(candidate_slots)

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("summary is closed")

    def update(self, key: Any) -> None:
        self.update_many([key])

    def update_many(self, keys: Iterable[Any]) -> None:
        self._require_open()

        if self._u64 is not None:
            self._update_u64(keys)
            return
        if self._bytes is not None:
            self._update_bytes(keys)
            return

        materialized = list(keys)
        if not materialized:
            return

        if all(self._is_uint64_key(key) for key in materialized):
            self._u64 = U64Native(self.candidate_slots)
            self._update_u64(materialized)
        else:
            self._bytes = BytesNative(self.candidate_slots)
            self._update_bytes(materialized)

    @staticmethod
    def _is_uint64_key(key: Any) -> bool:
        return isinstance(key, int) and not isinstance(key, bool) and 0 <= key <= UINT64_MAX

    def _update_u64(self, keys: Iterable[Any]) -> None:
        native = self._u64
        assert native is not None

        if isinstance(keys, array.array) and keys.typecode == "Q":
            address, count = keys.buffer_info()
            native.update_pointer(address, count)
            return

        if isinstance(keys, (list, tuple)):
            values = keys
        else:
            values = list(keys)

        for key in values:
            if not self._is_uint64_key(key):
                raise TypeError("uint64 summary requires non-negative 64-bit integer keys")

        packed = (ctypes.c_uint64 * len(values))(*values)
        native.update_pointer(ctypes.addressof(packed), len(values))

    def _update_bytes(self, keys: Iterable[Any]) -> None:
        native = self._bytes
        assert native is not None
        if not isinstance(keys, Sequence) or isinstance(keys, (str, bytes)):
            keys = list(keys)
        native.update(keys)

    def reset(self) -> None:
        self._require_open()
        if self._u64 is not None:
            self._u64.reset()
        if self._bytes is not None:
            self._bytes.reset()

    def merge(self, other: "FrequentCandidateSummary") -> "FrequentCandidateSummary":
        self._require_open()
        if self._closed or other._closed:
            raise RuntimeError("cannot merge a closed summary")

        if self._u64 is not None or other._u64 is not None:
            if self._bytes is not None or other._bytes is not None:
                raise TypeError("cannot merge uint64 and bytes summaries")
            if self._u64 is None:
                self._u64 = U64Native(self.candidate_slots)
            if other._u64 is None:
                raise ValueError("cannot merge an uninitialized auto summary")
            self._u64.merge(other._u64)
            return self

        if self._bytes is not None or other._bytes is not None:
            if self._u64 is not None or other._u64 is not None:
                raise TypeError("cannot merge uint64 and bytes summaries")
            if self._bytes is None:
                self._bytes = BytesNative(self.candidate_slots)
            if other._bytes is None:
                raise ValueError("cannot merge an uninitialized auto summary")
            self._bytes.merge(other._bytes)
            return self

        return self

    @classmethod
    def merge_shards(cls, shards: Sequence["FrequentCandidateSummary"],
                      candidate_slots: int | None = None,
                      key_kind: str | None = None) -> "FrequentCandidateSummary":
        if not shards:
            return cls(candidate_slots=candidate_slots or 512, key_kind=key_kind or "auto")

        first = shards[0]
        kind = key_kind or first.key_kind
        slots = candidate_slots or first.candidate_slots
        merged = cls(candidate_slots=slots, key_kind=kind)
        for shard in shards:
            merged.merge(shard)
        return merged

    def candidates(self) -> list[Candidate]:
        if self._u64 is not None:
            native = self._u64
            return [
                Candidate(key=key, count=count, error_bound=native.error_bound)
                for key, count in native.snapshot()
            ]
        if self._bytes is not None:
            native = self._bytes
            return [
                Candidate(key=key, count=count, error_bound=native.error_bound)
                for key, count in native.snapshot()
            ]
        return []

    def counts(self) -> dict[Any, int]:
        return {candidate.key: candidate.count for candidate in self.candidates()}

    def report_threshold(self, threshold: int,
                         threshold_ratio: float | None = None,
                         include_possible: bool = True) -> list[Candidate]:
        if threshold_ratio is not None:
            threshold = max(1, math.ceil(threshold_ratio * self.total_updates))

        result = []
        for candidate in self.candidates():
            if candidate.count >= threshold or (
                include_possible and candidate.possible_at_threshold(threshold)
            ):
                result.append(candidate)
        return result

    @property
    def total_updates(self) -> int:
        if self._u64 is not None:
            return self._u64.total
        if self._bytes is not None:
            return self._bytes.total
        return 0

    @property
    def candidate_count(self) -> int:
        if self._u64 is not None:
            return self._u64.candidate_count
        if self._bytes is not None:
            return self._bytes.candidate_count
        return 0

    @property
    def error_bound(self) -> int:
        if self._u64 is not None:
            return self._u64.error_bound
        if self._bytes is not None:
            return self._bytes.error_bound
        return 0

    def state_info(self) -> dict[str, int | str]:
        if self._u64 is not None:
            native = self._u64
            return {
                "key_kind": "uint64",
                "reserved_slots": native.capacity,
                "active_candidates": native.candidate_count,
                "total_updates": native.total,
                "error_bound": native.error_bound,
                "native_bytes": native.state_bytes,
            }
        if self._bytes is not None:
            native = self._bytes
            return {
                "key_kind": "bytes",
                "reserved_slots": native.capacity,
                "active_candidates": native.candidate_count,
                "total_updates": native.total,
                "error_bound": native.error_bound,
                "native_bytes": native.state_bytes,
            }
        return {
            "key_kind": self.key_kind,
            "reserved_slots": self.candidate_slots,
            "active_candidates": 0,
            "total_updates": 0,
            "error_bound": 0,
            "native_bytes": 0,
        }

    def close(self) -> None:
        if not self._closed:
            if self._u64 is not None:
                self._u64.close()
            if self._bytes is not None:
                self._bytes.close()
            self._u64 = None
            self._bytes = None
            self._closed = True

    def __enter__(self) -> "FrequentCandidateSummary":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
