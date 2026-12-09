from __future__ import annotations

import hashlib
from array import array
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .config import KVConfig
from .errors import PageIntegrityError


@dataclass
class PageMapping:
    page_id: int
    generation: int


class KVPage:
    __slots__ = (
        "page_id",
        "generation",
        "page_tokens",
        "kv_dim",
        "k",
        "v",
        "valid_tokens",
        "refcount",
        "owners",
        "key",
        "content_digest",
    )

    def __init__(self, page_id: int, config: KVConfig) -> None:
        self.page_id = page_id
        self.generation = 1
        self.page_tokens = config.page_tokens
        self.kv_dim = config.kv_dim
        payload_size = config.page_tokens * config.kv_dim
        self.k = array("d", [0.0]) * payload_size
        self.v = array("d", [0.0]) * payload_size
        self.valid_tokens = 0
        self.refcount = 0
        self.owners: Set[str] = set()
        self.key: Optional[object] = None
        self.content_digest: Optional[str] = None

    def clear_payload(self) -> None:
        self.k = array("d", [0.0]) * len(self.k)
        self.v = array("d", [0.0]) * len(self.v)
        self.valid_tokens = 0
        self.key = None
        self.content_digest = None

    def prepare_reuse(self) -> None:
        self.generation += 1
        self.clear_payload()

    def write_token(self, local_position: int, key: Sequence[float], value: Sequence[float]) -> None:
        offset = local_position * self.kv_dim
        for index, item in enumerate(key):
            self.k[offset + index] = item
        for index, item in enumerate(value):
            self.v[offset + index] = item
        self.valid_tokens = max(self.valid_tokens, local_position + 1)

    def digest(self) -> str:
        digest = hashlib.sha256()
        digest.update(self.k.tobytes())
        digest.update(self.v.tobytes())
        return digest.hexdigest()

    def logical_bytes(self) -> int:
        return self.page_tokens * self.kv_dim * 2 * 8


class PagePool:
    def __init__(self, config: KVConfig) -> None:
        self.config = config
        self.pages: List[KVPage] = []
        self.free_ids: List[int] = []
        self.live_page_count = 0
        self.peak_live_pages = 0
        self.recycled_allocations = 0
        self.created_pages = 0

    def allocate(self, owner: str) -> KVPage:
        if self.free_ids:
            page_id = self.free_ids.pop()
            page = self.pages[page_id]
            page.prepare_reuse()
            self.recycled_allocations += 1
        else:
            page_id = len(self.pages)
            page = KVPage(page_id, self.config)
            self.pages.append(page)
            self.created_pages += 1

        page.page_id = page_id
        page.refcount = 1
        page.owners = {owner}
        self.live_page_count += 1
        if self.live_page_count > self.peak_live_pages:
            self.peak_live_pages = self.live_page_count
        return page

    def acquire(self, page: KVPage, owner: str) -> None:
        if page.refcount <= 0:
            raise PageIntegrityError(f"cannot acquire free page {page.page_id}")
        page.refcount += 1
        page.owners.add(owner)

    def release(self, page_id: int, owner: str) -> int:
        if page_id < 0 or page_id >= len(self.pages):
            raise PageIntegrityError(f"unknown page id {page_id}")
        page = self.pages[page_id]
        if owner not in page.owners:
            raise PageIntegrityError(
                f"owner {owner!r} does not hold page {page_id}; owners={sorted(page.owners)}"
            )
        page.owners.remove(owner)
        page.refcount -= 1
        if page.refcount < 0:
            raise PageIntegrityError(f"page {page_id} reference count became negative")
        if page.refcount == 0:
            page.clear_payload()
            self.live_page_count -= 1
            self.free_ids.append(page_id)
        return page.refcount

    def compact_address_space(self) -> Dict[int, int]:
        live_pages = [page for page in self.pages if page.refcount > 0]
        free_pages = [page for page in self.pages if page.refcount == 0]
        ordered = live_pages + free_pages
        old_to_new: Dict[int, int] = {}
        for new_id, page in enumerate(ordered):
            old_to_new[page.page_id] = new_id
            page.page_id = new_id
        self.pages = ordered
        self.free_ids = list(range(len(live_pages), len(ordered)))
        return old_to_new

    def scrub_free_pages(self) -> int:
        for page_id in self.free_ids:
            self.pages[page_id].clear_payload()
        return len(self.free_ids)

    def stats(self) -> Dict[str, int]:
        return {
            "total_pages": len(self.pages),
            "live_pages": self.live_page_count,
            "free_pages": len(self.free_ids),
            "peak_live_pages": self.peak_live_pages,
            "created_pages": self.created_pages,
            "recycled_allocations": self.recycled_allocations,
            "page_tokens": self.config.page_tokens,
            "kv_dim": self.config.kv_dim,
            "page_bytes": self.config.page_bytes,
        }
