"""Core pairwise-missing correlation accumulator.

Mathematical contract
---------------------

For variables ``i`` and ``j``, let ``S_ij`` be the set of rows in which both
cells are observed (pairwise deletion / pairwise complete observations).
Every pair keeps Welford sufficient statistics over ``S_ij``::

    n, mean_x, mean_y,
    sxx = sum (x - mean_x)^2,
    syy = sum (y - mean_y)^2,
    sxy = sum (x - mean_x)(y - mean_y)

and the reported Pearson coefficient is ``r = sxy / sqrt(sxx * syy)``.

The same summary supports exact parallel merging of shards via the parallel
Welford combination, so worker shards, contiguous chunks, round-robin chunks
and reverse arrival order all yield the same named-pair result within
floating-point rounding.  Missing cells are never converted to zero.
"""

from __future__ import annotations

import ctypes
import json
import math
import struct
from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence, Union

from . import native as _native

__all__ = [
    "STATUS_OK",
    "STATUS_INSUFFICIENT",
    "STATUS_ZERO_VAR_X",
    "STATUS_ZERO_VAR_Y",
    "STATUS_ZERO_VAR_BOTH",
    "STATUS_LABELS",
    "MISSING_TOKENS",
    "PairResult",
    "CorrelationReport",
    "MatrixResult",
    "CorrelationAccumulator",
    "merge_accumulators",
    "split_shards",
    "compute_correlation_matrix",
]

# Status codes are stable public strings.  The integer codes mirror the C++
# kernel's pc_report status enum and are only used on the native boundary.
STATUS_OK = "ok"
STATUS_INSUFFICIENT = "insufficient_samples"
STATUS_ZERO_VAR_X = "zero_variance_x"
STATUS_ZERO_VAR_Y = "zero_variance_y"
STATUS_ZERO_VAR_BOTH = "zero_variance_both"

STATUS_LABELS: dict[str, str] = {
    STATUS_OK: "both variables have positive variance on the paired sample",
    STATUS_INSUFFICIENT: "fewer than 2 paired observations; correlation undefined",
    STATUS_ZERO_VAR_X: "variable i is constant on the paired sample",
    STATUS_ZERO_VAR_Y: "variable j is constant on the paired sample",
    STATUS_ZERO_VAR_BOTH: "both variables are constant on the paired sample",
}

_NATIVE_STATUS_TO_STRING = {
    0: STATUS_OK,
    1: STATUS_INSUFFICIENT,
    2: STATUS_ZERO_VAR_X,
    3: STATUS_ZERO_VAR_Y,
    4: STATUS_ZERO_VAR_BOTH,
}

MISSING_TOKENS = frozenset(
    {"", "na", "n/a", "nan", "nani", "null", "none", ".", "missing", "?"}
)

_MISSING = object()

BlobKey = Union[int, str]
Row = Union[Sequence[Any], dict[str, Any]]


def pair_index(variables: int, i: int, j: int) -> int:
    """Canonical triangular slot index for ``0 <= i < j < variables``."""
    return i * (variables - 1) - i * (i - 1) // 2 + (j - i - 1)


def pair_count(variables: int) -> int:
    """Number of unordered variable pairs."""
    return variables * (variables - 1) // 2


@dataclass(frozen=True)
class PairResult:
    """Result for one variable pair."""

    i: int
    j: int
    name_i: str
    name_j: str
    n: int
    correlation: Optional[float]
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "i": self.i,
            "j": self.j,
            "variable_i": self.name_i,
            "variable_j": self.name_j,
            "n": self.n,
            "correlation": self.correlation,
            "status": self.status,
            "status_description": STATUS_LABELS[self.status],
        }


class CorrelationReport:
    """Immutable-ish snapshot of counts, correlations and explicit statuses."""

    def __init__(
        self,
        variables: Sequence[str],
        counts: Sequence[Sequence[int]],
        correlations: Sequence[Sequence[Optional[float]]],
        statuses: Sequence[Sequence[str]],
        *,
        backend: str,
        total_rows: int,
        missing_cells: int,
    ) -> None:
        self.variables = tuple(str(v) for v in variables)
        self.counts = [list(row) for row in counts]
        self.correlations = [list(row) for row in correlations]
        self.statuses = [list(row) for row in statuses]
        self.backend = backend
        self.total_rows = total_rows
        self.missing_cells = missing_cells

    def _index(self, key: BlobKey) -> int:
        if isinstance(key, bool):
            raise TypeError("variable key must be an int index or a name")
        if isinstance(key, int):
            if not 0 <= key < len(self.variables):
                raise IndexError(f"variable index {key} out of range")
            return key
        try:
            return self.variables.index(str(key))
        except ValueError as exc:
            raise KeyError(f"unknown variable name: {key!r}") from exc

    def pair(self, i: BlobKey, j: BlobKey) -> PairResult:
        """Return the :class:`PairResult` for a pair given indices or names."""
        ii = self._index(i)
        jj = self._index(j)
        if ii == jj:
            return PairResult(
                ii, jj, self.variables[ii], self.variables[jj],
                int(self.counts[ii][jj]), self.correlations[ii][jj],
                self.statuses[ii][jj],
            )
        a, b = (ii, jj) if ii < jj else (jj, ii)
        return PairResult(
            a, b, self.variables[a], self.variables[b],
            int(self.counts[a][b]), self.correlations[a][b],
            self.statuses[a][b],
        )

    def counts_matrix(self) -> list[list[int]]:
        return [list(row) for row in self.counts]

    def status_matrix(self) -> list[list[str]]:
        return [list(row) for row in self.statuses]

    def correlation_matrix(self, *, nan_for_undefined: bool = True) -> list[list[float]]:
        """Return correlations as floats; undefined pairs become NaN by default."""
        out: list[list[float]] = []
        for row in self.correlations:
            out.append([
                float("nan") if value is None else float(value) for value in row
            ] if nan_for_undefined else [0.0 if value is None else float(value) for value in row])
        return out

    def pairs(self) -> list[PairResult]:
        v = len(self.variables)
        return [self.pair(i, j) for i in range(v) for j in range(i + 1, v)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": "paircorr",
            "version": "1.0.0",
            "backend": self.backend,
            "variables": list(self.variables),
            "counts": self.counts,
            "correlations": self.correlations,
            "statuses": self.statuses,
            "metadata": {
                "total_rows": self.total_rows,
                "missing_cells": self.missing_cells,
                "pairwise_rule": "pair counted iff both cells observed",
            },
        }

    def to_json(self, indent: Optional[int] = 2) -> str:
        # allow_nan=False: undefined pairs are encoded as JSON null, never NaN.
        return json.dumps(self.to_dict(), indent=indent, allow_nan=False)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        defined = sum(
            1 for row in self.statuses for status in row if status == STATUS_OK
        ) // 2
        return (
            f"CorrelationReport(variables={len(self.variables)}, "
            f"ok_pairs={defined}, backend={self.backend!r})"
        )


# Descriptive alias used by callers that think of the result matrix itself.
MatrixResult = CorrelationReport


class _PyPair:
    __slots__ = ("n", "mx", "my", "sxx", "syy", "sxy")

    def __init__(self) -> None:
        self.n = 0
        self.mx = 0.0
        self.my = 0.0
        self.sxx = 0.0
        self.syy = 0.0
        self.sxy = 0.0


class _PyVar:
    __slots__ = ("n", "mx", "sxx")

    def __init__(self) -> None:
        self.n = 0
        self.mx = 0.0
        self.sxx = 0.0


def _py_add_pair(s: _PyPair, x: float, y: float) -> None:
    n = s.n
    if n == 0:
        s.n = 1
        s.mx = x
        s.my = y
        return
    new_n = n + 1
    dx = x - s.mx
    dy = y - s.my
    mx_new = s.mx + dx / new_n
    my_new = s.my + dy / new_n
    s.sxy += dx * (y - my_new)
    s.sxx += dx * (x - mx_new)
    s.syy += dy * (y - my_new)
    s.mx = mx_new
    s.my = my_new
    s.n = new_n


def _py_add_var(s: _PyVar, x: float) -> None:
    n = s.n
    if n == 0:
        s.n = 1
        s.mx = x
        return
    new_n = n + 1
    dx = x - s.mx
    mx_new = s.mx + dx / new_n
    s.sxx += dx * (x - mx_new)
    s.mx = mx_new
    s.n = new_n


def _py_merge_pair(dst: _PyPair, src: _PyPair) -> None:
    if src.n == 0:
        return
    if dst.n == 0:
        dst.n, dst.mx, dst.my = src.n, src.mx, src.my
        dst.sxx, dst.syy, dst.sxy = src.sxx, src.syy, src.sxy
        return
    na = float(dst.n)
    nb = float(src.n)
    total = na + nb
    dx = src.mx - dst.mx
    dy = src.my - dst.my
    dst.mx += dx * (nb / total)
    dst.my += dy * (nb / total)
    between = na * nb / total
    dst.sxx += src.sxx + dx * dx * between
    dst.syy += src.syy + dy * dy * between
    dst.sxy += src.sxy + dx * dy * between
    dst.n = dst.n + src.n


def _py_merge_var(dst: _PyVar, src: _PyVar) -> None:
    if src.n == 0:
        return
    if dst.n == 0:
        dst.n, dst.mx, dst.sxx = src.n, src.mx, src.sxx
        return
    na = float(dst.n)
    nb = float(src.n)
    total = na + nb
    dx = src.mx - dst.mx
    dst.mx += dx * (nb / total)
    dst.sxx += src.sxx + dx * dx * (na * nb / total)
    dst.n = dst.n + src.n


class CorrelationAccumulator:
    """Streaming pairwise-correlation accumulator.

    Parameters
    ----------
    variables:
        Optional ordered variable names.  If omitted and ``n_variables`` is
        not given, the count is inferred from the first row and names become
        ``v0, v1, ...``.
    n_variables:
        Explicit number of variables with default names.
    missing_values:
        Extra numeric sentinels (e.g. ``(-999,)``) treated as missing in
        addition to ``None``/``NaN`` and the common textual tokens.
    backend:
        ``"native"``, ``"python"`` or ``None`` (auto-detect).
    """

    def __init__(
        self,
        variables: Optional[Sequence[BlobKey]] = None,
        *,
        n_variables: Optional[int] = None,
        missing_values: Iterable[float] = (),
        backend: Optional[str] = None,
    ) -> None:
        if variables is not None and n_variables is not None:
            raise ValueError("pass either `variables` or `n_variables`, not both")
        if backend is not None and backend not in ("native", "python"):
            raise ValueError("backend must be 'native', 'python' or None")
        self._backend_pref = backend
        self._missing_sentinels = frozenset(float(v) for v in missing_values)
        self._variables: list[str] = []
        self._v: Optional[int] = None
        self._h: Optional[int] = None
        self._lib = None
        self._pairs: Optional[list[_PyPair]] = None
        self._vars: Optional[list[_PyVar]] = None
        self._buf: Optional[ctypes.Array] = None
        self._vals: list[float] = []
        self._total_rows = 0
        self._missing_cells = 0

        if variables is not None:
            self._set_variables([str(v) for v in variables])
        elif n_variables is not None:
            if int(n_variables) <= 0:
                raise ValueError("n_variables must be positive")
            self._set_variables([f"v{i}" for i in range(int(n_variables))])

    # ------------------------------------------------------------------ setup

    @property
    def variables(self) -> list[str]:
        return list(self._variables)

    @property
    def n_variables(self) -> int:
        if self._v is None:
            raise RuntimeError("variable count not known until the first update")
        return self._v

    @property
    def backend(self) -> str:
        return "native" if self._h is not None else "python"

    @property
    def total_rows(self) -> int:
        return self._total_rows

    @property
    def missing_cells(self) -> int:
        return self._missing_cells

    def _set_variables(self, names: Sequence[str]) -> None:
        v = len(names)
        if v <= 0:
            raise ValueError("at least one variable is required")
        if len(set(names)) != len(names):
            raise ValueError(f"variable names must be unique: {names!r}")
        self._variables = list(names)
        self._init_backend(v)

    def _init_backend(self, v: int) -> None:
        self._v = v
        use_native = self._backend_pref != "python" and _native.native_available()
        if self._backend_pref == "native" and not _native.native_available():
            raise _native.NativeError(
                "native backend requested but libpaircorr.so is unavailable; "
                "build it with `make native` or use backend='python'."
            )
        if use_native:
            self._lib = _native.lib()
            handle = self._lib.pc_new(ctypes.c_int(v))
            if not handle:
                raise RuntimeError(f"pc_new({v}) failed")
            self._h = int(handle)
            self._buf = (ctypes.c_double * v)()
            self._pairs = None
            self._vars = None
        else:
            self._h = None
            self._lib = None
            self._buf = None
            self._pairs = [_PyPair() for _ in range(pair_count(v))]
            self._vars = [_PyVar() for _ in range(v)]
        self._vals = [0.0] * v

    def _ensure_v(self, length: int) -> None:
        if self._v is None:
            self._set_variables([f"v{i}" for i in range(length)])
        elif length != self._v:
            raise ValueError(
                f"row length {length} does not match variable count {self._v}"
            )

    def _index(self, key: BlobKey) -> int:
        if isinstance(key, bool):
            raise TypeError("variable key must be an int index or a name")
        if isinstance(key, int):
            if self._v is None or not 0 <= key < self._v:
                raise IndexError(f"variable index {key} out of range")
            return key
        try:
            return self._variables.index(str(key))
        except ValueError as exc:
            raise KeyError(f"unknown variable name: {key!r}") from exc

    # ------------------------------------------------------------- cell rules

    def _coerce_cell(self, cell: Any) -> Union[float, object]:
        if cell is _MISSING:
            return _MISSING
        if cell is None:
            return _MISSING
        if isinstance(cell, bool):
            return float(cell)
        if isinstance(cell, (int, float)):
            value = float(cell)
            if math.isnan(value) or not math.isfinite(value):
                return _MISSING
            if value in self._missing_sentinels:
                return _MISSING
            return value
        if isinstance(cell, str):
            token = cell.strip().lower()
            if token in MISSING_TOKENS:
                return _MISSING
            try:
                value = float(token)
            except ValueError as exc:
                raise ValueError(f"cannot parse numeric cell {cell!r}") from exc
            if math.isnan(value) or not math.isfinite(value):
                return _MISSING
            if value in self._missing_sentinels:
                return _MISSING
            return value
        raise TypeError(f"unsupported cell value type {type(cell).__name__}: {cell!r}")

    def _row_cells(self, row: Row) -> list[Any]:
        if isinstance(row, dict):
            known = set(self._variables)
            unknown = [key for key in row if str(key) not in known] if known else []
            if unknown:
                raise ValueError(f"row contains unknown variable names: {unknown!r}")
            return [row.get(name, _MISSING) for name in self._variables]
        if isinstance(row, (list, tuple)):
            return list(row)
        raise TypeError(f"row must be a sequence or dict, got {type(row).__name__}")

    def _infer_schema_from_row(self, row: Row) -> None:
        """Infer variable names/width from the first row when schema is absent."""
        if self._v is not None:
            return
        if isinstance(row, dict):
            self._set_variables([str(key) for key in row.keys()])
        elif isinstance(row, (list, tuple)):
            self._set_variables([f"v{i}" for i in range(len(row))])
        else:
            raise TypeError(f"row must be a sequence or dict, got {type(row).__name__}")

    # ---------------------------------------------------------------- updates

    def update(self, row: Row) -> "CorrelationAccumulator":
        """Ingest one observation row aligned to ``variables``.

        A sequence is interpreted positionally; a dict maps variable names to
        values (missing keys are missing cells).  Returns ``self``.
        """
        self._infer_schema_from_row(row)
        cells = self._row_cells(row)
        self._ensure_v(len(cells))
        assert self._v is not None
        v = self._v

        present: list[int] = []
        if self._h is not None:
            missing = self._update_native_row(cells, v)
        else:
            vals = self._vals
            for k, cell in enumerate(cells):
                value = self._coerce_cell(cell)
                if value is _MISSING:
                    vals[k] = math.nan
                else:
                    vals[k] = value  # type: ignore[assignment]
                    present.append(k)
            assert self._pairs is not None and self._vars is not None
            for i in present:
                _py_add_var(self._vars[i], vals[i])
            for a in range(len(present)):
                i = present[a]
                xi = vals[i]
                for b in range(a + 1, len(present)):
                    j = present[b]
                    _py_add_pair(
                        self._pairs[pair_index(v, i, j)], xi, vals[j]
                    )

        self._total_rows += 1
        if self._h is not None:
            self._missing_cells += missing
        else:
            self._missing_cells += v - len(present)
        return self

    def _update_native_row(self, cells: list[Any], v: int) -> int:
        """Send one row to the C++ kernel; return the number of missing cells."""
        assert self._lib is not None and self._buf is not None
        # Fast path for dense numeric rows without user sentinels: ctypes
        # converts the whole sequence in C.  None/strings/sentinels raise and
        # fall back to the full rule-aware normalization into the reused buffer.
        if not self._missing_sentinels:
            try:
                buf = (ctypes.c_double * v)(*cells)
            except (TypeError, ValueError, OverflowError):
                buf = self._buf
                for k, cell in enumerate(cells):
                    value = self._coerce_cell(cell)
                    buf[k] = math.nan if value is _MISSING else value  # type: ignore[assignment]
        else:
            buf = self._buf
            for k, cell in enumerate(cells):
                value = self._coerce_cell(cell)
                buf[k] = math.nan if value is _MISSING else value  # type: ignore[assignment]
        rc = self._lib.pc_update_row(
            self._h, ctypes.cast(buf, ctypes.POINTER(ctypes.c_double)), v
        )
        if rc < 0:
            raise RuntimeError(f"pc_update_row failed with code {rc}")
        return rc

    def update_batch(self, rows: Iterable[Row]) -> "CorrelationAccumulator":
        """Ingest many rows.  Uses one native call for dense sequence rows."""
        rows = list(rows)
        if not rows:
            return self
        self._infer_schema_from_row(rows[0])
        first_cells = self._row_cells(rows[0])
        self._ensure_v(len(first_cells))
        assert self._v is not None
        v = self._v

        use_bulk_native = (
            self._h is not None
            and all(isinstance(row, (list, tuple)) for row in rows)
        )
        if use_bulk_native:
            flat = (ctypes.c_double * (len(rows) * v))()
            missing = 0
            for r, row in enumerate(rows):
                cells = self._row_cells(row)
                if len(cells) != v:
                    raise ValueError(
                        f"row {r} length {len(cells)} != variable count {v}"
                    )
                base = r * v
                for k, cell in enumerate(cells):
                    value = self._coerce_cell(cell)
                    if value is _MISSING:
                        flat[base + k] = math.nan
                        missing += 1
                    else:
                        flat[base + k] = value  # type: ignore[assignment]
            rc = self._lib.pc_update_rows(
                self._h,
                ctypes.cast(flat, ctypes.POINTER(ctypes.c_double)),
                len(rows),
                v,
            )
            if rc < 0:
                raise RuntimeError(f"pc_update_rows failed with code {rc}")
            self._total_rows += len(rows)
            self._missing_cells += missing
            return self

        for row in rows:
            self.update(row)
        return self

    def update_pair(
        self, i: BlobKey, j: BlobKey, x: float, y: float
    ) -> "CorrelationAccumulator":
        """Update one directly-observed pair ``(i, j)`` with values ``(x, y)``."""
        ii = self._index(i)
        jj = self._index(j)
        if ii == jj:
            raise ValueError("update_pair requires two distinct variables")
        xf = self._coerce_cell(x)
        yf = self._coerce_cell(y)
        if xf is _MISSING or yf is _MISSING:
            raise ValueError("update_pair requires finite observed values")
        a, b, xa, yb = (ii, jj, xf, yf) if ii < jj else (jj, ii, yf, xf)
        if self._h is not None:
            rc = self._lib.pc_update_pair(self._h, a, b, xa, yb)
            if rc != 0:
                raise RuntimeError(f"pc_update_pair failed with code {rc}")
        else:
            assert self._pairs is not None
            _py_add_pair(self._pairs[pair_index(self._v, a, b)], xa, yb)
        return self

    # ---------------------------------------------------------------- report

    def report(self) -> CorrelationReport:
        """Build a point-in-time :class:`CorrelationReport`."""
        if self._v is None:
            return CorrelationReport(
                [], [], [], [], backend=self.backend,
                total_rows=0, missing_cells=0,
            )
        v = self._v
        if self._h is not None:
            counts_arr = (ctypes.c_int64 * (v * v))()
            corr_arr = (ctypes.c_double * (v * v))()
            status_arr = (ctypes.c_int32 * (v * v))()
            rc = self._lib.pc_report(
                self._h, counts_arr, corr_arr, status_arr
            )
            if rc != 0:
                raise RuntimeError(f"pc_report failed with code {rc}")
            counts: list[list[int]] = []
            correlations: list[list[Optional[float]]] = []
            statuses: list[list[str]] = []
            for i in range(v):
                crow: list[int] = []
                rrow: list[Optional[float]] = []
                srow: list[str] = []
                for j in range(v):
                    pos = i * v + j
                    code = int(status_arr[pos])
                    crow.append(int(counts_arr[pos]))
                    status = _NATIVE_STATUS_TO_STRING.get(code, STATUS_INSUFFICIENT)
                    srow.append(status)
                    rrow.append(
                        None if code != 0 else float(corr_arr[pos])
                    )
                counts.append(crow)
                correlations.append(rrow)
                statuses.append(srow)
        else:
            assert self._pairs is not None and self._vars is not None
            counts = [[0] * v for _ in range(v)]
            correlations = [[None] * v for _ in range(v)]
            statuses = [[STATUS_INSUFFICIENT] * v for _ in range(v)]
            for i in range(v):
                vs = self._vars[i]
                counts[i][i] = vs.n
                if vs.n < 2:
                    statuses[i][i] = STATUS_INSUFFICIENT
                    correlations[i][i] = None
                elif vs.sxx > 0.0:
                    statuses[i][i] = STATUS_OK
                    correlations[i][i] = 1.0
                else:
                    statuses[i][i] = STATUS_ZERO_VAR_X
                    correlations[i][i] = None
            for i in range(v):
                for j in range(i + 1, v):
                    s = self._pairs[pair_index(v, i, j)]
                    counts[i][j] = counts[j][i] = s.n
                    if s.n < 2:
                        status = STATUS_INSUFFICIENT
                        r: Optional[float] = None
                    else:
                        zx = s.sxx <= 0.0
                        zy = s.syy <= 0.0
                        if zx and zy:
                            status = STATUS_ZERO_VAR_BOTH
                        elif zx:
                            status = STATUS_ZERO_VAR_X
                        elif zy:
                            status = STATUS_ZERO_VAR_Y
                        else:
                            denom = math.sqrt(s.sxx * s.syy)
                            rr = s.sxy / denom
                            if rr > 1.0:
                                rr = 1.0
                            elif rr < -1.0:
                                rr = -1.0
                            status = STATUS_OK
                            r = rr
                    statuses[i][j] = statuses[j][i] = status
                    correlations[i][j] = correlations[j][i] = r
        return CorrelationReport(
            self._variables, counts, correlations, statuses,
            backend=self.backend,
            total_rows=self._total_rows,
            missing_cells=self._missing_cells,
        )

    def snapshot(self) -> CorrelationReport:
        """Alias for :meth:`report`."""
        return self.report()

    # ------------------------------------------------------------ merge / io

    def merge(self, other: "CorrelationAccumulator") -> "CorrelationAccumulator":
        """Merge another shard summary into this accumulator (in place)."""
        if not isinstance(other, CorrelationAccumulator):
            raise TypeError("can only merge CorrelationAccumulator instances")
        if self._v is None:
            self._set_variables(other.variables)
        if other._v is None:
            return self
        if self._v != other._v:
            raise ValueError(
                f"cannot merge accumulators with {self._v} and {other._v} variables"
            )
        if self._h is not None and other._h is not None and self._lib is other._lib:
            rc = self._lib.pc_merge(self._h, other._h)
            if rc != 0:
                raise RuntimeError(f"pc_merge failed with code {rc}")
        elif self._h is not None:
            # self native, other python: import other's canonical blob natively.
            blob = other.to_bytes()
            imported = CorrelationAccumulator.from_bytes(
                blob, variables=self._variables, backend="native"
            )
            rc = self._lib.pc_merge(self._h, imported._h)
            if rc != 0:
                raise RuntimeError(f"pc_merge failed with code {rc}")
        else:
            if other._h is not None:
                blob = other.to_bytes()
                imported = CorrelationAccumulator.from_bytes(
                    blob, variables=self._variables, backend="python"
                )
                assert imported._pairs is not None and self._pairs is not None
                for k, src in enumerate(imported._pairs):
                    _py_merge_pair(self._pairs[k], src)
                for k, src in enumerate(imported._vars or []):
                    _py_merge_var(self._vars[k], src)
            else:
                assert self._pairs is not None and other._pairs is not None
                for k, src in enumerate(other._pairs):
                    _py_merge_pair(self._pairs[k], src)
                for k, src in enumerate(other._vars or []):
                    _py_merge_var(self._vars[k], src)
        self._total_rows += other._total_rows
        self._missing_cells += other._missing_cells
        return self

    def to_bytes(self) -> bytes:
        """Serialize the canonical sufficient-statistic payload."""
        if self._v is None:
            return b""
        v = self._v
        if self._h is not None:
            size = self._lib.pc_serialized_size(self._h)
            buffer = ctypes.create_string_buffer(size)
            written = self._lib.pc_serialize(self._h, buffer, size)
            if written != size:
                raise RuntimeError("native serialization size mismatch")
            return buffer.raw[:written]
        assert self._pairs is not None and self._vars is not None
        out = bytearray()
        out += b"PCRR"
        out += struct.pack("<H", 1)
        out += struct.pack("<I", v)
        out += struct.pack("<Q", pair_count(v))
        for s in self._pairs:
            out += struct.pack("<q5d", s.n, s.mx, s.my, s.sxx, s.syy, s.sxy)
        for s in self._vars:
            out += struct.pack("<q2d", s.n, s.mx, s.sxx)
        return bytes(out)

    @classmethod
    def from_bytes(
        cls,
        data: bytes,
        *,
        variables: Optional[Sequence[str]] = None,
        backend: Optional[str] = None,
    ) -> "CorrelationAccumulator":
        """Rebuild an accumulator from :meth:`to_bytes` output."""
        if not data.startswith(b"PCRR"):
            raise ValueError("invalid paircorr snapshot magic")
        version = struct.unpack_from("<H", data, 4)[0]
        if version != 1:
            raise ValueError(f"unsupported snapshot format version {version}")
        v = struct.unpack_from("<I", data, 6)[0]
        expected_p = pair_count(v)
        p = struct.unpack_from("<Q", data, 10)[0]
        if p != expected_p:
            raise ValueError("snapshot pair count mismatch")
        names = list(variables) if variables is not None else [f"v{i}" for i in range(v)]
        if len(names) != v:
            raise ValueError(f"expected {v} variable names, got {len(names)}")

        want_native = backend != "python" and _native.native_available()
        if backend == "native" and not _native.native_available():
            raise _native.NativeError("native backend unavailable for from_bytes")
        acc = cls.__new__(cls)
        acc._backend_pref = backend
        acc._missing_sentinels = frozenset()
        acc._variables = names
        acc._v = v
        acc._total_rows = 0
        acc._missing_cells = 0
        acc._buf = None
        acc._vals = [0.0] * v
        if want_native:
            lib = _native.lib()
            buffer = ctypes.create_string_buffer(data, len(data))
            handle = lib.pc_deserialize(buffer, len(data))
            if not handle:
                raise ValueError("native deserialize rejected the snapshot")
            acc._h = int(handle)
            acc._lib = lib
            acc._pairs = None
            acc._vars = None
            acc._buf = (ctypes.c_double * v)()
            return acc

        acc._h = None
        acc._lib = None
        acc._pairs = [_PyPair() for _ in range(expected_p)]
        acc._vars = [_PyVar() for _ in range(v)]
        offset = 18
        for slot in acc._pairs:
            n, mx, my, sxx, syy, sxy = struct.unpack_from("<q5d", data, offset)
            offset += 48
            slot.n = n
            slot.mx, slot.my = mx, my
            slot.sxx, slot.syy, slot.sxy = sxx, syy, sxy
        for slot in acc._vars:
            n, mx, sxx = struct.unpack_from("<q2d", data, offset)
            offset += 24
            slot.n, slot.mx, slot.sxx = n, mx, sxx
        return acc

    # ---------------------------------------------------------------- memory

    def state_record_count(self) -> int:
        """Number of fixed-size pair summary records (one per unordered pair)."""
        return pair_count(self._v or 0)

    def state_bytes_compact(self) -> int:
        """Bytes of the canonical sufficient-statistic payload."""
        if self._v is None:
            return 0
        return len(self.to_bytes())

    def state_bytes_native(self) -> int:
        """Bytes of the resident native struct array (0 on Python backend)."""
        if self._h is None:
            return 0
        return int(self._lib.pc_native_struct_bytes(self._h))

    def __del__(self) -> None:  # pragma: no cover - defensive cleanup
        handle = getattr(self, "_h", None)
        lib = getattr(self, "_lib", None)
        if handle and lib is not None:
            try:
                lib.pc_free(handle)
            except Exception:
                pass

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"CorrelationAccumulator(variables={self._variables!r}, "
            f"rows={self._total_rows}, backend={self.backend!r})"
        )


def split_shards(rows: Sequence[Row], shards: int) -> list[list[Row]]:
    """Split rows into ``shards`` contiguous, non-empty chunks when possible."""
    shards = max(1, int(shards))
    total = len(rows)
    if total == 0:
        return [[] for _ in range(shards)]
    shards = min(shards, total)
    base, extra = divmod(total, shards)
    chunks: list[list[Row]] = []
    start = 0
    for k in range(shards):
        size = base + (1 if k < extra else 0)
        chunks.append(list(rows[start:start + size]))
        start += size
    return chunks


def merge_accumulators(
    accumulators: Sequence[CorrelationAccumulator],
    *,
    variables: Optional[Sequence[str]] = None,
    backend: Optional[str] = None,
) -> CorrelationAccumulator:
    """Merge any number of shard accumulators into a fresh accumulator.

    Merge order follows the input sequence; the Welford combination is
    associative up to rounding, and worker results are always canonicalized
    by shard id before calling this.
    """
    if not accumulators:
        raise ValueError("merge_accumulators requires at least one accumulator")
    names = list(variables) if variables is not None else list(accumulators[0].variables)
    base = CorrelationAccumulator(names, backend=backend)
    for acc in accumulators:
        base.merge(acc)
    return base


def compute_correlation_matrix(
    rows: Iterable[Row],
    variables: Optional[Sequence[str]] = None,
    *,
    missing_values: Iterable[float] = (),
    backend: Optional[str] = None,
) -> CorrelationReport:
    """One-shot convenience: ingest all rows and return the report."""
    acc = CorrelationAccumulator(
        variables, missing_values=missing_values, backend=backend
    )
    acc.update_batch(list(rows))
    return acc.report()
