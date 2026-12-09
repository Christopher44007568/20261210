from __future__ import annotations
from typing import Any, Iterable, Optional, Sequence

from .engine import evaluate_prepared
from .normalize import SeriesBuilder, prepare_series
from .types import KSDiffResult


def _normalize_group(group: Any) -> str:
    if isinstance(group, str):
        name = group.strip().lower().replace("-", "_")
        if name in {"a", "x", "group_a", "control", "control_group", "first", "sample_a"}:
            return "a"
        if name in {"b", "y", "group_b", "treatment", "treatment_group", "second", "sample_b"}:
            return "b"
    if group == 0:
        return "a"
    if group == 1:
        return "b"
    raise ValueError("group must be 'a'/'b', 0/1, 'control' or 'treatment'")


class KSDiffer:
    """Chunk-accurate accumulator for two distribution samples.

    Feed arbitrary chunks in any order.  The final result depends only on the
    multiset of valid observations, not on chunk boundaries or arrival order.
    """

    def __init__(
        self,
        *,
        missing_values: Optional[Sequence[Any]] = None,
        parse_numeric_strings: bool = False,
        backend: str = "auto",
        p_value: bool = True,
        alpha: float = 0.05,
    ) -> None:
        self.group_a = SeriesBuilder(
            missing_values=missing_values,
            parse_numeric_strings=parse_numeric_strings,
        )
        self.group_b = SeriesBuilder(
            missing_values=missing_values,
            parse_numeric_strings=parse_numeric_strings,
        )
        self.backend = backend
        self.p_value = p_value
        self.alpha = alpha

    def add_a(self, values: Iterable[Any]) -> "KSDiffer":
        self.group_a.add(values)
        return self

    def add_b(self, values: Iterable[Any]) -> "KSDiffer":
        self.group_b.add(values)
        return self

    def add_control(self, values: Iterable[Any]) -> "KSDiffer":
        return self.add_a(values)

    def add_treatment(self, values: Iterable[Any]) -> "KSDiffer":
        return self.add_b(values)

    def add_chunk(self, group: Any, values: Iterable[Any]) -> "KSDiffer":
        if _normalize_group(group) == "a":
            return self.add_a(values)
        return self.add_b(values)

    def add_chunks(
        self,
        chunks_a: Iterable[Iterable[Any]] = (),
        chunks_b: Iterable[Iterable[Any]] = (),
    ) -> "KSDiffer":
        for chunk in chunks_a:
            self.add_a(chunk)
        for chunk in chunks_b:
            self.add_b(chunk)
        return self

    def add_ordered_chunk_pairs(
        self, chunk_pairs: Iterable[tuple[Iterable[Any], Iterable[Any]]]
    ) -> "KSDiffer":
        for chunk_a, chunk_b in chunk_pairs:
            self.add_a(chunk_a)
            self.add_b(chunk_b)
        return self

    def result(
        self,
        *,
        backend: Optional[str] = None,
        p_value: Optional[bool] = None,
        alpha: Optional[float] = None,
    ) -> KSDiffResult:
        return evaluate_prepared(
            self.group_a.finish(),
            self.group_b.finish(),
            backend=self.backend if backend is None else backend,
            p_value=self.p_value if p_value is None else p_value,
            alpha=self.alpha if alpha is None else alpha,
        )

    def ks_test(self, **kwargs: Any) -> KSDiffResult:
        return self.result(**kwargs)


def ks_diff(
    a: Iterable[Any],
    b: Iterable[Any],
    *,
    missing_values: Optional[Sequence[Any]] = None,
    parse_numeric_strings: bool = False,
    backend: str = "auto",
    p_value: bool = True,
    alpha: float = 0.05,
) -> KSDiffResult:
    """Compute the exact two-sample KS statistic and earliest max location."""
    series_a = prepare_series(
        a,
        missing_values=missing_values,
        parse_numeric_strings=parse_numeric_strings,
    )
    series_b = prepare_series(
        b,
        missing_values=missing_values,
        parse_numeric_strings=parse_numeric_strings,
    )
    return evaluate_prepared(
        series_a,
        series_b,
        backend=backend,
        p_value=p_value,
        alpha=alpha,
    )


def ks_two_sample(
    a: Iterable[Any],
    b: Iterable[Any],
    **kwargs: Any,
) -> KSDiffResult:
    """Alias matching the common statistical naming."""
    return ks_diff(a, b, **kwargs)


def ks_diff_chunks(
    chunks_a: Iterable[Iterable[Any]],
    chunks_b: Iterable[Iterable[Any]],
    *,
    missing_values: Optional[Sequence[Any]] = None,
    parse_numeric_strings: bool = False,
    backend: str = "auto",
    p_value: bool = True,
    alpha: float = 0.05,
) -> KSDiffResult:
    differ = KSDiffer(
        missing_values=missing_values,
        parse_numeric_strings=parse_numeric_strings,
        backend=backend,
        p_value=p_value,
        alpha=alpha,
    )
    differ.add_chunks(chunks_a, chunks_b)
    return differ.result()
