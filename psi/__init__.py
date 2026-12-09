"""psi — deterministic Population Stability Index (PSI) component.

Zero third-party dependencies; Python >= 3.10 standard library only.

Core entry points
-----------------
* :class:`PSI` — multi-feature streaming monitor with fixed/dynamic bins,
  multi-batch merging and per-feature reports.
* :class:`PSITracker` — single-feature streaming accumulator.
* :class:`BinScheme` — fixed / equal-width / quantile bin partition with
  explicit boundary ownership and validation.
* :class:`BinHistogram` — fixed-length K-count state with exact merging.
* :func:`psi_score` / :func:`psi_detail` / :func:`evaluate` — one-shot API.
* :mod:`psi.reference` — independent whole-batch oracle used by acceptance.

The component never merges empty bins, drops tail samples or alters the
count denominator to reach a stability threshold.  Batch order and batch
splitting cannot change counts, proportions or PSI because all state is
fixed-length integer counters merged by addition.
"""

from .bins import (
    STRATEGY_FIXED,
    STRATEGY_QUANTILE,
    STRATEGY_WIDTH,
    BinScheme,
    BinSchemeError,
    equal_width_cuts,
    quantile_cuts,
)
from .core import bin_status, classify_level, psi_terms, raw_proportions
from .histogram import BinHistogram
from .inputs import as_columns, normalize_value
from .model import (
    AGG_MAX,
    AGG_MEAN,
    AGG_RMS,
    BIN_BASE_EMPTY,
    BIN_BOTH_EMPTY,
    BIN_CURRENT_EMPTY,
    BIN_POPULATED,
    BIN_STRUCTURAL_EMPTY,
    LEVEL_NON_FINITE,
    LEVEL_STABLE,
    LEVEL_UNSTABLE,
    LEVEL_WATCH,
    ZERO_EPSILON,
    ZERO_SMOOTH,
    ZERO_STRICT,
    BinReport,
    FeaturePSI,
    PSIReport,
)
from .reference import (
    ReferenceFeature,
    brute_force_counts,
    brute_force_bin_index,
    decimal_psi,
    whole_batch_feature,
    whole_batch_report,
)
from .tracker import (
    DEFAULT_N_BINS,
    PSI,
    PSITracker,
    evaluate,
    make_scheme,
    psi_detail,
    psi_score,
)

__version__ = "1.0.0"

# Descriptive aliases for callers that prefer the full concept name.
PopulationStabilityIndex = PSI
PopulationStabilityTracker = PSITracker
PsiEstimator = PSI
PsiMonitor = PSI
PSIAccumulator = PSITracker
PSICalculator = PSI
PSIComponent = PSI
StabilityIndex = PSI
compute_psi = psi_score
compute_psi_detail = psi_detail
build_psi_report = evaluate
calculate_psi = psi_score
psi_calculate = psi_score

__all__ = [
    "__version__",
    # Main API
    "PSI",
    "PSITracker",
    "BinScheme",
    "BinHistogram",
    "BinSchemeError",
    "PSIReport",
    "FeaturePSI",
    "BinReport",
    "psi_score",
    "psi_detail",
    "evaluate",
    "make_scheme",
    "as_columns",
    "normalize_value",
    # Bin construction
    "quantile_cuts",
    "equal_width_cuts",
    "STRATEGY_FIXED",
    "STRATEGY_QUANTILE",
    "STRATEGY_WIDTH",
    # Math / status
    "psi_terms",
    "raw_proportions",
    "bin_status",
    "classify_level",
    "ZERO_EPSILON",
    "ZERO_STRICT",
    "ZERO_SMOOTH",
    "AGG_MEAN",
    "AGG_MAX",
    "AGG_RMS",
    "BIN_POPULATED",
    "BIN_BASE_EMPTY",
    "BIN_CURRENT_EMPTY",
    "BIN_BOTH_EMPTY",
    "BIN_STRUCTURAL_EMPTY",
    "LEVEL_STABLE",
    "LEVEL_WATCH",
    "LEVEL_UNSTABLE",
    "LEVEL_NON_FINITE",
    "DEFAULT_N_BINS",
    # Reference oracle
    "ReferenceFeature",
    "brute_force_counts",
    "brute_force_bin_index",
    "decimal_psi",
    "whole_batch_feature",
    "whole_batch_report",
    # Aliases
    "PopulationStabilityIndex",
    "PopulationStabilityTracker",
    "PsiEstimator",
    "PsiMonitor",
    "PSIAccumulator",
    "PSICalculator",
    "PSIComponent",
    "StabilityIndex",
    "compute_psi",
    "compute_psi_detail",
    "build_psi_report",
    "calculate_psi",
    "psi_calculate",
]
