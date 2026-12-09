"""Bootstrap the user-local numpy install (no system pip/sudo available)."""

import os
import sys

HOME = os.path.expanduser("~")
LIB_ROOT = os.environ.get(
    "LOCAL_PYLIB_ROOT",
    os.path.join(HOME, "pylibs", "usr", "lib", "x86_64-linux-gnu"))
SITE_PACKAGES = os.path.join(
    HOME, "pylibs", "usr", "lib", "python3", "dist-packages")

if os.path.isdir(SITE_PACKAGES) and SITE_PACKAGES not in sys.path:
    sys.path.insert(0, SITE_PACKAGES)

for subdir in ("blas", "lapack", ""):
    candidate = os.path.join(LIB_ROOT, subdir) if subdir else LIB_ROOT
    if os.path.isdir(candidate):
        current = os.environ.get("LD_LIBRARY_PATH", "")
        entries = current.split(os.pathsep) if current else []
        if candidate not in entries:
            os.environ["LD_LIBRARY_PATH"] = os.pathsep.join(
                [candidate] + entries)

try:
    import ctypes

    for libname in ("libblas.so.3", "liblapack.so.3", "libgfortran.so.5"):
        for subdir in ("blas", "lapack", ""):
            candidate = os.path.join(LIB_ROOT, subdir, libname)
            if os.path.isfile(candidate):
                ctypes.CDLL(candidate, mode=ctypes.RTLD_GLOBAL)
                break
except Exception:
    pass
