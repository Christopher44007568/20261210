from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .config import KVConfig
from .errors import PageIntegrityError, RequestNotActiveError, UnknownRequestError
from .kernel import compute_logits
from .model import DeterministicAttentionModel
from .pages import PageMapping, PagePool
from .prefix import PageKey, PrefixRegistry
from .vectors import argmax


@dataclass
class RequestStepResult:
    request_id: str
    logits: List[float]
    token: int
    elapsed_ms: float
    generated_count: int
    finished: bool
    finished_reason: Optional[str]


@dataclass
class BatchStepResult:
    step_number: int
    request_ids: Tuple[str, ...]
    results: List[RequestStepResult]
    elapsed_ms: float

    @property
    def logits_by_id(self) -> Dict[str, List[float]]:
        return {result.request_id: result.logits for result in self.results}

    @property
    def tokens_by_id(self) -> Dict[str, int]:
        return {result.request_id: result.token for result in self.results}


@dataclass
class RequestSnapshot:
    request_id: str
    status: str
    prompt_length: int
    length: int
    page_count: int
    matched_prefix_blocks: int
    matched_prefix_tokens: int
    generated_tokens: List[int]
    generated_count: int
    max_new_tokens: int
    step_count: int
    finished_reason: Optional[str]
    last_logits: Optional[List[float]]


@dataclass
class ReleaseReport:
    request_id: str
    page_count: int
    freed_pages: int
    retained_shared_pages: int


@dataclass
class ReclaimReport:
    scrubbed_free_pages: int
    remapped_page_ids: int
    before: Dict[str, int]
    after: Dict[str, int]


@dataclass
class SequenceState:
    request_id: str
    tokens: List[int]
    prompt_length: int
    page_table: List[PageMapping]
    max_new_tokens: int
    matched_prefix_blocks: int = 0
    status: str = "active"
    generated_tokens: List[int] = field(default_factory=list)
    generated_count: int = 0
    step_count: int = 0
    finished_reason: Optional[str] = None
    last_logits: Optional[List[float]] = None
    created_step: int = 0


class PagedKVService:
    def __init__(
        self,
        config: Optional[KVConfig] = None,
        *,
        enable_prefix_sharing: bool = True,
        model: Optional[DeterministicAttentionModel] = None,
    ) -> None:
        self.config = config or KVConfig()
        self.model = model or DeterministicAttentionModel(self.config)
        self.pool = PagePool(self.config)
        self.registry: Optional[PrefixRegistry] = (
            PrefixRegistry() if enable_prefix_sharing else None
        )
        self.sequences: Dict[str, SequenceState] = {}
        self.order: List[str] = []
        self.lock = threading.RLock()
        self.step_number = 0
        self.request_latency_samples_ms: List[float] = []
        self.batch_latency_samples_ms: List[float] = []
        self._request_counter = 0
        self.total_requests_submitted = 0

    @property
    def prefix_sharing_enabled(self) -> bool:
        return self.registry is not None

    def submit(
        self,
        tokens: Sequence[int],
        request_id: Optional[str] = None,
        max_new_tokens: Optional[int] = None,
    ) -> RequestSnapshot:
        prompt_tokens = self._validate_tokens(tokens)
        limit = self.config.max_new_tokens if max_new_tokens is None else max_new_tokens
        if limit < 0:
            raise ValueError("max_new_tokens must be non-negative")

        with self.lock:
            self._request_counter += 1
            self.total_requests_submitted += 1
            request_id = request_id or f"request-{self._request_counter:04d}"
            if request_id in self.sequences:
                raise ValueError(f"request id {request_id!r} already exists")

            state = SequenceState(
                request_id=request_id,
                tokens=list(prompt_tokens),
                prompt_length=len(prompt_tokens),
                page_table=[],
                max_new_tokens=limit,
                created_step=self.step_number,
            )
            self._prefill(state)
            state.last_logits = self._compute_logits(state)

            if limit == 0:
                state.status = "finished"
                state.finished_reason = "max_new_tokens"
            elif (
                self.config.eos_token is not None
                and prompt_tokens[-1] == self.config.eos_token
            ):
                state.status = "finished"
                state.finished_reason = "eos"

            self.sequences[request_id] = state
            self.order.append(request_id)
            return self.snapshot(request_id)

    def step(
        self,
        request_ids: Optional[Sequence[str]] = None,
        batch_size: Optional[int] = None,
    ) -> BatchStepResult:
        with self.lock:
            if request_ids is None:
                selected = [
                    request_id
                    for request_id in self.order
                    if self.sequences[request_id].status == "active"
                ]
                limit = self.config.max_batch_size if batch_size is None else batch_size
                if limit < 1:
                    raise ValueError("batch_size must be positive")
                selected = selected[:limit]
            else:
                selected = list(request_ids)
                if not selected:
                    raise ValueError("request_ids must not be empty")
                if len(set(selected)) != len(selected):
                    raise ValueError("request_ids must not contain duplicates")
                for request_id in selected:
                    if request_id not in self.sequences:
                        raise UnknownRequestError(f"unknown request {request_id!r}")

            self.step_number += 1
            step_number = self.step_number
            started_at = time.perf_counter()
            results: List[RequestStepResult] = []

            for request_id in selected:
                state = self.sequences[request_id]
                if state.status != "active":
                    raise RequestNotActiveError(
                        f"request {request_id!r} is {state.status}"
                    )

                request_started = time.perf_counter()
                logits = self._compute_logits(state)
                token = argmax(logits)
                state.tokens.append(token)
                state.generated_tokens.append(token)
                self._append_decoded_token(state, token)
                state.generated_count += 1
                state.step_count += 1
                state.last_logits = logits

                finished = False
                reason: Optional[str] = None
                if self.config.eos_token is not None and token == self.config.eos_token:
                    finished = True
                    reason = "eos"
                elif state.generated_count >= state.max_new_tokens:
                    finished = True
                    reason = "max_new_tokens"
                if finished:
                    state.status = "finished"
                    state.finished_reason = reason

                elapsed_ms = (time.perf_counter() - request_started) * 1000.0
                self.request_latency_samples_ms.append(elapsed_ms)
                results.append(
                    RequestStepResult(
                        request_id=request_id,
                        logits=logits,
                        token=token,
                        elapsed_ms=elapsed_ms,
                        generated_count=state.generated_count,
                        finished=finished,
                        finished_reason=reason,
                    )
                )

            elapsed_ms = (time.perf_counter() - started_at) * 1000.0
            self.batch_latency_samples_ms.append(elapsed_ms)
            return BatchStepResult(
                step_number=step_number,
                request_ids=tuple(selected),
                results=results,
                elapsed_ms=elapsed_ms,
            )

    def advance_one(self, request_id: str) -> RequestStepResult:
        return self.step([request_id]).results[0]

    def logits(self, request_id: str) -> List[float]:
        with self.lock:
            state = self._require_state(request_id)
            logits = self._compute_logits(state)
            state.last_logits = logits
            return list(logits)

    def snapshot(self, request_id: str) -> RequestSnapshot:
        with self.lock:
            state = self._require_state(request_id)
            return RequestSnapshot(
                request_id=state.request_id,
                status=state.status,
                prompt_length=state.prompt_length,
                length=len(state.tokens),
                page_count=len(state.page_table),
                matched_prefix_blocks=state.matched_prefix_blocks,
                matched_prefix_tokens=state.matched_prefix_blocks
                * self.config.page_tokens,
                generated_tokens=list(state.generated_tokens),
                generated_count=state.generated_count,
                max_new_tokens=state.max_new_tokens,
                step_count=state.step_count,
                finished_reason=state.finished_reason,
                last_logits=None if state.last_logits is None else list(state.last_logits),
            )

    def release(self, request_id: str) -> ReleaseReport:
        with self.lock:
            if request_id not in self.sequences:
                raise UnknownRequestError(f"unknown request {request_id!r}")
            state = self.sequences.pop(request_id)
            self.order.remove(request_id)
            page_count = len(state.page_table)
            freed_pages = 0
            retained_shared_pages = 0
            owner = f"sequence:{request_id}"
            for mapping in state.page_table:
                remaining = self.pool.release(mapping.page_id, owner)
                if remaining == 0:
                    freed_pages += 1
                else:
                    retained_shared_pages += 1
            state.page_table.clear()
            return ReleaseReport(
                request_id=request_id,
                page_count=page_count,
                freed_pages=freed_pages,
                retained_shared_pages=retained_shared_pages,
            )

    def release_all(self) -> List[ReleaseReport]:
        with self.lock:
            request_ids = list(self.order)
        return [self.release(request_id) for request_id in request_ids]

    def reclaim_fragments(self, *, compact: bool = True) -> ReclaimReport:
        with self.lock:
            before = self.pool.stats()
            scrubbed = self.pool.scrub_free_pages()
            old_to_new = self.pool.compact_address_space() if compact else {}
            if old_to_new:
                self._remap_page_ids(old_to_new)
            after = self.pool.stats()
            return ReclaimReport(
                scrubbed_free_pages=scrubbed,
                remapped_page_ids=len(old_to_new),
                before=before,
                after=after,
            )

    def compact_pages(self) -> ReclaimReport:
        return self.reclaim_fragments(compact=True)

    def evict_prefix_cache(self, max_entries: Optional[int] = None) -> List[Tuple[PageKey, int]]:
        if self.registry is None:
            return []
        limit = self.config.prefix_cache_pages if max_entries is None else max_entries
        with self.lock:
            evicted = self.registry.evict_lru(limit)
            for _, page_id in evicted:
                self.pool.release(page_id, "prefix-registry")
            return evicted

    def cache_stats(self) -> Dict[str, object]:
        with self.lock:
            active = sum(state.status == "active" for state in self.sequences.values())
            finished = len(self.sequences) - active
            request_p95 = _percentile(self.request_latency_samples_ms, 95)
            batch_p95 = _percentile(self.batch_latency_samples_ms, 95)
            return {
                "pool": self.pool.stats(),
                "prefix_entries": 0 if self.registry is None else len(self.registry),
                "requests_total": self.total_requests_submitted,
                "active_requests": active,
                "finished_requests": finished,
                "request_latency_p95_ms": request_p95,
                "batch_latency_p95_ms": batch_p95,
                "request_latency_samples": len(self.request_latency_samples_ms),
                "batch_latency_samples": len(self.batch_latency_samples_ms),
            }

    def _validate_tokens(self, tokens: Sequence[int]) -> List[int]:
        try:
            normalized = list(tokens)
        except TypeError as exc:
            raise TypeError("tokens must be an integer sequence") from exc
        if not normalized:
            raise ValueError("tokens must not be empty")
        for token in normalized:
            if isinstance(token, bool) or not isinstance(token, int):
                raise ValueError("token ids must be integers")
            if not 0 <= token < self.config.vocab_size:
                raise ValueError(
                    f"token id {token} outside [0, {self.config.vocab_size - 1}]"
                )
        return normalized

    def _require_state(self, request_id: str) -> SequenceState:
        state = self.sequences.get(request_id)
        if state is None:
            raise UnknownRequestError(f"unknown request {request_id!r}")
        return state

    def _prefill(self, state: SequenceState) -> None:
        tokens = state.tokens
        page_tokens = self.config.page_tokens
        matched_blocks = 0

        if self.registry is not None:
            full_blocks = len(tokens) // page_tokens
            for block_index in range(full_blocks):
                start = block_index * page_tokens
                block = tuple(tokens[start : start + page_tokens])
                key = PageKey(start, block, self.config.model_fingerprint)
                page_id = self.registry.lookup(key, state.created_step)
                if page_id is None:
                    break
                page = self.pool.pages[page_id]
                if page.key != key or page.valid_tokens != page_tokens or page.refcount <= 0:
                    self.registry.remove(key)
                    break
                self.pool.acquire(page, f"sequence:{state.request_id}")
                state.page_table.append(PageMapping(page_id, page.generation))
                matched_blocks += 1

        matched_tokens = matched_blocks * page_tokens
        for start in range(matched_tokens, len(tokens), page_tokens):
            chunk = tokens[start : start + page_tokens]
            page = self.pool.allocate(f"sequence:{state.request_id}")
            self._write_tokens(page, chunk, 0)
            state.page_table.append(PageMapping(page.page_id, page.generation))
            if len(chunk) == page_tokens and self.registry is not None:
                self._publish_page(state, page, start, tuple(chunk))

        state.matched_prefix_blocks = matched_blocks

    def _append_decoded_token(self, state: SequenceState, token: int) -> None:
        page_tokens = self.config.page_tokens
        if not state.page_table:
            page = self.pool.allocate(f"sequence:{state.request_id}")
            state.page_table.append(PageMapping(page.page_id, page.generation))
            local_position = 0
        else:
            mapping = state.page_table[-1]
            page = self.pool.pages[mapping.page_id]
            if page.valid_tokens >= page_tokens:
                page = self.pool.allocate(f"sequence:{state.request_id}")
                state.page_table.append(PageMapping(page.page_id, page.generation))
                local_position = 0
            else:
                local_position = page.valid_tokens

        self._write_tokens(page, [token], local_position)
        if page.valid_tokens == page_tokens and self.registry is not None:
            page_index = len(state.page_table) - 1
            start = page_index * page_tokens
            block = tuple(state.tokens[start : start + page_tokens])
            self._publish_page(state, page, start, block)

    def _write_tokens(self, page: KVPage, tokens: Sequence[int], local_start: int) -> None:
        for offset, token in enumerate(tokens):
            key = self.model.token_k[token]
            value = self.model.token_v[token]
            page.write_token(local_start + offset, key, value)

    def _publish_page(
        self,
        state: SequenceState,
        page: KVPage,
        start: int,
        block: Tuple[int, ...],
    ) -> None:
        key = PageKey(start, block, self.config.model_fingerprint)
        page.key = key
        page.content_digest = page.digest()
        assert self.registry is not None
        self.registry.register(key, page.page_id, self.step_number)
        self.pool.acquire(page, "prefix-registry")
        if len(self.registry) > self.config.prefix_cache_pages:
            evicted = self.registry.evict_lru(self.config.prefix_cache_pages)
            for _, evicted_page_id in evicted:
                self.pool.release(evicted_page_id, "prefix-registry")

    def _compute_logits(self, state: SequenceState) -> List[float]:
        pages: List[KVPage] = []
        for mapping in state.page_table:
            try:
                page = self.pool.pages[mapping.page_id]
            except IndexError as exc:
                raise PageIntegrityError(f"unknown page id {mapping.page_id}") from exc
            if page.page_id != mapping.page_id or page.generation != mapping.generation:
                raise PageIntegrityError(
                    f"stale page mapping {mapping.page_id}:{mapping.generation}"
                )
            pages.append(page)
        return compute_logits(self.config, self.model, state.tokens[-1], pages)

    def _remap_page_ids(self, old_to_new: Dict[int, int]) -> None:
        for state in self.sequences.values():
            for mapping in state.page_table:
                mapping.page_id = old_to_new[mapping.page_id]
        if self.registry is not None:
            for key, entry in list(self.registry.entries.items()):
                entry.page_id = old_to_new[entry.page_id]


def _percentile(samples: Sequence[float], percentile: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    if len(ordered) == 1:
        return ordered[0]
    rank = (percentile / 100.0) * (len(ordered) - 1)
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = rank - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction
