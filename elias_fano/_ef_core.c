#include <stdint.h>

#ifndef EF_VISIBILITY
#define EF_VISIBILITY __attribute__((visibility("default")))
#endif

#define EF_MASK64 UINT64_C(0xffffffffffffffff)

static inline int ef_bit_at(const uint64_t *words, uint64_t position) {
    return (int)((words[position >> 6] >> (position & 63U)) & UINT64_C(1));
}

static inline uint64_t ef_rank_at(
    const uint64_t *high_words,
    const uint64_t *rank_blocks,
    uint64_t position,
    uint32_t rank_stride
) {
    uint64_t word_index = position >> 6;
    uint64_t bit_index = position & 63U;
    uint64_t stride = rank_stride ? rank_stride : 8U;
    uint64_t block = word_index / stride;
    uint64_t first_word = block * stride;
    uint64_t rank = rank_blocks[block];

    for (uint64_t word = first_word; word < word_index; ++word) {
        rank += (uint64_t)__builtin_popcountll(high_words[word]);
    }
    if (bit_index != 0) {
        uint64_t prefix = high_words[word_index] &
            ((UINT64_C(1) << bit_index) - UINT64_C(1));
        rank += (uint64_t)__builtin_popcountll(prefix);
    }
    return rank;
}

static inline uint64_t ef_low_get(
    const uint64_t *low_words,
    uint32_t low_bits,
    uint64_t index
) {
    uint64_t bit_position = index * (uint64_t)low_bits;
    uint64_t word_index = bit_position >> 6;
    uint64_t shift = bit_position & 63U;
    __uint128_t packed =
        (__uint128_t)low_words[word_index] |
        ((__uint128_t)low_words[word_index + 1] << 64);
    packed >>= shift;
    if (low_bits == 64) {
        return (uint64_t)packed;
    }
    return (uint64_t)packed & ((UINT64_C(1) << low_bits) - UINT64_C(1));
}

static uint64_t ef_run_length_from(
    const uint64_t *high_words,
    uint64_t high_word_count,
    uint64_t position
) {
    uint64_t word_index = position >> 6;
    uint64_t bit_index = position & 63U;
    uint64_t shifted = high_words[word_index] >> bit_index;
    uint64_t inverted = ~shifted;
    unsigned trailing_ones = (inverted == 0)
        ? 64U
        : (unsigned)__builtin_ctzll(inverted);

    uint64_t run = (uint64_t)trailing_ones;
    if (trailing_ones != 64U - bit_index) {
        return run;
    }

    ++word_index;
    while (word_index < high_word_count &&
           high_words[word_index] == EF_MASK64) {
        run += 64U;
        ++word_index;
    }
    if (word_index < high_word_count) {
        run += (uint64_t)__builtin_ctzll(~high_words[word_index]);
    }
    return run;
}

EF_VISIBILITY int efano_contains(
    uint64_t count,
    uint32_t low_bits,
    uint32_t rank_stride,
    uint64_t high_bit_length,
    uint64_t maximum_value,
    const uint64_t *low_words,
    const uint64_t *high_words,
    const uint64_t *rank_blocks,
    uint64_t query
) {
    if (count == 0 || query > maximum_value) {
        return 0;
    }

    uint64_t high_query = (low_bits == 64) ? 0 : (query >> low_bits);
    uint64_t low_mask = (low_bits == 64)
        ? EF_MASK64
        : ((UINT64_C(1) << low_bits) - UINT64_C(1));
    uint64_t wanted_low = query & low_mask;

    uint64_t left = 0;
    uint64_t right = high_bit_length;
    while (left < right) {
        uint64_t middle = left + ((right - left) >> 1);
        uint64_t current_high = middle - ef_rank_at(
            high_words, rank_blocks, middle, rank_stride
        );
        if (current_high >= high_query) {
            right = middle;
        } else {
            left = middle + 1;
        }
    }

    uint64_t position = left;
    if (position >= high_bit_length || !ef_bit_at(high_words, position)) {
        return 0;
    }

    uint64_t group_start = ef_rank_at(
        high_words, rank_blocks, position, rank_stride
    );
    uint64_t group_run = ef_run_length_from(
        high_words,
        (high_bit_length + 63U) / 64U,
        position
    );
    uint64_t group_end = group_start + group_run;

    if (low_bits == 0) {
        return 1;
    }

    uint64_t low_left = group_start;
    uint64_t low_right = group_end;
    while (low_left < low_right) {
        uint64_t middle = low_left + ((low_right - low_left) >> 1);
        uint64_t stored_low = ef_low_get(low_words, low_bits, middle);
        if (stored_low < wanted_low) {
            low_left = middle + 1;
        } else {
            low_right = middle;
        }
    }

    return low_left < group_end &&
           ef_low_get(low_words, low_bits, low_left) == wanted_low;
}
