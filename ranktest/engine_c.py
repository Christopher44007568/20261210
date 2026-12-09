"""ctypes binding around the C merge engine in src/rank_core.c."""
import ctypes
import math
import os
import subprocess
import sys

from .engine_py import _is_missing

_LIB = None


def _lib_path():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "src", "librankcore.so")


def _source_path():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "src", "rank_core.c")


def build():
    """Compile the shared library on demand. Raises on failure."""
    global _LIB
    src, lib = _source_path(), _lib_path()
    need = (not os.path.exists(lib) or
            os.path.getmtime(src) > os.path.getmtime(lib))
    if need:
        cc = os.environ.get("CC", "cc")
        subprocess.run([cc, "-O2", "-fPIC", "-shared", src, "-o", lib, "-lm"],
                       check=True, capture_output=True)
    if _LIB is None or True:
        lib_obj = ctypes.CDLL(lib)
        lib_obj.rank_acc_new.restype = ctypes.c_void_p
        lib_obj.rank_acc_new.argtypes = []
        lib_obj.rank_acc_free.argtypes = [ctypes.c_void_p]
        lib_obj.rank_acc_total.restype = ctypes.c_size_t
        lib_obj.rank_acc_total.argtypes = [ctypes.c_void_p]
        lib_obj.rank_acc_missing.restype = ctypes.c_size_t
        lib_obj.rank_acc_missing.argtypes = [ctypes.c_void_p]
        lib_obj.rank_acc_add_block.restype = ctypes.c_int
        lib_obj.rank_acc_add_block.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_double), ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_double), ctypes.c_size_t]
        lib_obj.rank_acc_finalize.restype = ctypes.c_int
        lib_obj.rank_acc_finalize.argtypes = [ctypes.c_void_p]
        lib_obj.rank_acc_stats.restype = ctypes.c_int
        lib_obj.rank_acc_stats.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
            ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double)]
        lib_obj.rank_count_diff_le.restype = ctypes.c_longlong
        lib_obj.rank_count_diff_le.argtypes = [
            ctypes.POINTER(ctypes.c_double), ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_double), ctypes.c_size_t, ctypes.c_double]
        lib_obj.rank_acc_group_values.restype = ctypes.c_int
        lib_obj.rank_acc_group_values.argtypes = [
            ctypes.c_void_p, ctypes.c_int8,
            ctypes.POINTER(ctypes.c_double), ctypes.c_size_t]
        lib_obj.rank_hl_interval.restype = ctypes.c_int
        lib_obj.rank_hl_interval.argtypes = [
            ctypes.POINTER(ctypes.c_double), ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_double), ctypes.c_size_t,
            ctypes.c_longlong, ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_double)]
        _LIB = lib_obj
    return _LIB


def available():
    try:
        build()
        return True
    except (OSError, subprocess.SubprocessError):
        return False


class CRankEngine:
    name = "c"

    def __init__(self):
        self.lib = build()
        self.ptr = self.lib.rank_acc_new()
        if not self.ptr:
            raise MemoryError("rank_acc_new failed")
        self._finalized = False

    def __del__(self):
        try:
            if getattr(self, "ptr", None):
                self.lib.rank_acc_free(self.ptr)
        except Exception:
            pass

    @property
    def n_total(self):
        return int(self.lib.rank_acc_total(self.ptr))

    @property
    def n_missing(self):
        return int(self.lib.rank_acc_missing(self.ptr))

    @staticmethod
    def _as_array(values):
        clean = [float("nan") if _is_missing(v) else float(v) for v in values]
        arr = (ctypes.c_double * len(clean))(*clean) if clean else (ctypes.c_double * 0)()
        return arr, len(clean)

    def add_block(self, x, y):
        xa, nx = self._as_array(x)
        ya, ny = self._as_array(y)
        rc = self.lib.rank_acc_add_block(
            self.ptr, xa, nx, ya, ny)
        if rc:
            raise MemoryError("rank_acc_add_block failed (code %d)" % rc)

    def finalize(self):
        rc = self.lib.rank_acc_finalize(self.ptr)
        if rc == 2:
            from .api import RankTestError
            raise RankTestError("no non-missing observations were supplied")
        if rc:
            raise MemoryError("rank_acc_finalize failed (code %d)" % rc)
        self._finalized = True

    def stats(self):
        n1 = ctypes.c_size_t()
        n0 = ctypes.c_size_t()
        r1 = ctypes.c_double()
        tie = ctypes.c_double()
        vmin = ctypes.c_double()
        vmax = ctypes.c_double()
        rc = self.lib.rank_acc_stats(
            self.ptr, ctypes.byref(n1), ctypes.byref(n0),
            ctypes.byref(r1), ctypes.byref(tie),
            ctypes.byref(vmin), ctypes.byref(vmax))
        if rc:
            raise RuntimeError("rank_acc_stats failed (code %d)" % rc)
        return {"n1": n1.value, "n0": n0.value, "rank_sum_x": r1.value,
                "tie_term": tie.value, "vmin": vmin.value, "vmax": vmax.value}

    def group_values(self, group):
        total = self.lib.rank_acc_total(self.ptr)
        buf = (ctypes.c_double * max(total, 1))()
        k = self.lib.rank_acc_group_values(self.ptr, group, buf, total)
        if k < 0:
            raise RuntimeError("rank_acc_group_values failed (code %d)" % k)
        return list(buf[:k])

    def count_diff_le(self, x_sorted, y_sorted, delta):
        xa = (ctypes.c_double * len(x_sorted))(*x_sorted) if x_sorted else (ctypes.c_double * 0)()
        ya = (ctypes.c_double * len(y_sorted))(*y_sorted) if y_sorted else (ctypes.c_double * 0)()
        return int(self.lib.rank_count_diff_le(xa, len(x_sorted), ya, len(y_sorted), float(delta)))

    def hl_interval(self, xs, ys, k_lo):
        xa = (ctypes.c_double * len(xs))(*xs)
        ya = (ctypes.c_double * len(ys))(*ys)
        est = ctypes.c_double()
        lo = ctypes.c_double()
        hi = ctypes.c_double()
        rc = self.lib.rank_hl_interval(
            xa, len(xs), ya, len(ys), ctypes.c_longlong(k_lo),
            ctypes.byref(est), ctypes.byref(lo), ctypes.byref(hi))
        if rc:
            raise RuntimeError("rank_hl_interval failed (code %d)" % rc)
        return est.value, lo.value, hi.value
