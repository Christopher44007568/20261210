"""editbatch: fast exact batch edit-distance scoring for Python.

The C++ core (``src/edit_batch.cpp``) is loaded through ctypes; see
:mod:`editbatch.api` for the stable public API and ``README.md`` for the
semantics, tie rules and performance/memory guarantees.
"""

from .api import (
    EditBatchError,
    ScoreResult,
    batch_edit_distance,
    batch_levenshtein,
    batch_score,
    batch_score_end,
    batch_score_vectors,
    batch_substring_score,
    edit_distance,
    levenshtein,
    native_version,
    score_pair,
    score_with_end,
    substring_score_pair,
)

__version__ = "1.0.0"

__all__ = [
    "ScoreResult",
    "EditBatchError",
    "batch_score",
    "batch_score_vectors",
    "batch_score_end",
    "score_pair",
    "score_with_end",
    "batch_substring_score",
    "substring_score_pair",
    "batch_levenshtein",
    "batch_edit_distance",
    "levenshtein",
    "edit_distance",
    "native_version",
    "__version__",
]
