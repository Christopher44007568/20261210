use delta_block_codec::{decode_i64, decode_i64_batch, encode_i64_chunked};

fn next_u64(state: &mut u64) -> u64 {
    *state ^= *state << 13;
    *state ^= *state >> 7;
    *state ^= *state << 17;
    *state
}

#[test]
fn arbitrary_bytes_never_panic_and_reports_are_consistent() {
    let mut state = 0x517c_c1b7_2722_0a95u64;

    for _ in 0..5_000 {
        let length = (next_u64(&mut state) % 257) as usize;
        let bytes: Vec<u8> = (0..length).map(|_| next_u64(&mut state) as u8).collect();

        let strict = decode_i64(&bytes);
        let batch = decode_i64_batch(&bytes);

        assert_eq!(batch.values.len(), batch.decoded_count);
        if let Ok(strict_values) = strict {
            assert!(batch.is_clean());
            assert_eq!(batch.values, strict_values);
        }
    }
}

#[test]
fn truncated_and_mutated_valid_streams_remain_contained() {
    let mut state = 0x243f_6a88_85a3_08d3u64;
    let values: Vec<i64> = (0..2_000).map(|_| next_u64(&mut state) as i64).collect();
    let encoded = encode_i64_chunked(&values, 127).unwrap();

    for case in 0..2_000 {
        let mut damaged = encoded.clone();
        match case % 4 {
            0 => {
                let truncate = (next_u64(&mut state) as usize) % damaged.len().max(1);
                damaged.truncate(truncate);
            }
            1 => {
                let position = (next_u64(&mut state) as usize) % damaged.len();
                damaged[position] ^= (next_u64(&mut state) as u8) | 1;
            }
            2 => {
                let remove = (next_u64(&mut state) as usize) % 64;
                let start = (next_u64(&mut state) as usize) % damaged.len();
                let end = (start + remove).min(damaged.len());
                if end > start {
                    damaged.drain(start..end);
                }
            }
            _ => {
                let insert_at = (next_u64(&mut state) as usize) % damaged.len();
                damaged.insert(insert_at, next_u64(&mut state) as u8);
            }
        }

        let strict = decode_i64(&damaged);
        let batch = decode_i64_batch(&damaged);
        assert_eq!(batch.values.len(), batch.decoded_count);
        if let Ok(_strict_values) = strict {
            assert!(batch.is_clean());
            assert_eq!(batch.values, values);
        }
    }
}
