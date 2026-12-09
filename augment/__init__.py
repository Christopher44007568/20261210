"""Multi-worker image augmentation with detection-box geometric alignment.

Modules:

- augment.rng         deterministic per-sample random semantics
- augment.memory      explicit temporary-memory accounting
- augment.boxes       box geometry helpers
- augment.transforms  crop / flip / scale / pad pipeline
- augment.dataset     synthetic detection dataset
- augment.pipeline    single-process reference and worker pool
"""

from .rng import sample_rng
from .memory import MemoryAccountant
from .dataset import Sample, SyntheticDetectionDataset
from .transforms import AugmentConfig, AugmentPipeline
from .pipeline import run_reference, MultiWorkerPipeline

__all__ = [
    "sample_rng",
    "MemoryAccountant",
    "Sample",
    "SyntheticDetectionDataset",
    "AugmentConfig",
    "AugmentPipeline",
    "run_reference",
    "MultiWorkerPipeline",
]
