"""Fixed-memory streaming autocorrelation ring."""

from __future__ import annotations

import math
from array import array
from collections.abc import Iterable, Sequence

from .kernel import correlation_curve


class StreamingAutocorrelator:
    """Store only the most recent fixed-size window.

    The ring has exactly ``window_size`` double slots and a byte mask.  Its
    memory footprint is independent of the total number of observed samples.
    Correlations are recomputed from the ordered ring when requested; the C
    kernel is used when available and the pure-Python reference otherwise.
    """

    def __init__(
        self,
        window_size: int = 8192,
        max_lag: int = 1024,
        *,
        backend: str = "auto",
    ) -> None:
        if not isinstance(window_size, int) or window_size < 4:
            raise ValueError("window_size must be an integer >= 4")
        if not isinstance(max_lag, int) or max_lag < 1:
            raise ValueError("max_lag must be a positive integer")
        if max_lag >= window_size:
            raise ValueError("max_lag must be smaller than window_size")
        if backend not in ("auto", "python", "native"):
            raise ValueError("backend must be 'auto', 'python', or 'native'")

        self.window_size = window_size
        self.configured_max_lag = max_lag
        self.backend_preference = backend
        self._values = array("d", [0.0]) * window_size
        self._observed = bytearray(window_size)
        self._head = 0
        self._count = 0
        self._valid_in_window = 0

    @property
    def sample_count(self) -> int:
        return self._count

    @property
    def observed_count(self) -> int:
        return self._valid_in_window

    @property
    def window_count(self) -> int:
        return min(self._count, self.window_size)

    @property
    def max_lag(self) -> int:
        return min(self.configured_max_lag, max(1, self._count - 1))

    def state_bytes(self) -> int:
        """Fixed raw storage size, excluding Python object overhead."""

        return self._values.buffer_info()[1] * self._values.itemsize + len(
            self._observed
        )

    def reset(self) -> None:
        self._values = array("d", [0.0]) * self.window_size
        self._observed = bytearray(self.window_size)
        self._head = 0
        self._count = 0
        self._valid_in_window = 0

    def update(self, value: float | None) -> "StreamingAutocorrelator":
        slot = self._head
        if self._count >= self.window_size:
            self._valid_in_window -= int(self._observed[slot])

        if value is None:
            self._observed[slot] = 0
            self._values[slot] = 0.0
        else:
            number = float(value)
            if math.isnan(number):
                self._observed[slot] = 0
                self._values[slot] = 0.0
            elif not math.isfinite(number):
                raise ValueError("non-finite observations must be represented as None")
            else:
                self._values[slot] = number
                self._observed[slot] = 1
                self._valid_in_window += 1

        self._head = (slot + 1) % self.window_size
        self._count += 1
        return self

    def feed(self, values: Iterable[float | None]) -> "StreamingAutocorrelator":
        for value in values:
            self.update(value)
        return self

    def ordered_window(self) -> tuple[array[float], bytearray, int]:
        n = min(self._count, self.window_size)
        start = (self._head - n) % self.window_size
        if n == 0:
            return array("d"), bytearray(), 0
        values = self._values[start:] + self._values[:start]
        observed = self._observed[start:] + self._observed[:start]
        return values, observed, n

    def curve(
        self, max_lag: int | None = None
    ) -> tuple[list[float], list[int], str]:
        values, observed, n = self.ordered_window()
        if n < 2:
            return [], [], "empty"
        lag_limit = self.max_lag if max_lag is None else max_lag
        lag_limit = max(1, min(lag_limit, n - 1))
        return correlation_curve(
            values, observed, lag_limit, backend=self.backend_preference
        )


def normalize_batch(
    values: Sequence[float | None],
) -> tuple[array[float], bytearray]:
    numeric = array("d")
    observed = bytearray()
    for value in values:
        if value is None:
            numeric.append(0.0)
            observed.append(0)
            continue
        number = float(value)
        if math.isnan(number):
            numeric.append(0.0)
            observed.append(0)
        elif not math.isfinite(number):
            raise ValueError("non-finite observations must be represented as None")
        else:
            numeric.append(number)
            observed.append(1)
    return numeric, observed
