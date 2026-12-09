use std::fmt;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ContingencyError {
    Overflow { operation: &'static str },
    InvalidInput { message: String },
    Io { message: String },
}

impl fmt::Display for ContingencyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Overflow { operation } => {
                write!(f, "integer overflow while {operation}")
            }
            Self::InvalidInput { message } => write!(f, "invalid input: {message}"),
            Self::Io { message } => write!(f, "I/O error: {message}"),
        }
    }
}

impl std::error::Error for ContingencyError {}

impl From<std::io::Error> for ContingencyError {
    fn from(value: std::io::Error) -> Self {
        Self::Io {
            message: value.to_string(),
        }
    }
}

pub type Result<T> = std::result::Result<T, ContingencyError>;
