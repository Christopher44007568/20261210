"""Exact, boundary-safe packed short-sequence training modules.

The package replaces a padded ``(batch, max_length, hidden)`` batch with a
compact token stream while preserving:

* per-sample reset position ids;
* block-diagonal segment attention (no cross-sample keys/queries);
* token-wise normalization over the hidden dimension only;
* exact token-count loss normalization and per-sample gradient mapping.
"""

from .layout import (
    GroupPlan,
    PackedBatch,
    PackedLayout,
    pack_padded,
    unpack_packed,
)
from .loss import (
    PackedTokenLoss,
    packed_cross_entropy,
    per_sample_token_losses,
    valid_label_count,
)
from .modules import (
    PackedSequenceModule,
    PaddedSequenceModule,
    PackedTransformerBlock,
    PaddedTransformerBlock,
)

__version__ = "1.0.0"

__all__ = [
    "GroupPlan",
    "PackedBatch",
    "PackedLayout",
    "pack_padded",
    "unpack_packed",
    "PackedTokenLoss",
    "packed_cross_entropy",
    "per_sample_token_losses",
    "valid_label_count",
    "PackedSequenceModule",
    "PaddedSequenceModule",
    "PackedTransformerBlock",
    "PaddedTransformerBlock",
]
