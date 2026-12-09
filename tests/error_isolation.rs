use delta_block_codec::{decode_i64, decode_i64_batch, encode_i64_blocks, BlockStatus, CodecError};

fn blocks() -> Vec<Vec<i64>> {
    vec![
        vec![1, 2, 3],
        vec![i64::MIN, 0, i64::MAX, -1, 5],
        vec![100, 200, 300],
    ]
}

fn encoded_blocks() -> (Vec<u8>, Vec<Vec<u8>>, Vec<usize>) {
    let blocks = blocks();
    let encoded: Vec<Vec<u8>> = blocks
        .iter()
        .map(|block| delta_block_codec::encode_i64_block(block).unwrap())
        .collect();
    let offsets: Vec<usize> = encoded
        .iter()
        .scan(0usize, |offset, frame| {
            let current = *offset;
            *offset += frame.len();
            Some(current)
        })
        .collect();
    let mut stream = Vec::new();
    for frame in &encoded {
        stream.extend_from_slice(frame);
    }
    (stream, encoded, offsets)
}

#[test]
fn corrupted_middle_checksum_does_not_pollute_later_block() {
    let (mut stream, frames, offsets) = encoded_blocks();
    let middle_offset = offsets[1];
    let corruption_at = middle_offset + 27; // inside payload, after fixed header
    stream[corruption_at] ^= 0xff;

    let batch = decode_i64_batch(&stream);
    assert_eq!(batch.failures.len(), 1);
    assert!(matches!(
        batch.failures[0].error,
        CodecError::ChecksumMismatch { .. }
    ));
    assert_eq!(batch.reports.len(), 3);
    assert_eq!(batch.reports[0].status, BlockStatus::Decoded);
    assert_eq!(batch.reports[1].status, BlockStatus::ChecksumFailed);
    assert_eq!(batch.reports[2].status, BlockStatus::Decoded);
    assert_eq!(batch.values, vec![1, 2, 3, 100, 200, 300]);
    assert_eq!(batch.decoded_count, 6);
    assert_eq!(batch.declared_count, 11);

    let strict_error = decode_i64(&stream).unwrap_err();
    assert!(matches!(strict_error, CodecError::ChecksumMismatch { .. }));

    // The uncorrupted concatenation still decodes item-by-item.
    let clean: Vec<u8> = frames.concat();
    assert_eq!(
        decode_i64(&clean).unwrap(),
        [
            blocks()[0].as_slice(),
            blocks()[1].as_slice(),
            blocks()[2].as_slice()
        ]
        .concat()
    );
}

#[test]
fn truncated_middle_block_resynchronizes_to_next_magic() {
    let (stream, frames, offsets) = encoded_blocks();
    let first_len = frames[0].len();
    let middle_full = &frames[1];
    let third = &frames[2];
    let middle_offset = offsets[1];
    assert_eq!(middle_offset, first_len);

    let mut damaged = Vec::new();
    damaged.extend_from_slice(&stream[..first_len]);
    damaged.extend_from_slice(&middle_full[..25]); // cut before complete header
    damaged.extend_from_slice(third);

    let batch = decode_i64_batch(&damaged);
    assert_eq!(batch.failures.len(), 1);
    assert_eq!(batch.reports[0].status, BlockStatus::Decoded);
    assert_eq!(batch.reports[2].status, BlockStatus::Decoded);
    assert_eq!(batch.values, vec![1, 2, 3, 100, 200, 300]);
    assert_eq!(batch.decoded_count, 6);
}

#[test]
fn garbage_between_blocks_is_skipped_and_following_block_decodes() {
    let blocks = blocks();
    let first = delta_block_codec::encode_i64_block(&blocks[0]).unwrap();
    let second = delta_block_codec::encode_i64_block(&blocks[1]).unwrap();
    let third = delta_block_codec::encode_i64_block(&blocks[2]).unwrap();

    let mut stream = first.clone();
    stream.extend_from_slice(b"NOT_A_FRAME_MAGIC");
    stream.extend_from_slice(&second);
    stream.extend_from_slice(&third);

    let batch = decode_i64_batch(&stream);
    assert_eq!(batch.failures.len(), 1);
    assert!(matches!(
        batch.failures[0].error,
        CodecError::GarbageBetweenBlocks { .. }
    ));
    assert_eq!(
        batch.values,
        [
            blocks[0].as_slice(),
            blocks[1].as_slice(),
            blocks[2].as_slice()
        ]
        .concat()
    );
    assert_eq!(batch.reports.len(), 3);
}

#[test]
fn corrupted_last_block_preserves_previous_valid_values() {
    let (mut stream, _, _) = encoded_blocks();
    let last_offset = stream.len() - 12;
    stream[last_offset] ^= 0x5a;

    let batch = decode_i64_batch(&stream);
    assert_eq!(batch.failures.len(), 1);
    assert_eq!(batch.values, vec![1, 2, 3, i64::MIN, 0, i64::MAX, -1, 5]);
    assert_eq!(
        batch.reports.last().unwrap().status,
        BlockStatus::ChecksumFailed
    );
}

#[test]
fn explicit_batch_api_reports_block_indices_and_offsets() {
    let blocks = blocks();
    let stream = encode_i64_blocks(&blocks.iter().map(Vec::as_slice).collect::<Vec<_>>()).unwrap();
    let batch = decode_i64_batch(&stream);

    assert!(batch.is_clean());
    assert_eq!(
        batch
            .reports
            .iter()
            .map(|report| report.index)
            .collect::<Vec<_>>(),
        vec![0, 1, 2]
    );
    assert!(batch.reports[0].offset < batch.reports[1].offset);
    assert!(batch.reports[1].offset < batch.reports[2].offset);
    assert_eq!(batch.declared_count, 11);
    assert_eq!(batch.decoded_count, 11);
    assert_eq!(batch.into_values_or_errors().unwrap().len(), 11);
}
