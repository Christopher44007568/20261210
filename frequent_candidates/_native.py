from __future__ import annotations

import ctypes
import subprocess
from pathlib import Path
from typing import Sequence

ROOT_DIR = Path(__file__).resolve().parent.parent
LIBRARY_PATH = ROOT_DIR / "build" / "libfrequent_candidates.so"

_library: ctypes.CDLL | None = None


def ensure_built() -> None:
    if not LIBRARY_PATH.exists():
        subprocess.run(["bash", str(ROOT_DIR / "build.sh")], cwd=ROOT_DIR, check=True)


def load_library() -> ctypes.CDLL:
    global _library
    if _library is None:
        ensure_built()
        library = ctypes.CDLL(str(LIBRARY_PATH))
        _configure_u64(library)
        _configure_bytes(library)
        _library = library
    return _library


def _configure_u64(library: ctypes.CDLL) -> None:
    library.fcs_version.restype = ctypes.c_char_p

    library.fcs_u64_new.restype = ctypes.c_void_p
    library.fcs_u64_new.argtypes = [ctypes.c_uint32]

    library.fcs_u64_free.argtypes = [ctypes.c_void_p]
    library.fcs_u64_reset.argtypes = [ctypes.c_void_p]
    library.fcs_u64_update.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]

    library.fcs_u64_total.restype = ctypes.c_uint64
    library.fcs_u64_total.argtypes = [ctypes.c_void_p]
    library.fcs_u64_capacity.restype = ctypes.c_uint32
    library.fcs_u64_capacity.argtypes = [ctypes.c_void_p]
    library.fcs_u64_candidate_count.restype = ctypes.c_uint32
    library.fcs_u64_candidate_count.argtypes = [ctypes.c_void_p]
    library.fcs_u64_error_bound.restype = ctypes.c_uint64
    library.fcs_u64_error_bound.argtypes = [ctypes.c_void_p]
    library.fcs_u64_state_bytes.restype = ctypes.c_size_t
    library.fcs_u64_state_bytes.argtypes = [ctypes.c_void_p]

    library.fcs_u64_snapshot.restype = ctypes.c_size_t
    library.fcs_u64_snapshot.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.c_size_t,
    ]

    library.fcs_u64_merge.restype = ctypes.c_int
    library.fcs_u64_merge.argtypes = [ctypes.c_void_p, ctypes.c_void_p]


def _configure_bytes(library: ctypes.CDLL) -> None:
    library.fcs_bytes_new.restype = ctypes.c_void_p
    library.fcs_bytes_new.argtypes = [ctypes.c_uint32]
    library.fcs_bytes_free.argtypes = [ctypes.c_void_p]
    library.fcs_bytes_reset.argtypes = [ctypes.c_void_p]
    library.fcs_bytes_update.restype = ctypes.c_int
    library.fcs_bytes_update.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_size_t,
    ]

    for name in (
        "fcs_bytes_total",
        "fcs_bytes_error_bound",
        "fcs_bytes_key_bytes",
    ):
        getattr(library, name).restype = ctypes.c_uint64 if name != "fcs_bytes_key_bytes" else ctypes.c_size_t
        getattr(library, name).argtypes = [ctypes.c_void_p]

    library.fcs_bytes_capacity.restype = ctypes.c_uint32
    library.fcs_bytes_capacity.argtypes = [ctypes.c_void_p]
    library.fcs_bytes_candidate_count.restype = ctypes.c_uint32
    library.fcs_bytes_candidate_count.argtypes = [ctypes.c_void_p]
    library.fcs_bytes_state_bytes.restype = ctypes.c_size_t
    library.fcs_bytes_state_bytes.argtypes = [ctypes.c_void_p]

    library.fcs_bytes_snapshot.restype = ctypes.c_size_t
    library.fcs_bytes_snapshot.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_uint64),
        ctypes.c_size_t,
    ]

    library.fcs_bytes_merge.restype = ctypes.c_int
    library.fcs_bytes_merge.argtypes = [ctypes.c_void_p, ctypes.c_void_p]


class U64Native:
    def __init__(self, capacity: int):
        self.library = load_library()
        self.handle = self.library.fcs_u64_new(capacity)
        if not self.handle:
            raise RuntimeError("failed to create native uint64 summary")

    def close(self) -> None:
        if self.handle:
            self.library.fcs_u64_free(self.handle)
            self.handle = None

    def __enter__(self) -> "U64Native":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def reset(self) -> None:
        self.library.fcs_u64_reset(self.handle)

    def update_pointer(self, address: int, count: int) -> None:
        result = self.library.fcs_u64_update(self.handle, address, count)
        if result != 0:
            raise RuntimeError(f"native uint64 update failed: {result}")

    def snapshot(self) -> list[tuple[int, int]]:
        count = int(self.library.fcs_u64_candidate_count(self.handle))
        keys = (ctypes.c_uint64 * count)()
        counts = (ctypes.c_uint64 * count)()
        returned = self.library.fcs_u64_snapshot(self.handle, keys, counts, count)
        if returned != count:
            raise RuntimeError(f"unexpected snapshot size: {returned} != {count}")
        return [(int(keys[index]), int(counts[index])) for index in range(count)]

    def merge(self, other: "U64Native") -> None:
        result = self.library.fcs_u64_merge(self.handle, other.handle)
        if result != 0:
            raise RuntimeError(f"native uint64 merge failed: {result}")

    @property
    def total(self) -> int:
        return int(self.library.fcs_u64_total(self.handle))

    @property
    def capacity(self) -> int:
        return int(self.library.fcs_u64_capacity(self.handle))

    @property
    def candidate_count(self) -> int:
        return int(self.library.fcs_u64_candidate_count(self.handle))

    @property
    def error_bound(self) -> int:
        return int(self.library.fcs_u64_error_bound(self.handle))

    @property
    def state_bytes(self) -> int:
        return int(self.library.fcs_u64_state_bytes(self.handle))


class BytesNative:
    def __init__(self, capacity: int):
        self.library = load_library()
        self.handle = self.library.fcs_bytes_new(capacity)
        if not self.handle:
            raise RuntimeError("failed to create native bytes summary")

    def close(self) -> None:
        if self.handle:
            self.library.fcs_bytes_free(self.handle)
            self.handle = None

    def __enter__(self) -> "BytesNative":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def reset(self) -> None:
        self.library.fcs_bytes_reset(self.handle)

    def update(self, keys: Sequence[object]) -> None:
        buffers: list[ctypes.Array] = []
        pointers: list[int] = []
        lengths: list[int] = []

        for key in keys:
            if isinstance(key, str):
                data = key.encode("utf-8")
            elif isinstance(key, (bytes, bytearray, memoryview)):
                data = bytes(key)
            else:
                raise TypeError("bytes summary accepts str, bytes, bytearray, or memoryview")

            buffer = (ctypes.c_uint8 * max(1, len(data))).from_buffer_copy(data)
            buffers.append(buffer)
            pointers.append(ctypes.addressof(buffer))
            lengths.append(len(data))

        pointer_array = (ctypes.c_void_p * len(pointers))(*pointers)
        length_array = (ctypes.c_size_t * len(lengths))(*lengths)
        result = self.library.fcs_bytes_update(
            self.handle, pointer_array, length_array, len(keys)
        )
        if result != 0:
            raise RuntimeError(f"native bytes update failed: {result}")

    def snapshot(self) -> list[tuple[bytes, int]]:
        count = int(self.library.fcs_bytes_candidate_count(self.handle))
        lengths = (ctypes.c_size_t * count)()
        counts = (ctypes.c_uint64 * count)()
        required = int(self.library.fcs_bytes_key_bytes(self.handle))
        buffer = ctypes.create_string_buffer(required) if required else None
        buffer_address = ctypes.addressof(buffer) if buffer is not None else None

        returned = self.library.fcs_bytes_snapshot(
            self.handle,
            buffer_address,
            required,
            lengths,
            count,
            counts,
            count,
        )
        if returned != count:
            raise RuntimeError(f"unexpected bytes snapshot size: {returned} != {count}")

        entries: list[tuple[bytes, int]] = []
        offset = 0
        raw = buffer.raw if buffer is not None else b""
        for index in range(count):
            length = int(lengths[index])
            key = raw[offset:offset + length]
            offset += length
            entries.append((key, int(counts[index])))
        return entries

    def merge(self, other: "BytesNative") -> None:
        result = self.library.fcs_bytes_merge(self.handle, other.handle)
        if result != 0:
            raise RuntimeError(f"native bytes merge failed: {result}")

    @property
    def total(self) -> int:
        return int(self.library.fcs_bytes_total(self.handle))

    @property
    def capacity(self) -> int:
        return int(self.library.fcs_bytes_capacity(self.handle))

    @property
    def candidate_count(self) -> int:
        return int(self.library.fcs_bytes_candidate_count(self.handle))

    @property
    def error_bound(self) -> int:
        return int(self.library.fcs_bytes_error_bound(self.handle))

    @property
    def state_bytes(self) -> int:
        return int(self.library.fcs_bytes_state_bytes(self.handle))
