from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class PageKey:
    start: int
    tokens: Tuple[int, ...]
    model_fingerprint: str


@dataclass
class PrefixEntry:
    page_id: int
    hit_count: int = 0
    last_used_step: int = 0


class PrefixRegistry:
    def __init__(self) -> None:
        self.entries: Dict[PageKey, PrefixEntry] = {}

    def lookup(self, key: PageKey, step: int = 0) -> Optional[int]:
        entry = self.entries.get(key)
        if entry is None:
            return None
        entry.hit_count += 1
        entry.last_used_step = step
        return entry.page_id

    def register(self, key: PageKey, page_id: int, step: int = 0) -> None:
        self.entries[key] = PrefixEntry(page_id=page_id, last_used_step=step)

    def remove(self, key: PageKey) -> Optional[int]:
        entry = self.entries.pop(key, None)
        return entry.page_id if entry is not None else None

    def evict_lru(self, max_entries: int) -> list[tuple[PageKey, int]]:
        evicted: list[tuple[PageKey, int]] = []
        while len(self.entries) > max_entries:
            key = min(
                self.entries,
                key=lambda candidate: (
                    self.entries[candidate].last_used_step,
                    self.entries[candidate].hit_count,
                    candidate.start,
                ),
            )
            page_id = self.remove(key)
            assert page_id is not None
            evicted.append((key, page_id))
        return evicted

    def __len__(self) -> int:
        return len(self.entries)
