"""Loading and optional rebuilding of the C autocorrelation kernel."""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
from pathlib import Path

NATIVE_DIR = Path(__file__).resolve().parent / "native"
SOURCE_PATH = NATIVE_DIR / "sac_kernel.c"
LIB_PATH = NATIVE_DIR / "libsackernel.so"

_LIB: ctypes.CDLL | None = None
_LOAD_ERROR: str | None = None


def build_native(verbose: bool = False) -> Path:
    """Compile the self-contained C kernel into the package directory."""
    if not SOURCE_PATH.exists():
        raise FileNotFoundError(f"native source missing: {SOURCE_PATH}")
    NATIVE_DIR.mkdir(parents=True, exist_ok=True)
    compiler = os_environ_cc()
    if compiler is None:
        raise RuntimeError("no C compiler found; set SAC_CC or install gcc/clang")
    cmd = [
        compiler,
        "-std=c11",
        "-O3",
        "-fPIC",
        "-shared",
        str(SOURCE_PATH),
        "-o",
        str(LIB_PATH),
        "-lm",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if verbose or proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or not LIB_PATH.exists():
        raise RuntimeError(f"native kernel build failed: {proc.stderr.strip()}")
    global _LIB, _LOAD_ERROR
    _LIB = None
    _LOAD_ERROR = None
    return LIB_PATH


def os_environ_cc() -> str | None:
    import os

    configured = os.environ.get("SAC_CC")
    if configured:
        return configured
    for candidate in ("cc", "gcc", "clang"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def load_native(autobuild: bool = False) -> ctypes.CDLL | None:
    """Return the configured ctypes library, or ``None`` for pure Python."""
    global _LIB, _LOAD_ERROR
    if _LIB is not None:
        return _LIB
    if _LOAD_ERROR is not None and not autobuild:
        return None
    if not LIB_PATH.exists() and autobuild:
        try:
            build_native()
        except Exception as exc:  # pragma: no cover - environment dependent
            _LOAD_ERROR = str(exc)
            return None
    if not LIB_PATH.exists():
        _LOAD_ERROR = f"missing {LIB_PATH}"
        return None
    try:
        lib = ctypes.CDLL(str(LIB_PATH))
        lib.sac_correlate_ordered.argtypes = [
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_ubyte),
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_longlong),
        ]
        lib.sac_correlate_ordered.restype = ctypes.c_int
        _LIB = lib
        return lib
    except OSError as exc:
        _LOAD_ERROR = str(exc)
        return None


def native_available() -> bool:
    return load_native() is not None


def backend_name() -> str:
    lib = load_native()
    if lib is None:
        return f"python-fallback ({_LOAD_ERROR or 'native library absent'})"
    return f"ctypes:{LIB_PATH.name}"
