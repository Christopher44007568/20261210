use delta_block_codec::{
    decode_i64, decode_u64, encode_block_with_mode, encode_chunked_with_stats_mode, encode_i64,
    encode_i64_blocks, encode_i64_chunked, encode_i64_with_stats, encode_u64, original_count,
    EncodingMode,
};

fn xorshift_i64(state: &mut u64) -> i64 {
    *state ^= *state << 13;
    *state ^= *state >> 7;
    *state ^= *state << 17;
    *state as i64
}

#[test]
fn extreme_values_round_trip_without_wrapping() {
    let values = vec![
        i64::MIN,
        i64::MAX,
        0,
        i64::MIN + 1,
        i64::MAX - 1,
        i64::MAX,
        i64::MIN,
        0,
    ];

    for block_size in [1, 2, 3, 7, 64, 1024, usize::MAX] {
        let encoded = encode_i64_chunked(&values, block_size.min(values.len().max(1))).unwrap();
        let decoded = decode_i64(&encoded).unwrap();
        assert_eq!(decoded, values, "block_size={block_size}");
        assert_eq!(original_count(&encoded).unwrap(), values.len() as u64);
    }

    let one_shot = encode_i64(&values).unwrap();
    assert_eq!(decode_i64(&one_shot).unwrap(), values);
}

#[test]
fn duplicates_repeated_runs_and_rollbacks_are_preserved() {
    let values = vec![
        7,
        7,
        7,
        7, // duplicate run
        8,
        9,
        10, // increases
        2,  // rollback
        2,  // duplicate after rollback
        -100,
        -99,
        -98, // negative-side increases
        -98, // duplicate
        i64::MAX,
        i64::MIN, // maximum signed interval and rollback
        i64::MIN, // duplicate at extreme
    ];

    let encoded = encode_i64(&values).unwrap();
    assert_eq!(decode_i64(&encoded).unwrap(), values);

    let stats = encode_i64_with_stats(&values, values.len()).unwrap().stats;
    assert_eq!(stats.element_count, values.len() as u64);
    assert_eq!(stats.block_count, 1);
    assert_eq!(stats.duplicates, 6);
    assert_eq!(stats.decreases, 3);
    assert_eq!(stats.max_delta_magnitude, u64::MAX);
    assert_eq!(
        original_count(&encode_i64_chunked(&values, 2).unwrap()).unwrap(),
        values.len() as u64
    );
}

#[test]
fn empty_block_and_interleaved_empty_blocks_are_supported() {
    let empty: [i64; 0] = [];
    let encoded_empty = delta_block_codec::encode_i64_block(&empty).unwrap();
    assert_eq!(encoded_empty.len(), delta_block_codec::MIN_FRAME_LEN);
    assert!(decode_i64(&encoded_empty).unwrap().is_empty());
    assert_eq!(original_count(&encoded_empty).unwrap(), 0);

    let blocks: Vec<&[i64]> = vec![&[], &[1], &[], &[2, 3], &[]];
    let encoded = encode_i64_blocks(&blocks).unwrap();
    assert_eq!(original_count(&encoded).unwrap(), 3);
    assert_eq!(decode_i64(&encoded).unwrap(), vec![1, 2, 3]);

    let batch = delta_block_codec::decode_i64_batch(&encoded);
    assert!(batch.is_clean());
    assert_eq!(batch.reports.len(), 5);
    assert_eq!(batch.reports[0].declared_count, Some(0));
    assert_eq!(batch.reports[2].declared_count, Some(0));
    assert_eq!(batch.reports[4].declared_count, Some(0));
    assert_eq!(batch.decoded_count, 3);
}

#[test]
fn arbitrary_chunk_boundaries_concatenate_to_same_sequence() {
    let mut state = 0x1234_5678_9abc_def0u64;
    let values: Vec<i64> = (0..10_000).map(|_| xorshift_i64(&mut state)).collect();

    for chunk_size in [1, 2, 3, 5, 8, 13, 64, 1000, 4096] {
        let chunks: Vec<&[i64]> = values.chunks(chunk_size).collect();
        let encoded = encode_i64_blocks(&chunks).unwrap();
        let decoded = decode_i64(&encoded).unwrap();
        assert_eq!(decoded, values, "chunk_size={chunk_size}");
        assert_eq!(original_count(&encoded).unwrap(), values.len() as u64);

        let batch = delta_block_codec::decode_i64_batch(&encoded);
        assert!(batch.is_clean());
        assert_eq!(batch.values, values);
    }
}

#[test]
fn deterministic_fuzz_many_sequences_and_splits() {
    for seed in 0..300u64 {
        let mut state = seed.wrapping_mul(0x9e37_79b9_7f4a_7c15).wrapping_add(1);
        let length = 1 + (seed as usize % 700);
        let values: Vec<i64> = (0..length).map(|_| xorshift_i64(&mut state)).collect();

        for chunk_size in [1, 2, 7, 31, 128, length] {
            let chunks: Vec<&[i64]> = values.chunks(chunk_size).collect();
            let encoded = encode_i64_blocks(&chunks).unwrap();
            let decoded = decode_i64(&encoded).unwrap();
            assert_eq!(decoded, values, "seed={seed} chunk={chunk_size}");
            assert_eq!(original_count(&encoded).unwrap(), length as u64);
        }
    }
}

#[test]
fn u64_extremes_and_rollbacks_round_trip() {
    let values = vec![0u64, u64::MAX, u64::MAX - 1, 1, 1, 0, u64::MAX];
    let encoded = encode_u64(&values).unwrap();
    assert_eq!(decode_u64(&encoded).unwrap(), values);
    assert_eq!(original_count(&encoded).unwrap(), values.len() as u64);
}

#[test]
fn encode_stats_match_actual_stream_length() {
    let values = vec![10i64, 10, 11, 12, 12, 9, i64::MIN, i64::MAX];
    let encoded = encode_i64_chunked(&values, 3).unwrap();
    let stats = delta_block_codec::encode_i64_with_stats(&values, 3)
        .unwrap()
        .stats;

    assert_eq!(stats.element_count, values.len() as u64);
    assert_eq!(stats.block_count, 3);
    assert_eq!(stats.encoded_bytes, encoded.len() as u64);
    assert_eq!(original_count(&encoded).unwrap(), stats.element_count);
    assert_eq!(
        decode_i64(&encoded).unwrap().len(),
        stats.element_count as usize
    );
}

#[test]
fn explicit_fast_and_varint_modes_are_canonical_and_round_trip() {
    let values = vec![
        0i64,
        1,
        -1,
        127,
        -128,
        32_767,
        -32_768,
        i64::MAX,
        i64::MIN,
        0,
    ];

    for mode in [EncodingMode::Fast, EncodingMode::Varint] {
        let encoded = encode_chunked_with_stats_mode(&values, 3, mode)
            .unwrap()
            .bytes;
        assert_eq!(decode_i64(&encoded).unwrap(), values);
        assert_eq!(original_count(&encoded).unwrap(), values.len() as u64);
    }

    let varint = encode_block_with_mode(&values, EncodingMode::Varint).unwrap();
    assert_eq!(varint[8], 0); // flags: tagged LEB128
    assert_eq!(decode_i64(&varint).unwrap(), values);

    let fast = encode_block_with_mode(&values, EncodingMode::Fast).unwrap();
    assert_eq!(fast[8] & 0x01, 1); // fixed-width payload
    assert_eq!((fast[8] >> 1) & 0x0f, 6); // width code 6 => 9 bytes for 65-bit endpoint span
    assert_eq!(decode_i64(&fast).unwrap(), values);
}
