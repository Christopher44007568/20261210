"""ctypes binding to the multiscan C11 core (build/libmultiscan.so).

The shared library is built by the root Makefile. No third-party Python
packages or headers are required.
"""
from __future__ import annotations

import ctypes
import os
import threading

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_DEFAULT_LIB = os.path.join(_REPO_ROOT, "build", "libmultiscan.so")

MS_CASE_SENSITIVE = 0
MS_CASE_ASCII_INSENSITIVE = 1


class MsPattern(ctypes.Structure):
    _fields_ = [
        ("data", ctypes.POINTER(ctypes.c_uint8)),
        ("len", ctypes.c_size_t),
        ("case_mode", ctypes.c_int),
    ]


class MsHit(ctypes.Structure):
    _fields_ = [
        ("pid", ctypes.c_uint32),
        ("start", ctypes.c_uint32),
        ("end", ctypes.c_uint32),
    ]


class MsHitVec(ctypes.Structure):
    _fields_ = [
        ("items", ctypes.POINTER(MsHit)),
        ("n", ctypes.c_size_t),
        ("cap", ctypes.c_size_t),
    ]


_lib: ctypes.CDLL | None = None
_lib_lock = threading.Lock()


def library_path() -> str:
    return os.environ.get("MULTISCAN_LIB") or _DEFAULT_LIB


def load_library() -> ctypes.CDLL:
    global _lib
    with _lib_lock:
        if _lib is not None:
            return _lib
        path = library_path()
        if not os.path.exists(path):
            raise RuntimeError(
                f"multiscan native library not found at {path!r}; "
                "run `make all` or `bash build.sh` first"
            )
        lib = ctypes.CDLL(path)
        lib.ms_create.argtypes = [ctypes.POINTER(MsPattern), ctypes.c_size_t]
        lib.ms_create.restype = ctypes.c_void_p
        lib.ms_destroy.argtypes = [ctypes.c_void_p]
        lib.ms_destroy.restype = None
        lib.ms_replace.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(MsPattern),
            ctypes.c_size_t,
        ]
        lib.ms_replace.restype = ctypes.c_int
        lib.ms_scan.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(MsHitVec),
        ]
        lib.ms_scan.restype = ctypes.c_int
        lib.ms_hit_vec_free.argtypes = [ctypes.POINTER(MsHitVec)]
        lib.ms_hit_vec_free.restype = None
        lib.ms_pattern_text_bytes.argtypes = [ctypes.c_void_p]
        lib.ms_pattern_text_bytes.restype = ctypes.c_size_t
        lib.ms_index_bytes.argtypes = [ctypes.c_void_p]
        lib.ms_index_bytes.restype = ctypes.c_size_t
        lib.ms_generation.argtypes = [ctypes.c_void_p]
        lib.ms_generation.restype = ctypes.c_uint64
        lib.ms_version_string.argtypes = []
        lib.ms_version_string.restype = ctypes.c_char_p
        lib.ms_last_error.argtypes = []
        lib.ms_last_error.restype = ctypes.c_char_p
        _lib = lib
        return lib


def last_error() -> str:
    lib = load_library()
    raw = lib.ms_last_error()
    return raw.decode("utf-8", "replace") if raw else ""


def version() -> str:
    return load_library().ms_version_string().decode("ascii")


class PatternArray:
    """Owns the ctypes buffers backing an MsPattern array for one call."""

    def __init__(self, specs):
        self._buffers = []
        arr = (MsPattern * len(specs))()
        for i, (data, case_mode) in enumerate(specs):
            buf = (ctypes.c_uint8 * len(data)).from_buffer_copy(data)
            self._buffers.append(buf)
            arr[i].data = ctypes.cast(buf, ctypes.POINTER(ctypes.c_uint8))
            arr[i].len = len(data)
            arr[i].case_mode = case_mode
        self.array = arr


def create_scanner(specs):
    lib = load_library()
    holder = PatternArray(specs)
    handle = lib.ms_create(holder.array, len(specs))
    if not handle:
        raise RuntimeError(f"ms_create failed: {last_error()}")
    return handle


def replace_patterns(handle, specs) -> None:
    lib = load_library()
    holder = PatternArray(specs)
    rc = lib.ms_replace(handle, holder.array, len(specs))
    if rc != 0:
        raise RuntimeError(f"ms_replace failed: {last_error()}")


def scan(handle, data: bytes):
    """Return a list of MsHit-like tuples (pid, start, end)."""
    lib = load_library()
    if len(data):
        buf = (ctypes.c_uint8 * len(data)).from_buffer_copy(data)
        ptr = ctypes.cast(buf, ctypes.c_void_p)
    else:
        buf = None
        ptr = None
    vec = MsHitVec()
    rc = lib.ms_scan(handle, ptr, len(data), ctypes.byref(vec))
    if rc != 0:
        lib.ms_hit_vec_free(ctypes.byref(vec))
        raise RuntimeError(f"ms_scan failed: {last_error()}")
    try:
        return [
            (vec.items[i].pid, vec.items[i].start, vec.items[i].end)
            for i in range(vec.n)
        ]
    finally:
        lib.ms_hit_vec_free(ctypes.byref(vec))


def destroy_scanner(handle) -> None:
    if handle:
        load_library().ms_destroy(handle)


def pattern_text_bytes(handle) -> int:
    return load_library().ms_pattern_text_bytes(handle)


def index_bytes(handle) -> int:
    return load_library().ms_index_bytes(handle)


def generation(handle) -> int:
    return int(load_library().ms_generation(handle))
