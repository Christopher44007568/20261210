use std::fmt;

/// Error type for the rate-interval estimator and its CLI.
#[derive(Debug)]
pub enum Error {
    /// An underlying I/O failure while reading inputs or writing snapshots.
    Io(std::io::Error),
    /// A record or argument could not be parsed.
    Parse(String),
    /// An invalid configuration value was supplied.
    InvalidArgument(String),
    /// The fixed-capacity dedup table is full and an unknown event could not be stored.
    DedupTableFull {
        capacity_slots: usize,
        occupied: usize,
    },
    /// A snapshot failed magic/checksum/version validation.
    CorruptSnapshot(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(err) => write!(f, "io error: {err}"),
            Error::Parse(msg) => write!(f, "parse error: {msg}"),
            Error::InvalidArgument(msg) => write!(f, "invalid argument: {msg}"),
            Error::DedupTableFull {
                capacity_slots,
                occupied,
            } => write!(
                f,
                "dedup table full: {occupied} occupied of {capacity_slots} slots; \
                 increase --dedup-slots (the table capacity is fixed at construction)"
            ),
            Error::CorruptSnapshot(msg) => write!(f, "corrupt snapshot: {msg}"),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Error::Io(err) => Some(err),
            _ => None,
        }
    }
}

impl From<std::io::Error> for Error {
    fn from(value: std::io::Error) -> Self {
        Error::Io(value)
    }
}

pub type Result<T> = std::result::Result<T, Error>;
