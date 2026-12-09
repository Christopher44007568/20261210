from __future__ import annotations

from collections import Counter
from typing import Iterable, Mapping


def exact_frequencies(keys: Iterable[object]) -> Counter:
    return Counter(keys)


def maximum_candidate_error(candidate_counts: Mapping[object, int], exact: Counter) -> int:
    errors = [abs(int(count) - int(exact[key])) for key, count in candidate_counts.items()]
    return max(errors, default=0)


def missing_threshold_keys(candidate_keys: Iterable[object], exact: Counter,
                          threshold: int) -> list[object]:
    retained = set(candidate_keys)
    return sorted((key for key, frequency in exact.items() if frequency >= threshold
                   and key not in retained), key=repr)
