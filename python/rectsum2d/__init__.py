"""Fast exact 2D cumulative-region and batch rectangle-query component.

The public Python API loads the Rust/C ABI engine built by ``./build.sh`` or
``python3 run_all_tests.py``.  The native engine never writes to the supplied
matrix; Python list inputs are flattened into a native buffer first.
"""

from __future__ import annotations

import array
import ctypes
from pathlib import Path
from typing import Any, Iterable, Sequence

from .reference import batch_rectangle_sum, rectangle_sum
from .exact import ExactRectSum2D

__version__ = "0.1.0"
__all__ = [
    "RectSum2D",
    "RectSumError",
    "ExactRectSum2D",
    "batch_rectangle_sum",
    "rectangle_sum",
    "native_library_path",
]

ROOT = Path(__file__).resolve().parents[2]


class RectSumError(RuntimeError):
    """Raised when the native engine rejects an argument or result."""


class RectC(ctypes.Structure):
    _fields_ = [
        ("y0", ctypes.c_int32),
        ("x0", ctypes.c_int32),
        ("y1", ctypes.c_int32),
        ("x1", ctypes.c_int32),
    ]


_LIBRARY: ctypes.CDLL | None = None


def native_library_path() -> Path | None:
    candidates = [
        ROOT / "target" / "release" / "librectsum2d.so",
        ROOT / "build" / "librectsum2d.so",
        Path(__file__).resolve().parent / "librectsum2d.so",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _load_library() -> ctypes.CDLL:
    global _LIBRARY
    if _LIBRARY is not None:
        return _LIBRARY
    path = native_library_path()
    if path is None:
        raise RectSumError(
            "native library not found; run ./build.sh or python3 run_all_tests.py"
        )
    library = ctypes.CDLL(str(path))
    library.rectsum_build_i64.argtypes = [
        ctypes.POINTER(ctypes.c_int64),
        ctypes.c_size_t,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    library.rectsum_build_i64.restype = ctypes.c_void_p
    library.rectsum_build_i32.argtypes = [
        ctypes.POINTER(ctypes.c_int32),
        ctypes.c_size_t,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    library.rectsum_build_i32.restype = ctypes.c_void_p
    library.rectsum_free.argtypes = [ctypes.c_void_p]
    library.rectsum_free.restype = None
    library.rectsum_query_i64.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(RectC),
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_int64),
    ]
    library.rectsum_query_i64.restype = ctypes.c_int
    library.rectsum_query_i128_le.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(RectC),
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    library.rectsum_query_i128_le.restype = ctypes.c_int
    library.rectsum_prefix_bytes.argtypes = [ctypes.c_void_p]
    library.rectsum_prefix_bytes.restype = ctypes.c_size_t
    library.rectsum_accumulator_width.argtypes = [ctypes.c_void_p]
    library.rectsum_accumulator_width.restype = ctypes.c_uint32
    library.rectsum_version.restype = ctypes.c_char_p
    _LIBRARY = library
    return library


def _coerce_matrix(
    matrix: Any,
    rows: int | None,
    cols: int | None,
    dtype: str | None,
) -> tuple[array.array[Any], int, int, str]:
    if isinstance(matrix, array.array):
        flat = matrix
        if flat.typecode == "q" and flat.itemsize == 8:
            kind = "i64"
        elif flat.typecode == "i" and flat.itemsize == 4:
            kind = "i32"
        elif flat.typecode in ("l",) and flat.itemsize == 8:
            flat = array.array("q", flat)
            kind = "i64"
        else:
            flat = array.array("q", (int(value) for value in flat))
            kind = "i64"
        if rows is None:
            if cols is None:
                raise ValueError("flat array requires rows and cols")
            rows = len(flat) // cols
        if cols is None:
            cols = len(flat) // rows
        if rows * cols != len(flat):
            raise ValueError("array length does not match rows * cols")
        return flat, int(rows), int(cols), kind

    if hasattr(matrix, "__array_interface__"):
        try:
            import numpy as np
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RectSumError("NumPy-like matrix requires numpy or a nested list") from exc
        array_like = np.ascontiguousarray(matrix)
        if array_like.ndim != 2:
            raise ValueError("matrix must be two-dimensional")
        rows, cols = (int(x) for x in array_like.shape)
        if array_like.dtype == np.int32:
            flat = array.array("i", array_like.tobytes())
            kind = "i32"
        else:
            flat = array.array("q", array_like.astype(np.int64).ravel().tolist())
            kind = "i64"
        return flat, rows, cols, kind

    if isinstance(matrix, Sequence) and matrix and isinstance(matrix[0], Sequence):
        nested = matrix
        rows = len(nested)
        if rows == 0:
            raise ValueError("matrix must not be empty")
        cols = len(nested[0])
        if any(len(row) != cols for row in nested):
            raise ValueError("all matrix rows must have the same width")
        if dtype == "i32":
            try:
                flat = array.array("i", (int(value) for row in nested for value in row))
            except (OverflowError, TypeError) as exc:
                raise ValueError("values do not fit signed int32") from exc
            return flat, rows, cols, "i32"
        try:
            flat = array.array("q", (int(value) for row in nested for value in row))
        except (OverflowError, TypeError) as exc:
            raise ValueError(
                "native backend accepts signed 64-bit cell values; "
                "use rectsum2d.reference for arbitrary Python integers"
            ) from exc
        return flat, rows, cols, "i64"

    if isinstance(matrix, Sequence):
        if rows is None or cols is None:
            raise ValueError("flat matrix requires both rows and cols")
        values = list(matrix)
        if rows * cols != len(values):
            raise ValueError("flat matrix length does not match rows * cols")
        if dtype == "i32":
            flat = array.array("i", (int(value) for value in values))
            return flat, rows, cols, "i32"
        flat = array.array("q", (int(value) for value in values))
        return flat, rows, cols, "i64"

    raise TypeError("matrix must be a nested sequence, array.array, or NumPy array")


def _coerce_rects(rects: Any) -> tuple[RectC, int]:
    if isinstance(rects, RectC):
        array_type = RectC * 1
        return array_type(rects), 1
    if isinstance(rects, Sequence) and rects and isinstance(rects[0], int):
        if len(rects) != 4:
            raise ValueError("a single rectangle must contain four coordinates")
        array_type = RectC * 1
        return array_type(RectC(*(int(value) for value in rects))), 1
    if not isinstance(rects, Iterable):
        raise TypeError("rects must be an iterable of four-coordinate rectangles")
    converted = [
        RectC(*(int(coordinate) for coordinate in rect))
        for rect in rects
    ]
    array_type = RectC * len(converted)
    return array_type(*converted), len(converted)


class RectSum2D:
    """Immutable-input 2D prefix table and batch rectangle query handle."""

    def __init__(
        self,
        matrix: Any,
        *,
        rows: int | None = None,
        cols: int | None = None,
        dtype: str | None = None,
    ) -> None:
        self._library = _load_library()
        self._flat, self.rows, self.cols, self.kind = _coerce_matrix(
            matrix, rows, cols, dtype
        )
        self._native_values = self._make_native_view()
        error_buffer = ctypes.create_string_buffer(512)
        builder = (
            self._library.rectsum_build_i64
            if self.kind == "i64"
            else self._library.rectsum_build_i32
        )
        handle = builder(
            self._native_values,
            len(self._flat),
            self.rows,
            self.cols,
            ctypes.cast(error_buffer, ctypes.c_void_p),
            len(error_buffer),
        )
        if not handle:
            message = error_buffer.value.decode("utf-8", errors="replace")
            raise RectSumError(message or "native build failed")
        self._handle = handle

    def _make_native_view(self) -> ctypes.Array:
        if self.kind == "i64":
            return (ctypes.c_int64 * len(self._flat)).from_buffer(self._flat)
        return (ctypes.c_int32 * len(self._flat)).from_buffer(self._flat)

    @property
    def handle(self) -> int:
        return self._handle

    @property
    def prefix_bytes(self) -> int:
        return int(self._library.rectsum_prefix_bytes(self._handle))

    @property
    def accumulator_width(self) -> int:
        return int(self._library.rectsum_accumulator_width(self._handle))

    def query_one(self, rect: Sequence[int]) -> int:
        return self.query([rect])[0]

    def query_inclusive(self, rects: Any) -> list[int]:
        """Query inclusive cell indices ``[y0, y1] × [x0, x1]``.

        The core uses half-open boundaries.  This helper canonicalizes swapped
        inclusive endpoints and converts the last index to ``end + 1``.
        """
        if isinstance(rects, Sequence) and rects and isinstance(rects[0], int):
            raw_rects = [rects]
        else:
            raw_rects = list(rects)
        half_open: list[tuple[int, int, int, int]] = []
        for rect in raw_rects:
            y0, x0, y1, x1 = (int(coordinate) for coordinate in rect)
            if y0 > y1:
                y0, y1 = y1, y0
            if x0 > x1:
                x0, x1 = x1, x0
            half_open.append((y0, x0, y1 + 1, x1 + 1))
        return self.query(half_open)

    def query(self, rects: Any) -> list[int]:
        """Return exact Python ints for half-open canonical rectangles."""
        native_rects, count = _coerce_rects(rects)
        if count == 0:
            return []
        output = ctypes.create_string_buffer(count * 16)
        code = self._library.rectsum_query_i128_le(
            self._handle,
            native_rects,
            count,
            ctypes.cast(output, ctypes.c_void_p),
            count * 16,
        )
        if code != 0:
            raise RectSumError(f"native i128 query failed with code {code}")
        result: list[int] = []
        for index in range(count):
            chunk = ctypes.string_at(ctypes.addressof(output) + index * 16, 16)
            result.append(int.from_bytes(chunk, byteorder="little", signed=True))
        return result

    def query_i64(self, rects: Any) -> array.array[int]:
        """Return narrow i64 results; raise if any exact total exceeds i64."""
        native_rects, count = _coerce_rects(rects)
        output = (ctypes.c_int64 * count)()
        code = self._library.rectsum_query_i64(
            self._handle, native_rects, count, output
        )
        if code == -2:
            raise OverflowError("one or more rectangle totals exceed signed i64")
        if code != 0:
            raise RectSumError(f"native i64 query failed with code {code}")
        return array.array("q", output)

    def close(self) -> None:
        handle = getattr(self, "_handle", None)
        if handle:
            self._library.rectsum_free(handle)
            self._handle = 0

    def __enter__(self) -> "RectSum2D":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
