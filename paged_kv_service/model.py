from __future__ import annotations

from .config import KVConfig
from .vectors import DeterministicRandom, make_matrix, matvec


class DeterministicAttentionModel:
    """A small fixed-weight causal attention model used by the reference service.

    The model is intentionally deterministic and dependency-free.  Its K/V tables
    are ordinary floating-point values, so batch grouping cannot introduce a
    different reduction order: each request is evaluated in logical token order.
    """

    def __init__(self, config: KVConfig) -> None:
        self.config = config
        rng = DeterministicRandom(config.seed ^ 0x9E3779B9)
        dimension = config.kv_dim

        embedding = make_matrix(config.vocab_size, dimension, rng, 0.18)
        q_projection = make_matrix(dimension, dimension, rng, 0.12)
        k_projection = make_matrix(dimension, dimension, rng, 0.12)
        v_projection = make_matrix(dimension, dimension, rng, 0.12)
        output_projection = make_matrix(dimension, dimension, rng, 0.10)
        self.lm_head = make_matrix(config.vocab_size, dimension, rng, 0.10)

        self.token_q = [matvec(q_projection, row) for row in embedding]
        self.token_k = [matvec(k_projection, row) for row in embedding]
        self.token_v = [matvec(v_projection, row) for row in embedding]
        self.output_projection = output_projection
