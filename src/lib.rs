//! # delta-block-codec
//!
//! A dependency-free Rust component for exact integer delta encoding and
//! batch decoding of concatenated, checksummed blocks.
//!
//! The wire format is a sequence of self-contained frames. Every frame stores
//! its own first value as an anchor, a declared element count, signed
//! magnitude deltas, and a CRC-32 trailer. This supports large intervals,
//! repeated values, decreasing/rollback values, empty blocks, arbitrary block
//! boundaries, and recovery from corrupted blocks without state leakage.
//!
//! ```
//! use delta_block_codec::{decode_i64, encode_i64};
//!
//! let values = vec![i64::MIN, 0, i64::MAX, i64::MAX, -1, 0];
//! let encoded = encode_i64(&values).unwrap();
//! let decoded = decode_i64(&encoded).unwrap();
//! assert_eq!(decoded, values);
//! ```

mod batch;
mod codec;
mod crc;
mod decode;
mod encode;
mod error;
mod format;
mod varint;

pub use batch::{decode_batch, BatchDecode, BlockFailure, BlockReport, BlockStatus};
pub use codec::{DeltaInfo, DeltaStats, IntegerCodec};
pub use decode::{decode, original_count};
pub use encode::{
    encode, encode_block, encode_block_with_mode, encode_blocks, encode_chunked,
    encode_chunked_with_stats, encode_chunked_with_stats_mode, EncodeStats, Encoded, EncodingMode,
    DEFAULT_BLOCK_ELEMENTS,
};
pub use error::CodecError;
pub use format::{
    FrameHeader, PayloadEncoding, ValueKind, CRC_LEN, HEADER_LEN, MAGIC, MIN_FRAME_LEN,
};

/// Encode an `i64` sequence into default-sized independent blocks.
pub fn encode_i64(values: &[i64]) -> Result<Vec<u8>, CodecError> {
    encode::<i64>(values)
}

/// Encode one `i64` block, including an empty block.
pub fn encode_i64_block(values: &[i64]) -> Result<Vec<u8>, CodecError> {
    encode_block::<i64>(values)
}

/// Encode explicitly supplied `i64` chunks as concatenated frames.
pub fn encode_i64_blocks(blocks: &[&[i64]]) -> Result<Vec<u8>, CodecError> {
    encode_blocks::<i64>(blocks)
}

/// Encode an `i64` sequence with a caller-selected block size.
pub fn encode_i64_chunked(values: &[i64], block_size: usize) -> Result<Vec<u8>, CodecError> {
    encode_chunked::<i64>(values, block_size)
}

/// Encode an `i64` sequence and return aggregate statistics.
pub fn encode_i64_with_stats(
    values: &[i64],
    block_size: usize,
) -> Result<Encoded<i64>, CodecError> {
    encode_chunked_with_stats::<i64>(values, block_size)
}

/// Strictly decode a complete `i64` stream.
pub fn decode_i64(bytes: &[u8]) -> Result<Vec<i64>, CodecError> {
    decode::<i64>(bytes)
}

/// Fault-isolated batch decode for an `i64` stream.
pub fn decode_i64_batch(bytes: &[u8]) -> BatchDecode<i64> {
    decode_batch::<i64>(bytes)
}

/// Encode a `u64` sequence into default-sized independent blocks.
pub fn encode_u64(values: &[u64]) -> Result<Vec<u8>, CodecError> {
    encode::<u64>(values)
}

/// Encode one `u64` block, including an empty block.
pub fn encode_u64_block(values: &[u64]) -> Result<Vec<u8>, CodecError> {
    encode_block::<u64>(values)
}

/// Encode explicitly supplied `u64` chunks as concatenated frames.
pub fn encode_u64_blocks(blocks: &[&[u64]]) -> Result<Vec<u8>, CodecError> {
    encode_blocks::<u64>(blocks)
}

/// Encode a `u64` sequence with a caller-selected block size.
pub fn encode_u64_chunked(values: &[u64], block_size: usize) -> Result<Vec<u8>, CodecError> {
    encode_chunked::<u64>(values, block_size)
}

/// Strictly decode a complete `u64` stream.
pub fn decode_u64(bytes: &[u8]) -> Result<Vec<u64>, CodecError> {
    decode::<u64>(bytes)
}

/// Fault-isolated batch decode for a `u64` stream.
pub fn decode_u64_batch(bytes: &[u8]) -> BatchDecode<u64> {
    decode_batch::<u64>(bytes)
}
