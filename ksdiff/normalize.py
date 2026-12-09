from __future__ import annotations

import math
import numbers
from array import array
from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence

INT64_MIN = -(1 << 63)
INT64_MAX = (1 << 63) - 1

DEFAULT_MISSING_TOKENS: tuple[Any, ...] = (
    None,
    "",
    "nan",
    "NaN",
    "NAN",
    "na",
    "NA",
    "n/a",
    "N/A",
    "null",
    "NULL",
    "none",
    "None",
    ".",
    "-",
    "—",
)


@dataclass(frozen=True)
class PreparedSeries:
    kind: str  # "f64", "i64", "object", or "empty"
    values: Any
    missing: int
    raw_count: int


def is_missing_value(value: Any, tokens: Optional[Sequence[Any]] = None) -> bool:
    """Return True for explicit missing observations.

    NaN and ``None`` are always missing.  Additional textual/sentinel tokens
    are supported for CSV-like chunk inputs.  Missing values are counted and
    removed before any statistic is calculated; they are never replaced by 0.
    """
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True

    active_tokens = DEFAULT_MISSING_TOKENS if tokens is None else tokens
    text = value.strip() if isinstance(value, str) else value
    for token in active_tokens:
        if token is None:
            if value is None:
                return True
            continue
        if isinstance(token, float) and math.isnan(token):
            if isinstance(value, float) and math.isnan(value):
                return True
            continue
        if isinstance(token, str) and isinstance(text, str):
            if text == token or text == token.strip():
                return True
        else:
            try:
                if text == token:
                    return True
            except Exception:
                pass
    return False


def parse_numeric_string(value: str) -> Optional[float | int]:
    text = value.strip()
    if not text:
        return None
    try:
        return int(text, 10)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return None


class SeriesBuilder:
    """Accumulate one group from arbitrarily many chunks.

    The fast path stores compact ``array('d')`` or ``array('q')`` values.
    Mixed/exact-large inputs fall back to Python objects, preserving exact
    ordering for integers, Decimals, Fractions and comparable user types.
    """

    def __init__(
        self,
        missing_values: Optional[Sequence[Any]] = None,
        parse_numeric_strings: bool = False,
    ) -> None:
        self.missing_tokens = (
            tuple(missing_values) if missing_values is not None else DEFAULT_MISSING_TOKENS
        )
        self.parse_numeric_strings = parse_numeric_strings
        # The bulk array constructors do not apply user-supplied sentinel
        # policy; custom missing values therefore use the explicit loop.
        self.fast_bulk_enabled = missing_values is None
        self._floats: array[float] = array("d")
        self._integers: array[int] = array("q")
        self._objects: list[Any] = []
        self.mode = "empty"
        self.missing_count = 0
        self.raw_count = 0

    def add(self, values: Any) -> "SeriesBuilder":
        if isinstance(values, (str, bytes, bytearray, memoryview)) or not hasattr(
            values, "__iter__"
        ):
            self.add_one(values)
            return self
        if (
            self.fast_bulk_enabled
            and isinstance(values, (list, tuple, array))
            and self._add_bulk(values)
        ):
            return self
        for value in values:
            self.add_one(value)
        return self

    def _add_bulk(self, values: list[Any] | tuple[Any, ...] | array[Any]) -> bool:
        self.raw_count += len(values)

        try:
            integer_part = array("q", values)
        except (TypeError, OverflowError, ValueError):
            integer_part = None
        else:
            self._append_bulk_integers(integer_part)
            return True

        try:
            float_part = array("d", values)
        except (TypeError, OverflowError, ValueError):
            self.raw_count -= len(values)
            return False

        missing = self._compact_float_part(float_part)
        self.missing_count += missing
        self._append_bulk_floats(float_part)
        return True

    @staticmethod
    def _compact_float_part(float_part: array[float]) -> int:
        try:
            from .native import compact_f64_nan

            return compact_f64_nan(float_part)
        except Exception:
            write = 0
            missing = 0
            for value in float_part:
                if math.isnan(value):
                    missing += 1
                else:
                    float_part[write] = value
                    write += 1
            if write < len(float_part):
                del float_part[write:]
            return missing

    def _append_bulk_integers(self, integer_part: array[int]) -> None:
        if len(integer_part) == 0:
            return
        if self.mode in ("empty", "i64"):
            self._integers.extend(integer_part)
            self.mode = "i64"
            return

        if self.mode == "f64":
            exact = all(
                int(float(value)) == value for value in integer_part
            )
            if exact:
                self._floats.extend(array("d", (float(value) for value in integer_part)))
            else:
                self._switch_to_object()
                self._objects.extend(integer_part)
            return

        self._objects.extend(integer_part)

    def _append_bulk_floats(self, float_part: array[float]) -> None:
        if len(float_part) == 0:
            return
        if self.mode in ("empty", "f64"):
            self._floats.extend(float_part)
            self.mode = "f64"
            return

        if self.mode == "i64":
            exact = all(int(float(value)) == value for value in self._integers)
            if exact:
                self._floats = array(
                    "d", (float(value) for value in self._integers)
                )
                self._integers = array("q")
                self.mode = "f64"
                self._floats.extend(float_part)
            else:
                self._switch_to_object()
                self._objects.extend(float_part)
            return

        self._objects.extend(float_part)

    def add_one(self, value: Any) -> "SeriesBuilder":
        self.raw_count += 1
        if is_missing_value(value, self.missing_tokens):
            self.missing_count += 1
            return self
        self._append_valid(value)
        return self

    def finish(self) -> PreparedSeries:
        if self.mode == "i64":
            return PreparedSeries("i64", self._integers, self.missing_count, self.raw_count)
        if self.mode == "f64":
            return PreparedSeries("f64", self._floats, self.missing_count, self.raw_count)
        if self.mode == "object":
            return PreparedSeries("object", self._objects, self.missing_count, self.raw_count)
        return PreparedSeries("empty", None, self.missing_count, self.raw_count)

    def _switch_to_object(self) -> None:
        if self.mode == "i64":
            self._objects = list(self._integers)
            self._integers = array("q")
        elif self.mode == "f64":
            self._objects = list(self._floats)
            self._floats = array("d")
        self.mode = "object"

    def _append_valid(self, value: Any) -> None:
        if self.mode == "object":
            self._objects.append(value)
            return

        if isinstance(value, bool):
            value = int(value)

        if isinstance(value, int):
            if self.mode in ("empty", "i64"):
                if INT64_MIN <= value <= INT64_MAX:
                    self._integers.append(value)
                    self.mode = "i64"
                else:
                    self._switch_to_object()
                    self._objects.append(value)
                return

            converted = float(value)
            if math.isfinite(converted) and int(converted) == value:
                self._floats.append(converted)
            else:
                self._switch_to_object()
                self._objects.append(value)
            return

        if isinstance(value, float):
            if self.mode in ("empty", "f64"):
                self._floats.append(value)
                self.mode = "f64"
            else:
                self._convert_integer_series_to_float_or_object(value)
            return

        if isinstance(value, numbers.Real):
            self._switch_to_object()
            self._objects.append(value)
            return

        if isinstance(value, str) and self.parse_numeric_strings:
            parsed = parse_numeric_string(value)
            if parsed is not None:
                self._append_valid(parsed)
                return

        self._switch_to_object()
        self._objects.append(value)

    def _convert_integer_series_to_float_or_object(self, new_float: float) -> None:
        exact_as_float = True
        for integer in self._integers:
            converted = float(integer)
            if int(converted) != integer:
                exact_as_float = False
                break

        if exact_as_float:
            self._floats = array("d", (float(integer) for integer in self._integers))
            self._integers = array("q")
            self.mode = "f64"
            self._floats.append(new_float)
        else:
            self._switch_to_object()
            self._objects.append(new_float)


def prepare_series(
    values: Iterable[Any],
    missing_values: Optional[Sequence[Any]] = None,
    parse_numeric_strings: bool = False,
) -> PreparedSeries:
    builder = SeriesBuilder(
        missing_values=missing_values,
        parse_numeric_strings=parse_numeric_strings,
    )
    builder.add(values)
    return builder.finish()
