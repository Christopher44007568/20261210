"""ctypes binding to the editbatch C++ core.

The shared library is built by ``build.sh`` into ``build/libeditbatch.so``.
No Python development headers, pybind11 or NumPy are required.
"""

from __future__ import annotations

import ctypes
import subprocess
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT_DIR = PACKAGE_DIR.parent
LIBRARY_NAME = "libeditbatch.so"


class EditBatchError(RuntimeError):
    """Raised when the native engine rejects a call or cannot be loaded."""


_NATIVE_ERRORS = {
    -1: "native error: null pointer argument",
    -2: "native error: invalid batch count",
    -3: "native error: unknown scoring mode",
    -4: "native error: out of memory",
    -5: "native error: input length exceeds the supported range",
    -6: "native error: internal C++ exception",
}

MODE_PREFIX_END = 0
MODE_FULL = 1
MODE_SUBSTRING_END = 2


def candidate_library_paths() -> list[Path]:
    return [
        ROOT_DIR / "build" / LIBRARY_NAME,
        PACKAGE_DIR / LIBRARY_NAME,
        ROOT_DIR / LIBRARY_NAME,
    ]


def _run_build() -> bool:
    build_script = ROOT_DIR / "build.sh"
    if not build_script.is_file():
        return False
    try:
        result = subprocess.run(
            ["bash", str(build_script)],
            cwd=str(ROOT_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0


def _load_library() -> ctypes.CDLL:
    last_error: OSError | None = None
    for path in candidate_library_paths():
        if path.is_file():
            try:
                return ctypes.CDLL(str(path))
            except OSError as exc:  # pragma: no cover - environment dependent
                last_error = exc
    if _run_build():
        for path in candidate_library_paths():
            if path.is_file():
                try:
                    return ctypes.CDLL(str(path))
                except OSError as exc:
                    last_error = exc
    searched = "\n  - ".join(str(p) for p in candidate_library_paths())
    detail = f"\nlast load error: {last_error}" if last_error is not None else ""
    raise EditBatchError(
        f"{LIBRARY_NAME} not found and automatic build failed; run "
        f"`bash {ROOT_DIR / 'build.sh'}`. Searched:\n  - {searched}{detail}"
    )


_lib = _load_library()

_lib.eb_version.restype = ctypes.c_char_p
_lib.eb_version.argtypes = []

_lib.eb_batch_score.restype = ctypes.c_int
_lib.eb_batch_score.argtypes = [
    ctypes.POINTER(ctypes.c_void_p),   # const uint8_t* const* a_ptrs
    ctypes.POINTER(ctypes.c_size_t),    # const size_t* a_lens
    ctypes.POINTER(ctypes.c_void_p),     # const uint8_t* const* b_ptrs
    ctypes.POINTER(ctypes.c_size_t),    # const size_t* b_lens
    ctypes.c_size_t,                    # count
    ctypes.c_int,                       # mode
    ctypes.c_int,                       # threads
    ctypes.POINTER(ctypes.c_int64),     # out_score
    ctypes.POINTER(ctypes.c_int64),     # out_end
    ctypes.POINTER(ctypes.c_int64),     # out_start
    ctypes.c_char_p,                    # err_buf
    ctypes.c_size_t,                    # err_len
]


def native_version() -> str:
    return _lib.eb_version().decode("ascii")


def to_bytes(value: object) -> bytes:
    """Convert a Python string/bytes-like/int iterable to raw bytes.

    ``str`` is encoded as UTF-8 (the natural mapping for a byte-wise C++
    core). ``bytes`` and ``bytearray``/``memoryview`` are used verbatim, so
    arbitrary binary data including NUL and high bytes is preserved.
    """
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    if isinstance(value, (list, tuple)):
        return bytes(value)
    raise TypeError(
        "expected str, bytes, bytearray, memoryview or an iterable of ints, "
        f"got {type(value).__name__}"
    )


def batch_native(a_values: list[object], b_values: list[object],
                 mode: int, threads: int = 1) -> list[tuple[int, int]]:
    """Call the native engine for parallel pointer/length arrays."""
    count = len(a_values)
    if count != len(b_values):
        raise ValueError("a_values and b_values must have the same length")

    a_bytes = [to_bytes(item) for item in a_values]
    b_bytes = [to_bytes(item) for item in b_values]

    a_ptrs = (ctypes.c_void_p * count)()
    a_lens = (ctypes.c_size_t * count)()
    b_ptrs = (ctypes.c_void_p * count)()
    b_lens = (ctypes.c_size_t * count)()
    # Keep the ctypes pointer descriptors (and the bytes they reference)
    # alive for the duration of the foreign call.
    keep_alive: list[ctypes.c_char_p] = []

    for index, data in enumerate(a_bytes):
        descriptor = ctypes.c_char_p(data)
        keep_alive.append(descriptor)
        a_ptrs[index] = ctypes.cast(descriptor, ctypes.c_void_p).value
        a_lens[index] = len(data)
    for index, data in enumerate(b_bytes):
        descriptor = ctypes.c_char_p(data)
        keep_alive.append(descriptor)
        b_ptrs[index] = ctypes.cast(descriptor, ctypes.c_void_p).value
        b_lens[index] = len(data)

    scores = (ctypes.c_int64 * count)()
    ends = (ctypes.c_int64 * count)()
    starts = (ctypes.c_int64 * count)()
    error_buffer = ctypes.create_string_buffer(512)

    rc = _lib.eb_batch_score(
        a_ptrs, a_lens, b_ptrs, b_lens,
        count, mode, int(threads),
        scores, ends, starts,
        error_buffer, len(error_buffer),
    )
    if rc != 0:
        message = error_buffer.value.decode("utf-8", "replace").strip()
        if not message:
            message = _NATIVE_ERRORS.get(rc, f"native engine returned {rc}")
        raise EditBatchError(message)

    return [(int(scores[index]), int(ends[index])) for index in range(count)]
