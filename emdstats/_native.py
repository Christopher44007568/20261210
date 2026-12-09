"""Optional ctypes binding for the C merge/sweep kernel.

The summary stores its coordinates and masses as compact ``array('d')``
buffers, so the native path passes pointers directly (zero-copy views).  The
shared library is built by ``emdstats/native/build.sh``; loading is lazy and
best-effort.  If the library is missing, the compiler is unavailable, or
loading fails, :func:`native_available` returns ``False`` and the pure-Python
engine in :mod:`emdstats._engine` is used.

Set ``EMDSTATS_NO_NATIVE=1`` to force the pure-Python path (used by the
acceptance suite to certify the stdlib implementation on its own).
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
from array import array
from pathlib import Path
from typing import Optional, Tuple

NATIVE_DIR = Path(__file__).resolve().parent / "native"
NATIVE_LIB = NATIVE_DIR / "libemdnative.so"
BUILD_SCRIPT = NATIVE_DIR / "build.sh"

_lib: Optional[ctypes.CDLL] = None
_load_attempted = False


def _try_build() -> bool:
    """Compile the kernel if a C compiler is available."""
    if os.environ.get("EMDSTATS_NO_NATIVE"):
        return False
    if not BUILD_SCRIPT.exists():
        return False
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        return False
    try:
        result = subprocess.run(
            ["bash", str(BUILD_SCRIPT)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return result.returncode == 0 and NATIVE_LIB.exists()
    except (OSError, subprocess.SubprocessError):
        return False


def load_native() -> Optional[ctypes.CDLL]:
    """Return the loaded C library handle, or ``None`` when unavailable."""
    global _lib, _load_attempted
    if _lib is not None:
        return _lib
    if _load_attempted:
        return None
    _load_attempted = True

    if os.environ.get("EMDSTATS_NO_NATIVE"):
        return None

    if not NATIVE_LIB.exists() and not _try_build():
        return None

    try:
        lib = ctypes.CDLL(str(NATIVE_LIB))
        double_p = ctypes.POINTER(ctypes.c_double)
        lib.emd_merge.argtypes = [
            double_p, double_p, ctypes.c_long,
            double_p, double_p, ctypes.c_long,
            double_p, double_p, ctypes.POINTER(ctypes.c_long),
        ]
        lib.emd_merge.restype = ctypes.c_int
        lib.emd_w1.argtypes = [
            double_p, double_p, ctypes.c_long,
            double_p, double_p, ctypes.c_long,
            ctypes.c_int, ctypes.POINTER(ctypes.c_int),
        ]
        lib.emd_w1.restype = ctypes.c_double
        _lib = lib
        return _lib
    except (OSError, AttributeError):
        return None


def native_available() -> bool:
    return load_native() is not None


def engine_name() -> str:
    if os.environ.get("EMDSTATS_NO_NATIVE"):
        return "python"
    return "native-c" if load_native() is not None else "python"


def _view(buffer: array) -> "ctypes.Array":
    """Create a zero-copy ctypes double array view over an ``array('d')``."""
    return (ctypes.c_double * len(buffer)).from_buffer(buffer)


def native_merge_arrays(
    xa: array,
    wa: array,
    xb: array,
    wb: array,
) -> Tuple[array, array]:
    """C merge kernel over compact double arrays; returns trimmed arrays."""
    lib = load_native()
    if lib is None:  # pragma: no cover - caller checks availability
        raise RuntimeError("native engine unavailable")

    capacity = len(xa) + len(xb)
    out_x = array("d", [0.0]) * capacity
    out_w = array("d", [0.0]) * capacity
    out_n = ctypes.c_long(0)

    lib.emd_merge(
        _view(xa), _view(wa), len(xa),
        _view(xb), _view(wb), len(xb),
        _view(out_x), _view(out_w), ctypes.byref(out_n),
    )
    count = out_n.value
    return out_x[:count], out_w[:count]


def native_w1_array(
    xa: array,
    wa: array,
    xb: array,
    wb: array,
    normalize: bool = True,
) -> float:
    """C CDF-sweep kernel over compact double arrays."""
    lib = load_native()
    if lib is None:  # pragma: no cover
        raise RuntimeError("native engine unavailable")
    status = ctypes.c_int(-1)
    return float(
        lib.emd_w1(
            _view(xa), _view(wa), len(xa),
            _view(xb), _view(wb), len(xb),
            1 if normalize else 0,
            ctypes.byref(status),
        )
    )
