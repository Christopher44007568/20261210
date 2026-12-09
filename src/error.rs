use std::fmt;

/// Stable machine-readable failure category.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrorKind {
    /// A byte outside the selected Base64 alphabet (including whitespace).
    InvalidCharacter,
    /// Padding occurs in a position or combination forbidden by RFC 4648.
    InvalidPadding,
    /// A partial final quantum has no required `=` padding.
    MissingPadding,
    /// Data or padding follows a completed terminal padding quantum.
    UnexpectedDataAfterPadding,
    /// A final one-character remainder cannot form a Base64 quantum.
    TruncatedQuantum,
    /// Unused low bits in a partial final quantum are nonzero.
    InvalidTrailingBits,
    /// The caller-provided output buffer is too small.
    OutputTooSmall,
    /// A C ABI argument is null or invalid.
    InvalidArgument,
}

impl ErrorKind {
    pub const fn as_code(self) -> i32 {
        match self {
            Self::InvalidCharacter => 1,
            Self::InvalidPadding => 2,
            Self::MissingPadding => 3,
            Self::UnexpectedDataAfterPadding => 4,
            Self::TruncatedQuantum => 5,
            Self::InvalidTrailingBits => 6,
            Self::OutputTooSmall => 7,
            Self::InvalidArgument => 8,
        }
    }

    pub const fn message(self) -> &'static str {
        match self {
            Self::InvalidCharacter => "invalid Base64 character",
            Self::InvalidPadding => "invalid Base64 padding",
            Self::MissingPadding => "missing Base64 padding",
            Self::UnexpectedDataAfterPadding => "unexpected data after Base64 padding",
            Self::TruncatedQuantum => "truncated Base64 quantum",
            Self::InvalidTrailingBits => "nonzero unused trailing bits",
            Self::OutputTooSmall => "output buffer is too small",
            Self::InvalidArgument => "invalid codec argument",
        }
    }
}

/// A decode error with a global byte offset.
///
/// Offsets use the same logical input coordinates for one-shot and chunked
/// decoding. Syntax errors point at the offending byte; end-of-stream
/// structural errors point at `input.len()`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DecodeError {
    pub kind: ErrorKind,
    pub offset: usize,
}

impl DecodeError {
    pub const fn new(kind: ErrorKind, offset: usize) -> Self {
        Self { kind, offset }
    }
}

impl fmt::Display for DecodeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{} at byte offset {} (code {})",
            self.kind.message(),
            self.offset,
            self.kind.as_code()
        )
    }
}

impl std::error::Error for DecodeError {}

pub type Result<T> = std::result::Result<T, DecodeError>;
