"""stochround — deterministic stochastic-rounding updater for low-precision parameters.

The package implements a complete, dependency-free (Python standard library)
low-precision training updater with:

* stochastic rounding (SR) and a truncation reference scheme;
* sum-then-divide gradient accumulation;
* coordinate-addressed sharded updates (topology/order independent);
* fixed-seed counter PRNGs (bitwise reproducible reruns);
* atomic checkpoint / power-loss recovery (mid-accumulation safe);
* a float64 high-precision reference and acceptance/benchmark gates.

An optional self-contained C kernel (loaded via ``ctypes``) accelerates the
SR hot path; every numeric result is cross-checked against the pure-Python
reference kernel.
"""

from .format import LPFormat, bits_to_f64, f64_to_bits
from .prng import counter_word, splitmix64
from .updater import SRUpdater
from .baselines import TruncationUpdater, HighPrecisionUpdater
from .accumulation import GradientAccumulator
from .sharding import ShardPlan, ShardedSRUpdater
from .checkpoint import (
    CheckpointError,
    load_checkpoint,
    load_sharded_checkpoint,
    save_checkpoint,
    save_sharded_checkpoint,
)
from .workload import TinyMLP, generate_dataset
from .bias import long_run_bias_audit, truncation_bias_audit

__version__ = "1.0.0"

__all__ = [
    "LPFormat",
    "bits_to_f64",
    "f64_to_bits",
    "counter_word",
    "splitmix64",
    "SRUpdater",
    "TruncationUpdater",
    "HighPrecisionUpdater",
    "GradientAccumulator",
    "ShardPlan",
    "ShardedSRUpdater",
    "CheckpointError",
    "save_checkpoint",
    "load_checkpoint",
    "save_sharded_checkpoint",
    "load_sharded_checkpoint",
    "TinyMLP",
    "generate_dataset",
    "long_run_bias_audit",
    "truncation_bias_audit",
    "__version__",
]
