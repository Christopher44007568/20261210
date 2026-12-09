"""Pure-Python incremental rank engine (reference / fallback implementation).

Maintains one sorted run per ingested block and merge-combines runs at
finalize time, so results are identical to sorting the full pooled sample
once while avoiding repeated full sorts of accumulated data.
"""
import math


class _Run:
    __slots__ = ("cells",)

    def __init__(self, cells):
        self.cells = cells  # list of (value, group) sorted by value


def _is_missing(x):
    return x is None or (isinstance(x, float) and math.isnan(x))


def _merge(a, b):
    out = []
    i = j = 0
    na, nb = len(a), len(b)
    while i < na and j < nb:
        if a[i][0] <= b[j][0]:
            out.append(a[i]); i += 1
        else:
            out.append(b[j]); j += 1
    out.extend(a[i:])
    out.extend(b[j:])
    return out


class PythonRankEngine:
    name = "python"

    def __init__(self):
        self.runs = []
        self.n_total = 0
        self.n_missing = 0

    def add_block(self, x, y):
        cells = []
        n_seen = 0
        for v in x:
            n_seen += 1
            if not _is_missing(v):
                cells.append((float(v), 1))
        for v in y:
            n_seen += 1
            if not _is_missing(v):
                cells.append((float(v), 0))
        self.n_missing += n_seen - len(cells)
        if cells:
            cells.sort(key=lambda c: c[0])
            self.runs.append(_Run(cells))
            self.n_total += len(cells)

    def finalize(self):
        if not self.runs:
            from .api import RankTestError
            raise RankTestError("no non-missing observations were supplied")
        runs = self.runs
        while len(runs) > 1:
            merged = []
            for i in range(0, len(runs) - 1, 2):
                merged.append(_Run(_merge(runs[i].cells, runs[i + 1].cells)))
            if len(runs) % 2:
                merged.append(runs[-1])
            runs = merged
        self.runs = runs

    def stats(self):
        if len(self.runs) != 1:
            raise RuntimeError("finalize() must be called before stats()")
        d = self.runs[0].cells
        n = len(d)
        n1 = n0 = 0
        r1 = 0.0
        tie = 0.0
        i = 0
        while i < n:
            j = i + 1
            while j < n and d[j][0] == d[i][0]:
                j += 1
            t = j - i
            avg_rank = (i + 1 + j) / 2.0
            g1 = 0
            for k in range(i, j):
                if d[k][1] == 1:
                    g1 += 1
                    r1 += avg_rank
            n1 += g1
            n0 += t - g1
            if t > 1:
                tie += t * t * t - t
            i = j
        return {"n1": n1, "n0": n0, "rank_sum_x": r1, "tie_term": tie,
                "vmin": d[0][0], "vmax": d[-1][0]}

    def group_values(self, group):
        d = self.runs[0].cells
        return [v for v, g in d if g == group]

    def count_diff_le(self, x_sorted, y_sorted, delta):
        import bisect
        ny = len(y_sorted)
        total = 0
        for xv in x_sorted:
            total += ny - bisect.bisect_left(y_sorted, xv - delta)
        return total
