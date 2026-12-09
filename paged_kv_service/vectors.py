from __future__ import annotations

from typing import List, Sequence


class DeterministicRandom:
    def __init__(self, seed: int) -> None:
        self.state = int(seed) & 0xFFFFFFFF

    def random(self) -> float:
        self.state = (1664525 * self.state + 1013904223) & 0xFFFFFFFF
        return self.state / 4294967296.0


def make_matrix(rows: int, cols: int, rng: DeterministicRandom, scale: float) -> List[List[float]]:
    return [
        [(rng.random() * 2.0 - 1.0) * scale for _ in range(cols)]
        for _ in range(rows)
    ]


def matvec(matrix: Sequence[Sequence[float]], vector: Sequence[float]) -> List[float]:
    result: List[float] = []
    for row in matrix:
        total = 0.0
        for weight, value in zip(row, vector):
            total += weight * value
        result.append(total)
    return result


def argmax(values: Sequence[float]) -> int:
    best_index = 0
    best_value = values[0]
    for index in range(1, len(values)):
        if values[index] > best_value:
            best_value = values[index]
            best_index = index
    return best_index
