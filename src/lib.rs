//! # base64-batch
//!
//! A zero-dependency, strict Base64 batch codec.
//!
//! The library provides canonical standard and URL-safe encoders, a fully
//! validating decoder with deterministic global error offsets, and a
//! chunk-sized state machine whose results are identical for any block size.
//!
//! The hot bulk paths allocate exactly one contiguous output buffer.  No
//! illegal alphabet byte is skipped, and the final partial quantum receives
//! explicit padding and unused-bit checks.

pub mod alphabet;
pub mod decode;
pub mod encode;
pub mod error;
pub mod ffi;
pub mod stream;

pub use alphabet::{Alphabet, DecodeOptions, PaddingPolicy, TailPolicy};
pub use decode::{decode, decode_into, decode_url, decode_with_options, decoded_capacity};
pub use encode::{
    encode, encode_into, encode_url, encode_with_options, encoded_len, EncodeOptions,
};
pub use error::{DecodeError, ErrorKind, Result};
pub use stream::{decode_chunked, decode_chunked_default, ChunkDecoder};

/// Throughput gate used by the acceptance and benchmark binaries.
pub const THROUGHPUT_GATE_BYTES_PER_SECOND: u64 = 2_500_000_000;

/// Structural extra-memory gate as a fraction of input plus output bytes.
pub const EXTRA_MEMORY_RATIO_LIMIT: f64 = 0.02;
