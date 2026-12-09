use std::fmt;

pub type Result<T> = std::result::Result<T, Error>;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    InvalidCsr(String),
    DimensionTooLarge { dimension: &'static str, value: u64 },
    Overflow { operation: &'static str },
    BatchEmpty,
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::InvalidCsr(message) => write!(f, "invalid CSR matrix: {message}"),
            Error::DimensionTooLarge { dimension, value } => {
                write!(
                    f,
                    "{dimension} dimension {value} cannot be represented by a Rust Vec"
                )
            }
            Error::Overflow { operation } => write!(f, "arithmetic overflow during {operation}"),
            Error::BatchEmpty => write!(f, "batch must contain at least one matrix"),
        }
    }
}

impl std::error::Error for Error {}
