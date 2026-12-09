from __future__ import annotations

import ctypes
import os
import threading
from pathlib import Path
from typing import Any, Optional

from .normalize import PreparedSeries

ABI_VERSION = 1

STATUS_OK = 0
STATUS_EMPTY_BOTH = 10
STATUS_EMPTY_ONE = 11

LOCATION_NONE = 0
LOCATION_DOUBLE = 1
LOCATION_INT64 = 2

SORT_STD = 0
SORT_RADIX = 1


class KsdiffResultC(ctypes.Structure):
    _fields_ = [
        ("abi_version", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("n_a", ctypes.c_uint64),
        ("n_b", ctypes.c_uint64),
        ("best_numerator", ctypes.c_uint64),
        ("denominator", ctypes.c_uint64),
        ("positive_numerator", ctypes.c_uint64),
        ("negative_numerator", ctypes.c_uint64),
        ("count_a_at_best", ctypes.c_uint64),
        ("count_b_at_best", ctypes.c_uint64),
        ("statistic", ctypes.c_double),
        ("location_double", ctypes.c_double),
        ("positive_location_double", ctypes.c_double),
        ("negative_location_double", ctypes.c_double),
        ("location_int64", ctypes.c_int64),
        ("positive_location_int64", ctypes.c_int64),
        ("negative_location_int64", ctypes.c_int64),
        ("direction", ctypes.c_int32),
        ("location_kind", ctypes.c_uint32),
        ("sort_backend_a", ctypes.c_uint32),
        ("sort_backend_b", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("reserved", ctypes.c_uint64 * 4),
    ]


_lock = threading.Lock()
_library: Optional[ctypes.CDLL] = None
_load_error: Optional[str] = None


def library_candidates() -> list[Path]:
    here = Path(__file__).resolve().parent
    candidates = [
        here / "native" / "libksdiff.so",
        here.parent / "build" / "libksdiff.so",
    ]
    env_path = os.environ.get("KSDIFF_LIB")
    if env_path:
        candidates.insert(0, Path(env_path))
    return candidates


def load_native() -> Optional[ctypes.CDLL]:
    global _library, _load_error
    if _library is not None:
        return _library
    with _lock:
        if _library is not None:
            return _library
        for path in library_candidates():
            if not path.is_file():
                continue
            try:
                library = ctypes.CDLL(str(path))
                library.ksdiff_analyze_f64.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint64,
                    ctypes.c_void_p,
                    ctypes.c_uint64,
                    ctypes.POINTER(KsdiffResultC),
                ]
                library.ksdiff_analyze_f64.restype = ctypes.c_int
                library.ksdiff_analyze_i64.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint64,
                    ctypes.c_void_p,
                    ctypes.c_uint64,
                    ctypes.POINTER(KsdiffResultC),
                ]
                library.ksdiff_analyze_i64.restype = ctypes.c_int
                library.ksdiff_analyze_mixed.argtypes = [
                    ctypes.c_int,
                    ctypes.c_void_p,
                    ctypes.c_uint64,
                    ctypes.c_int,
                    ctypes.c_void_p,
                    ctypes.c_uint64,
                    ctypes.POINTER(KsdiffResultC),
                ]
                library.ksdiff_analyze_mixed.restype = ctypes.c_int
                library.ksdiff_version.argtypes = []
                library.ksdiff_version.restype = ctypes.c_char_p
                library.ksdiff_compact_f64_missing.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_uint64,
                    ctypes.POINTER(ctypes.c_uint64),
                    ctypes.POINTER(ctypes.c_uint64),
                ]
                library.ksdiff_compact_f64_missing.restype = ctypes.c_int
                _library = library
                _load_error = None
                return _library
            except OSError as exc:  # pragma: no cover - environment dependent
                _load_error = str(exc)
        return None


def native_available() -> bool:
    return load_native() is not None


def compact_f64_nan(values: "array[float]") -> int:
    """Compact NaNs in an ``array('d')`` in place and return the count."""
    library = load_native()
    if library is None:
        raise RuntimeError("native ksdiff library is unavailable")
    address, length = values.buffer_info()
    valid = ctypes.c_uint64(0)
    missing = ctypes.c_uint64(0)
    rc = library.ksdiff_compact_f64_missing(
        address, length, ctypes.byref(valid), ctypes.byref(missing)
    )
    if rc != 0:
        raise RuntimeError(f"native missing compaction failed with code {rc}")
    if valid.value < length:
        del values[valid.value:]
    return int(missing.value)


def load_error() -> Optional[str]:
    return _load_error


def _location(value: KsdiffResultC, kind: int) -> Any:
    if kind == LOCATION_DOUBLE:
        return float(value.location_double)
    if kind == LOCATION_INT64:
        return int(value.location_int64)
    return None


def _signed_location(value: KsdiffResultC, kind_code: int, positive: bool) -> Any:
    if kind_code == LOCATION_DOUBLE:
        return float(
            value.positive_location_double if positive else value.negative_location_double
        )
    if kind_code == LOCATION_INT64:
        return int(
            value.positive_location_int64 if positive else value.negative_location_int64
        )
    return None


def analyze_prepared(series_a: PreparedSeries, series_b: PreparedSeries) -> dict[str, Any]:
    library = load_native()
    if library is None:
        raise RuntimeError("native ksdiff library is unavailable")
    if series_a.kind not in ("f64", "i64") or series_b.kind not in ("f64", "i64"):
        raise ValueError("native engine requires compact f64/i64 series")

    result = KsdiffResultC()
    address_a, length_a = series_a.values.buffer_info()
    address_b, length_b = series_b.values.buffer_info()
    if length_a != len(series_a.values) or length_b != len(series_b.values):
        raise RuntimeError("array buffer length mismatch")

    type_code = {"f64": 1, "i64": 2}
    if series_a.kind == series_b.kind and series_a.kind == "f64":
        rc = library.ksdiff_analyze_f64(
            address_a, length_a, address_b, length_b, ctypes.byref(result)
        )
        engine_name = "cpp-radix-f64"
    elif series_a.kind == series_b.kind and series_a.kind == "i64":
        rc = library.ksdiff_analyze_i64(
            address_a, length_a, address_b, length_b, ctypes.byref(result)
        )
        engine_name = "cpp-radix-i64"
    else:
        rc = library.ksdiff_analyze_mixed(
            type_code[series_a.kind],
            address_a,
            length_a,
            type_code[series_b.kind],
            address_b,
            length_b,
            ctypes.byref(result),
        )
        engine_name = "cpp-radix-mixed"

    if rc == 1:
        raise ValueError("native engine received an invalid argument")
    if rc == 2:
        raise ValueError("NaN reached the native engine; missing values must be filtered first")
    if rc == 3:
        raise OverflowError("sample counts are too large for the native exact integer range")
    if rc != 0:
        raise RuntimeError(f"native ksdiff engine failed with code {rc}")
    if result.abi_version != ABI_VERSION:
        raise RuntimeError("incompatible ksdiff native ABI")

    same_kind = series_a.kind == series_b.kind
    positive_kind = (
        int(result.reserved[0])
        if not same_kind
        else (LOCATION_DOUBLE if series_a.kind == "f64" else LOCATION_INT64)
    )
    negative_kind = (
        int(result.reserved[1])
        if not same_kind
        else (LOCATION_DOUBLE if series_a.kind == "f64" else LOCATION_INT64)
    )
    sort_names = {SORT_STD: "std-sort", SORT_RADIX: "lsd-radix"}
    return {
        "status_code": int(result.status),
        "n_a": int(result.n_a),
        "n_b": int(result.n_b),
        "best_numerator": int(result.best_numerator),
        "denominator": int(result.denominator),
        "positive_numerator": int(result.positive_numerator),
        "negative_numerator": int(result.negative_numerator),
        "counts_a_at_location": int(result.count_a_at_best),
        "counts_b_at_location": int(result.count_b_at_best),
        "statistic_c": float(result.statistic),
        "location": _location(result, int(result.location_kind)),
        "d_plus_location": _signed_location(result, positive_kind, True)
        if result.positive_numerator
        else None,
        "d_minus_location": _signed_location(result, negative_kind, False)
        if result.negative_numerator
        else None,
        "direction": int(result.direction),
        "backend": engine_name,
        "sort_backend_a": sort_names.get(int(result.sort_backend_a), "unknown"),
        "sort_backend_b": sort_names.get(int(result.sort_backend_b), "unknown"),
        "version": library.ksdiff_version().decode("ascii"),
    }
