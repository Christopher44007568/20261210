"""ctypes bindings for the optional C++ acceleration core.

The shared library is built from ``native/paircorr_core.cpp`` (see
``scripts/build_native.sh`` or ``make native``).  If it is missing or cannot
be loaded, :mod:`paircorr.core` transparently uses the numerically equivalent
pure-Python Welford kernel.  Set ``PAIRCORR_BACKEND=python`` to force the
Python kernel, or ``PAIRCORR_BACKEND=native`` to require the native one.
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Optional

_PACKAGE_DIR = Path(__file__).resolve().parent
_LIB_PATH = _PACKAGE_DIR / "native" / "libpaircorr.so"


class NativeError(RuntimeError):
    """Raised when the native backend is required but unavailable."""


def _load() -> Optional[ctypes.CDLL]:
    forced = os.environ.get("PAIRCORR_BACKEND", "").strip().lower()
    if forced == "python":
        return None
    if not _LIB_PATH.exists():
        if forced == "native":
            raise NativeError(
                f"PAIRCORR_BACKEND=native but {_LIB_PATH} does not exist; "
                "run `make native` or `bash scripts/build_native.sh`."
            )
        return None
    try:
        lib = ctypes.CDLL(str(_LIB_PATH))
    except OSError as exc:  # pragma: no cover - platform dependent
        if forced == "native":
            raise NativeError(f"cannot load {_LIB_PATH}: {exc}") from exc
        return None

    lib.pc_version.restype = ctypes.c_char_p
    lib.pc_new.restype = ctypes.c_void_p
    lib.pc_new.argtypes = [ctypes.c_int]
    lib.pc_free.argtypes = [ctypes.c_void_p]
    lib.pc_variables.restype = ctypes.c_int
    lib.pc_variables.argtypes = [ctypes.c_void_p]
    lib.pc_pair_count.restype = ctypes.c_size_t
    lib.pc_pair_count.argtypes = [ctypes.c_void_p]
    lib.pc_state_bytes.restype = ctypes.c_size_t
    lib.pc_state_bytes.argtypes = [ctypes.c_void_p]
    lib.pc_native_struct_bytes.restype = ctypes.c_size_t
    lib.pc_native_struct_bytes.argtypes = [ctypes.c_void_p]
    lib.pc_total_rows.restype = ctypes.c_int64
    lib.pc_total_rows.argtypes = [ctypes.c_void_p]
    lib.pc_update_row.restype = ctypes.c_int
    lib.pc_update_row.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_double), ctypes.c_int,
    ]
    lib.pc_update_rows.restype = ctypes.c_int
    lib.pc_update_rows.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_double),
        ctypes.c_int64,
        ctypes.c_int,
    ]
    lib.pc_update_pair.restype = ctypes.c_int
    lib.pc_update_pair.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_double,
        ctypes.c_double,
    ]
    lib.pc_merge.restype = ctypes.c_int
    lib.pc_merge.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.pc_serialized_size.restype = ctypes.c_size_t
    lib.pc_serialized_size.argtypes = [ctypes.c_void_p]
    lib.pc_serialize.restype = ctypes.c_size_t
    lib.pc_serialize.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
    lib.pc_deserialize.restype = ctypes.c_void_p
    lib.pc_deserialize.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    lib.pc_report.restype = ctypes.c_int
    lib.pc_report.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_int64),
        ctypes.POINTER(ctypes.c_double),
        ctypes.POINTER(ctypes.c_int32),
    ]
    return lib


_LIB: Optional[ctypes.CDLL] = _load()


def native_available() -> bool:
    """Return True if the C++ acceleration core is loaded."""
    return _LIB is not None


def backend_name() -> str:
    """Name of the active computation backend: ``native`` or ``python``."""
    return "native" if _LIB is not None else "python"


def lib() -> ctypes.CDLL:
    if _LIB is None:
        raise NativeError(
            "native core unavailable; set PAIRCORR_BACKEND=python or build it "
            "with `make native`."
        )
    return _LIB
