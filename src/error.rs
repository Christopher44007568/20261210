use std::fmt;

/// Errors returned by strict decoding and frame validation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CodecError {
    TruncatedHeader {
        offset: usize,
        needed: usize,
        available: usize,
    },
    TruncatedVarint {
        offset: usize,
    },
    BadMagic {
        offset: usize,
        found: [u8; 4],
    },
    InvalidFrameLength {
        offset: usize,
        length: u32,
    },
    FrameBeyondInput {
        offset: usize,
        end: usize,
        input_len: usize,
    },
    FrameTooLarge {
        offset: usize,
        frame_len: usize,
    },
    UnsupportedFlags {
        offset: usize,
        flags: u8,
    },
    UnsupportedKind {
        offset: usize,
        kind: u8,
    },
    CountPayloadMismatch {
        offset: usize,
        count: u64,
        payload_len: usize,
    },
    PayloadNotConsumed {
        offset: usize,
        leftover: usize,
    },
    ChecksumMismatch {
        offset: usize,
        expected: u32,
        actual: u32,
    },
    InvalidVarint {
        offset: usize,
        reason: &'static str,
    },
    ValueOutOfRange {
        block: usize,
        index: usize,
    },
    Allocation {
        count: u64,
    },
    InvalidBlockSize {
        block_size: usize,
    },
    Overflow {
        what: &'static str,
    },
    MissingMagic {
        offset: usize,
    },
    GarbageBetweenBlocks {
        offset: usize,
        length: usize,
    },
}

impl fmt::Display for CodecError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::TruncatedHeader { offset, needed, available } => write!(
                f,
                "truncated frame header at byte {offset}: need {needed} bytes, have {available}"
            ),
            Self::TruncatedVarint { offset } => {
                write!(f, "truncated varint at byte {offset}")
            }
            Self::BadMagic { offset, found } => write!(
                f,
                "bad frame magic at byte {offset}: found {found:?}"
            ),
            Self::InvalidFrameLength { offset, length } => {
                write!(f, "invalid frame length {length} at byte {offset}")
            }
            Self::FrameBeyondInput { offset, end, input_len } => write!(
                f,
                "frame at byte {offset} ends at {end}, beyond input length {input_len}"
            ),
            Self::FrameTooLarge { offset, frame_len } => {
                write!(f, "frame at byte {offset} is too large: {frame_len} bytes")
            }
            Self::UnsupportedFlags { offset, flags } => {
                write!(f, "unsupported frame flags {flags:#04x} at byte {offset}")
            }
            Self::UnsupportedKind { offset, kind } => {
                write!(f, "unsupported value kind {kind} at byte {offset}")
            }
            Self::CountPayloadMismatch { offset, count, payload_len } => write!(
                f,
                "frame at byte {offset} declares {count} values but payload has {payload_len} bytes"
            ),
            Self::PayloadNotConsumed { offset, leftover } => write!(
                f,
                "{leftover} payload byte(s) remain after decoding at byte {offset}"
            ),
            Self::ChecksumMismatch { offset, expected, actual } => write!(
                f,
                "checksum mismatch at frame byte {offset}: expected {expected:08x}, actual {actual:08x}"
            ),
            Self::InvalidVarint { offset, reason } => {
                write!(f, "invalid varint at byte {offset}: {reason}")
            }
            Self::ValueOutOfRange { block, index } => write!(
                f,
                "decoded value out of range in block {block}, element {index}"
            ),
            Self::Allocation { count } => {
                write!(f, "failed to reserve output for {count} values")
            }
            Self::InvalidBlockSize { block_size } => {
                write!(f, "block size must be non-zero, got {block_size}")
            }
            Self::Overflow { what } => write!(f, "arithmetic overflow while computing {what}"),
            Self::MissingMagic { offset } => {
                write!(f, "no frame magic found at or after byte {offset}")
            }
            Self::GarbageBetweenBlocks { offset, length } => write!(
                f,
                "{length} unexpected byte(s) between blocks at byte {offset}"
            ),
        }
    }
}

impl std::error::Error for CodecError {}
