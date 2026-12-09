"""High-level Scanner API for the multiscan native engine."""
from __future__ import annotations

from typing import Iterable, NamedTuple

from . import _native
from .reference import normalize_patterns, to_bytes


class Hit(NamedTuple):
    pid: int
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start


class Scanner:
    """A dynamic multi-pattern scanner backed by the C11 core.

    Patterns are registered in order; ``pid`` is the 0-based registration
    index. ``scan`` returns canonically ordered :class:`Hit` objects.
    ``update`` atomically replaces the whole pattern set on the same native
    scanner (the generation counter advances), so a later scan can never
    return hits from a previous pattern set.
    """

    def __init__(self, patterns: Iterable, ignore_case: bool = False):
        self._default_ignore_case = bool(ignore_case)
        self._specs = normalize_patterns(patterns, self._default_ignore_case)
        self._handle = _native.create_scanner(
            [(data, mode) for data, mode in self._specs]
        )
        self._closed = False

    @property
    def generation(self) -> int:
        return _native.generation(self._handle)

    @property
    def pattern_text_bytes(self) -> int:
        return _native.pattern_text_bytes(self._handle)

    @property
    def index_memory_bytes(self) -> int:
        return _native.index_bytes(self._handle)

    @property
    def patterns(self) -> list[tuple[bytes, int]]:
        return list(self._specs)

    def scan(self, data) -> list[Hit]:
        if self._closed:
            raise RuntimeError("Scanner has been closed")
        raw = to_bytes(data)
        return [Hit(pid, start, end)
                for pid, start, end in _native.scan(self._handle, raw)]

    def scan_file(self, path: str) -> list[Hit]:
        with open(path, "rb") as handle:
            return self.scan(handle.read())

    def update(self, patterns: Iterable, ignore_case: bool | None = None) -> int:
        """Atomically replace the pattern set; returns the new generation."""
        if self._closed:
            raise RuntimeError("Scanner has been closed")
        default = self._default_ignore_case if ignore_case is None else bool(ignore_case)
        specs = normalize_patterns(patterns, default)
        _native.replace_patterns(self._handle, [(data, mode) for data, mode in specs])
        self._specs = specs
        self._default_ignore_case = default
        return self.generation

    def close(self) -> None:
        if not self._closed:
            _native.destroy_scanner(self._handle)
            self._handle = None
            self._closed = True

    def __enter__(self) -> "Scanner":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def scan(patterns: Iterable, data, ignore_case: bool = False) -> list[Hit]:
    """One-shot convenience scan (builds and destroys a scanner)."""
    with Scanner(patterns, ignore_case=ignore_case) as scanner:
        return scanner.scan(data)
