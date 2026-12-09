from __future__ import annotations

import math
from typing import Sequence

from .config import KVConfig
from .model import DeterministicAttentionModel
from .pages import KVPage
from .vectors import matvec


def compute_logits(
    config: KVConfig,
    model: DeterministicAttentionModel,
    query_token: int,
    pages: Sequence[KVPage],
) -> list[float]:
    dimension = config.kv_dim
    head_dimension = config.head_dim
    head_count = config.kv_heads
    query = model.token_q[query_token]
    context = [0.0] * dimension
    attention_scale = 1.0 / math.sqrt(head_dimension)

    for head in range(head_count):
        query_offset = head * head_dimension
        query_head = query[query_offset : query_offset + head_dimension]
        scores: list[float] = []
        maximum_score = -math.inf

        for page in pages:
            for local_position in range(page.valid_tokens):
                key_offset = (local_position * head_count + head) * head_dimension
                score = 0.0
                for dimension_index in range(head_dimension):
                    score += (
                        query_head[dimension_index]
                        * page.k[key_offset + dimension_index]
                    )
                score *= attention_scale
                scores.append(score)
                if score > maximum_score:
                    maximum_score = score

        exponentials = [math.exp(score - maximum_score) for score in scores]
        denominator = sum(exponentials)
        score_index = 0

        for page in pages:
            for local_position in range(page.valid_tokens):
                weight = exponentials[score_index] / denominator
                score_index += 1
                value_offset = (local_position * head_count + head) * head_dimension
                for dimension_index in range(head_dimension):
                    context[query_offset + dimension_index] += (
                        weight * page.v[value_offset + dimension_index]
                    )

    hidden = matvec(model.output_projection, context)
    return matvec(model.lm_head, hidden)
