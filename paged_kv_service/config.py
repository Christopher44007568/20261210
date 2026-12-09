from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class KVConfig:
    page_tokens: int = 16
    kv_heads: int = 2
    head_dim: int = 16
    vocab_size: int = 80
    seed: int = 20261210
    eos_token: Optional[int] = None
    max_new_tokens: int = 8
    max_batch_size: int = 32
    prefix_cache_pages: int = 256
    logit_tolerance: float = 1e-5
    capacity_speedup_limit: float = 2.0
    cache_peak_ratio_limit: float = 1.2
    p95_latency_limit_ms: float = 120.0

    def __post_init__(self) -> None:
        if self.page_tokens < 1:
            raise ValueError("page_tokens must be positive")
        if self.kv_heads < 1:
            raise ValueError("kv_heads must be positive")
        if self.head_dim < 1:
            raise ValueError("head_dim must be positive")
        if self.vocab_size < 2:
            raise ValueError("vocab_size must be at least 2")
        if self.max_new_tokens < 0:
            raise ValueError("max_new_tokens must be non-negative")
        if self.max_batch_size < 1:
            raise ValueError("max_batch_size must be positive")
        if self.prefix_cache_pages < 0:
            raise ValueError("prefix_cache_pages must be non-negative")
        if self.eos_token is not None and not (0 <= self.eos_token < self.vocab_size):
            raise ValueError("eos_token is outside vocabulary")

    @property
    def kv_dim(self) -> int:
        return self.kv_heads * self.head_dim

    @property
    def kv_bytes_per_token(self) -> int:
        return 2 * self.kv_dim * 8

    @property
    def page_bytes(self) -> int:
        return self.page_tokens * self.kv_bytes_per_token

    @property
    def model_fingerprint(self) -> str:
        return (
            f"p{self.page_tokens}-h{self.kv_heads}-d{self.head_dim}-"
            f"v{self.vocab_size}-s{self.seed}"
        )
