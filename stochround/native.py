"""Loading and (re)building the optional C acceleration kernel.

The shipped repository contains a prebuilt ``native/libsrkernel.so`` on the
evaluation machine.  If it is missing, :func:`build_native` tries, in order:
``$STOCHROUND_CC``, a system ``cc``/``gcc``/``clang``, or the ``zig`` binary
bundled by the ``ziglang`` pip package.  The kernel is self-contained (no
libc symbols), so the zig build uses ``-nostdlib`` and needs no system
libc-dev package.

The package works fully without the native library: all numeric paths have a
bit-compatible pure-Python implementation.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

NATIVE_DIR = Path(__file__).resolve().parent / "native"
SOURCE_PATH = NATIVE_DIR / "sr_kernel.c"
LIB_PATH = NATIVE_DIR / "libsrkernel.so"

_LIB: ctypes.CDLL | None = None
_LOAD_ERROR: str | None = None


def _find_zig() -> str | None:
    zig = shutil.which("zig")
    if zig:
        return zig
    try:
        import ziglang  # type: ignore

        bundled = Path(ziglang.__file__).resolve().parent / "zig"
        if bundled.exists():
            return str(bundled)
    except Exception:
        pass
    return None


def build_native(verbose: bool = False) -> Path:
    """Compile the C kernel into :data:`LIB_PATH`; return the library path."""
    if not SOURCE_PATH.exists():
        raise FileNotFoundError(f"native source missing: {SOURCE_PATH}")
    NATIVE_DIR.mkdir(parents=True, exist_ok=True)
    env_cc = os.environ.get("STOCHROUND_CC")
    zig = _find_zig()
    cmd: list[str] | None = None
    if env_cc:
        cmd = [env_cc, "-O3", "-ffp-contract=off", "-shared", "-fPIC",
               str(SOURCE_PATH), "-o", str(LIB_PATH)]
    elif zig:
        cmd = [zig, "cc", "-O3", "-ffp-contract=off", "-shared", "-fPIC",
               "-nostdlib", str(SOURCE_PATH), "-o", str(LIB_PATH)]
    else:
        for compiler in ("cc", "gcc", "clang"):
            if shutil.which(compiler):
                cmd = [compiler, "-O3", "-ffp-contract=off", "-shared",
                       "-fPIC", str(SOURCE_PATH), "-o", str(LIB_PATH)]
                break
    if cmd is None:
        raise RuntimeError(
            "no C compiler found (set STOCHROUND_CC or install ziglang/gcc)")
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if verbose or proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or not LIB_PATH.exists():
        raise RuntimeError(f"native kernel build failed: {proc.stderr.strip()}")
    global _LIB, _LOAD_ERROR
    _LIB = None
    _LOAD_ERROR = None
    return LIB_PATH


def load_native(autobuild: bool = False) -> ctypes.CDLL | None:
    """Load the native kernel, returning ``None`` when unavailable."""
    global _LIB, _LOAD_ERROR
    if _LIB is not None:
        return _LIB
    if _LOAD_ERROR is not None and not autobuild:
        return None
    path = LIB_PATH
    if not path.exists() and autobuild:
        try:
            path = build_native()
        except Exception as exc:  # pragma: no cover - environment dependent
            _LOAD_ERROR = str(exc)
            return None
    if not path.exists():
        _LOAD_ERROR = f"missing {path}"
        return None
    try:
        lib = ctypes.CDLL(str(path))
        lib.sr_update.argtypes = [
            ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double), ctypes.c_int, ctypes.c_double,
            ctypes.c_double, ctypes.c_int, ctypes.c_uint64, ctypes.c_uint64,
        ]
        lib.sr_update.restype = ctypes.c_int
        lib.trunc_update.argtypes = [
            ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double), ctypes.c_int, ctypes.c_double,
            ctypes.c_double, ctypes.c_int,
        ]
        lib.trunc_update.restype = ctypes.c_int
        _LIB = lib
        return lib
    except OSError as exc:
        _LOAD_ERROR = str(exc)
        return None


def native_available() -> bool:
    return load_native() is not None


def native_backend_name() -> str:
    lib = load_native()
    if lib is None:
        return f"python-fallback ({_LOAD_ERROR or 'native library absent'})"
    return f"ctypes:{LIB_PATH.name}"
