"""
Zero-dependency Python binding for the ordered paged key-value index.

Loads the C ABI shared library built by the repository Makefile
(``build/libpaged_index.so``). The underlying C++ index is thread-safe;
ctypes releases the GIL while calling into it.

Example
-------
>>> from paged_index import PagedIndex
>>> idx = PagedIndex(page_capacity=8)
>>> idx.put(1, 100)
True
>>> idx.get(1)
100
>>> idx.scan(0, 10)
[(1, 100)]
>>> idx.erase(1)
True
>>> idx.close()
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Callable, Iterator, Optional

UINT64_MAX = (1 << 64) - 1


class PiError(RuntimeError):
    """Raised when the C ABI reports an error."""


class _PiEntry(ctypes.Structure):
    _fields_ = [("key", ctypes.c_uint64), ("value", ctypes.c_uint64)]


_ScanCallback = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(_PiEntry)
)


def _default_lib_path() -> Path:
    env = os.environ.get("PI_LIB")
    if env:
        return Path(env)
    repo_root = Path(__file__).resolve().parent.parent
    return repo_root / "build" / "libpaged_index.so"


class PagedIndex:
    """Ordered uint64->uint64 page index backed by the C++ B+tree."""

    def __init__(self, page_capacity: int = 8, lib_path: Optional[str] = None):
        path = Path(lib_path) if lib_path else _default_lib_path()
        if not path.exists():
            raise PiError(
                f"shared library not found: {path}; run `make` in the repo root"
            )
        self._lib = ctypes.CDLL(str(path))
        self._configure_abi()
        self._handle = self._lib.pi_create(ctypes.c_uint32(page_capacity))
        if not self._handle:
            raise PiError(f"pi_create({page_capacity}) failed (capacity must be >= 2)")
        self._closed = False

    def _configure_abi(self) -> None:
        lib = self._lib
        lib.pi_create.restype = ctypes.c_void_p
        lib.pi_create.argtypes = [ctypes.c_uint32]
        lib.pi_destroy.restype = None
        lib.pi_destroy.argtypes = [ctypes.c_void_p]
        lib.pi_put.restype = ctypes.c_int
        lib.pi_put.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64]
        lib.pi_get.restype = ctypes.c_int
        lib.pi_get.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.POINTER(ctypes.c_uint64),
        ]
        lib.pi_erase.restype = ctypes.c_int
        lib.pi_erase.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        lib.pi_size.restype = ctypes.c_uint64
        lib.pi_size.argtypes = [ctypes.c_void_p]
        lib.pi_scan_range.restype = ctypes.c_uint64
        lib.pi_scan_range.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint64,
            ctypes.c_uint64,
            _ScanCallback,
            ctypes.c_void_p,
        ]
        lib.pi_verify.restype = ctypes.c_int
        lib.pi_verify.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_size_t,
        ]
        lib.pi_version.restype = ctypes.c_char_p
        lib.pi_version.argtypes = []

    # -- lifecycle -----------------------------------------------------

    def close(self) -> None:
        if not self._closed:
            self._lib.pi_destroy(ctypes.c_void_p(self._handle))
            self._closed = True
            self._handle = 0

    def __enter__(self) -> "PagedIndex":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    # -- operations ----------------------------------------------------

    def put(self, key: int, value: int) -> bool:
        """Insert or update. Returns True for a new key, False for an update."""
        rc = self._lib.pi_put(
            ctypes.c_void_p(self._handle),
            ctypes.c_uint64(key),
            ctypes.c_uint64(value),
        )
        if rc < 0:
            raise PiError("pi_put failed")
        return rc == 1

    def get(self, key: int) -> Optional[int]:
        """Return the value for key, or None when absent."""
        out = ctypes.c_uint64(0)
        rc = self._lib.pi_get(
            ctypes.c_void_p(self._handle),
            ctypes.c_uint64(key),
            ctypes.byref(out),
        )
        if rc < 0:
            raise PiError("pi_get failed")
        return int(out.value) if rc == 1 else None

    def erase(self, key: int) -> bool:
        """Remove key. Returns True if an entry was removed."""
        rc = self._lib.pi_erase(
            ctypes.c_void_p(self._handle), ctypes.c_uint64(key)
        )
        if rc < 0:
            raise PiError("pi_erase failed")
        return rc == 1

    def __len__(self) -> int:
        return int(self._lib.pi_size(ctypes.c_void_p(self._handle)))

    def scan(self, lo: int = 0, hi: int = UINT64_MAX) -> list[tuple[int, int]]:
        """Inclusive ordered range scan returning ``(key, value)`` pairs."""
        results: list[tuple[int, int]] = []

        @_ScanCallback
        def cb(_user, entry_ptr):
            entry = entry_ptr.contents
            results.append((int(entry.key), int(entry.value)))
            return 0

        visited = self._lib.pi_scan_range(
            ctypes.c_void_p(self._handle),
            ctypes.c_uint64(lo),
            ctypes.c_uint64(hi),
            cb,
            None,
        )
        if visited == UINT64_MAX:
            raise PiError("pi_scan_range failed")
        return results

    def scan_iter(
        self, lo: int = 0, hi: int = UINT64_MAX
    ) -> Iterator[tuple[int, int]]:
        """Streaming ordered scan (materializes via the C callback boundary)."""
        yield from self.scan(lo, hi)

    def verify(self) -> tuple[bool, str]:
        """Validate B+tree invariants; returns ``(ok, report)``."""
        buf = ctypes.create_string_buffer(2048)
        rc = self._lib.pi_verify(
            ctypes.c_void_p(self._handle), buf, ctypes.sizeof(buf)
        )
        if rc < 0:
            raise PiError("pi_verify failed")
        return rc == 1, buf.value.decode("utf-8", "replace")

    @staticmethod
    def version() -> str:
        lib = ctypes.CDLL(str(_default_lib_path()))
        lib.pi_version.restype = ctypes.c_char_p
        return lib.pi_version().decode("utf-8")


def mix(key: int) -> int:
    """Same deterministic mixing used by the C++ acceptance harness."""
    x = (key * 0x9E3779B97F4A7C15) & UINT64_MAX
    x ^= x >> 30
    x = (x * 0xBF58476D1CE4E5B9) & UINT64_MAX
    x ^= x >> 27
    x = (x * 0x94D049BB133111EB) & UINT64_MAX
    x ^= x >> 31
    return x & UINT64_MAX
