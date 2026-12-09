from __future__ import annotations

from typing import Any, Optional

from .native import (
    STATUS_EMPTY_BOTH,
    STATUS_EMPTY_ONE,
    analyze_prepared,
    load_error,
    native_available,
)
from .normalize import PreparedSeries
from .reference import analyze_python
from .stats import asymptotic_ks_pvalue
from .types import KSDiffResult


def _normalize_status(raw: dict[str, Any]) -> str:
    code = raw.get("status_code")
    if code == STATUS_EMPTY_BOTH or raw.get("status") == "both_empty":
        return "both_empty"
    if code == STATUS_EMPTY_ONE or raw.get("status") == "one_empty":
        return "one_empty"
    return "ok"


def _build_result(
    raw: dict[str, Any],
    series_a: PreparedSeries,
    series_b: PreparedSeries,
    backend_name: str,
    compute_pvalue: bool,
    alpha: float,
) -> KSDiffResult:
    status = _normalize_status(raw)
    denominator = int(raw.get("denominator", 0) or 0)
    best_numerator = int(raw.get("best_numerator", 0) or 0)

    if denominator > 0:
        statistic = best_numerator / denominator
        d_plus = int(raw.get("positive_numerator", 0) or 0) / denominator
        d_minus = int(raw.get("negative_numerator", 0) or 0) / denominator
    else:
        statistic = float(raw.get("statistic", 0.0))
        d_plus = 0.0
        d_minus = 0.0

    p_value: Optional[float] = None
    significant: Optional[bool] = None
    if compute_pvalue and status == "ok":
        p_value = asymptotic_ks_pvalue(
            statistic, int(raw["n_a"]), int(raw["n_b"]), correction=True
        )
        if p_value is not None:
            significant = bool(p_value <= alpha)

    diagnostics: dict[str, Any] = {}
    for key in (
        "sort_backend_a",
        "sort_backend_b",
        "version",
        "statistic_c",
    ):
        if key in raw:
            diagnostics[key] = raw[key]
    if backend_name.startswith("cpp"):
        diagnostics["native_load_error"] = load_error()

    return KSDiffResult(
        statistic=statistic,
        location=raw.get("location"),
        n_a=int(raw["n_a"]),
        n_b=int(raw["n_b"]),
        missing_a=series_a.missing,
        missing_b=series_b.missing,
        raw_count_a=series_a.raw_count,
        raw_count_b=series_b.raw_count,
        direction=int(raw.get("direction", 0) or 0),
        d_plus=d_plus,
        d_plus_location=raw.get("d_plus_location"),
        d_minus=d_minus,
        d_minus_location=raw.get("d_minus_location"),
        best_numerator=best_numerator,
        denominator=denominator,
        status=status,
        backend=backend_name,
        counts_a_at_location=int(raw.get("counts_a_at_location", 0) or 0),
        counts_b_at_location=int(raw.get("counts_b_at_location", 0) or 0),
        p_value=p_value,
        significant=significant,
        alpha=alpha,
        diagnostics=diagnostics,
    )


def evaluate_prepared(
    series_a: PreparedSeries,
    series_b: PreparedSeries,
    *,
    backend: str = "auto",
    p_value: bool = True,
    alpha: float = 0.05,
) -> KSDiffResult:
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be in (0, 1)")
    if backend not in ("auto", "native", "python"):
        raise ValueError("backend must be one of: auto, native, python")

    a_is_empty = series_a.values is None or len(series_a.values) == 0
    b_is_empty = series_b.values is None or len(series_b.values) == 0
    if a_is_empty or b_is_empty:
        raw = analyze_python(series_a, series_b)
        return _build_result(
            raw, series_a, series_b, "python-empty-exact", p_value, alpha
        )

    if backend == "python":
        raw = analyze_python(series_a, series_b)
        return _build_result(raw, series_a, series_b, raw["backend"], p_value, alpha)

    native_eligible = (
        native_available()
        and series_a.kind in ("f64", "i64")
        and series_b.kind in ("f64", "i64")
    )

    if backend == "native" and not native_eligible:
        if not native_available():
            raise RuntimeError(
                "native ksdiff library is unavailable; run `bash build.sh` "
                "or use backend='python'"
            )
        raise ValueError(
            "native backend requires compact f64/i64 series; "
            "use backend='python' for object/Decimal inputs"
        )

    if native_eligible:
        try:
            raw = analyze_prepared(series_a, series_b)
            return _build_result(
                raw, series_a, series_b, str(raw.get("backend", "cpp-native")),
                p_value, alpha,
            )
        except (OverflowError, ValueError, RuntimeError, OSError):
            if backend == "native":
                raise

    raw = analyze_python(series_a, series_b)
    return _build_result(
        raw, series_a, series_b, "python-exact-fallback", p_value, alpha
    )
