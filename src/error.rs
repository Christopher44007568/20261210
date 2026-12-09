use std::fmt;

/// A failed non-blocking push. The payload is returned so callers can retain or drop it.
#[derive(Debug, PartialEq, Eq)]
pub enum TryPushError<T> {
    /// The fixed-capacity ring is full.
    Full(T),
    /// The queue has been closed or all tracked consumers have exited.
    Closed(T),
}

impl<T> TryPushError<T> {
    pub fn into_value(self) -> T {
        match self {
            Self::Full(value) | Self::Closed(value) => value,
        }
    }

    pub fn is_full(&self) -> bool {
        matches!(self, Self::Full(_))
    }

    pub fn is_closed(&self) -> bool {
        matches!(self, Self::Closed(_))
    }
}

impl<T> fmt::Display for TryPushError<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Full(_) => f.write_str("queue is full"),
            Self::Closed(_) => f.write_str("queue is closed"),
        }
    }
}

impl<T: fmt::Debug> std::error::Error for TryPushError<T> {}

/// A failed blocking push.
#[derive(Debug, PartialEq, Eq)]
pub enum PushError<T> {
    /// Cancellation was requested before the payload entered the ring.
    Cancelled(T),
    /// The queue was closed while the push was waiting.
    Closed(T),
    /// The bounded wait elapsed without a free slot.
    Timeout(T),
}

impl<T> PushError<T> {
    pub fn into_value(self) -> T {
        match self {
            Self::Cancelled(value) | Self::Closed(value) | Self::Timeout(value) => value,
        }
    }

    pub fn is_cancelled(&self) -> bool {
        matches!(self, Self::Cancelled(_))
    }

    pub fn is_closed(&self) -> bool {
        matches!(self, Self::Closed(_))
    }

    pub fn is_timeout(&self) -> bool {
        matches!(self, Self::Timeout(_))
    }
}

impl<T> fmt::Display for PushError<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Cancelled(_) => f.write_str("push was cancelled"),
            Self::Closed(_) => f.write_str("queue is closed"),
            Self::Timeout(_) => f.write_str("push timed out"),
        }
    }
}

impl<T: fmt::Debug> std::error::Error for PushError<T> {}

/// A failed non-blocking pop.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TryPopError {
    /// The ring is empty.
    Empty,
    /// The queue is closed and every retained item has been consumed.
    Closed,
}

impl fmt::Display for TryPopError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Empty => f.write_str("queue is empty"),
            Self::Closed => f.write_str("queue is closed"),
        }
    }
}

impl std::error::Error for TryPopError {}

/// A failed blocking pop.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PopError {
    /// Cancellation was requested while waiting for an item.
    Cancelled,
    /// The queue is closed/disconnected and the ring is drained.
    Closed,
    /// The bounded wait elapsed without an item.
    Timeout,
}

impl fmt::Display for PopError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Cancelled => f.write_str("pop was cancelled"),
            Self::Closed => f.write_str("queue is closed or disconnected"),
            Self::Timeout => f.write_str("pop timed out"),
        }
    }
}

impl std::error::Error for PopError {}

/// Channel send error.
#[derive(Debug, PartialEq, Eq)]
pub enum SendError<T> {
    Full(T),
    Closed(T),
}

impl<T> SendError<T> {
    pub fn into_value(self) -> T {
        match self {
            Self::Full(value) | Self::Closed(value) => value,
        }
    }
}

impl<T> fmt::Display for SendError<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Full(_) => f.write_str("channel is full"),
            Self::Closed(_) => f.write_str("channel is closed or disconnected"),
        }
    }
}

impl<T: fmt::Debug> std::error::Error for SendError<T> {}

/// Channel receive error.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecvError {
    Empty,
    Closed,
}

impl fmt::Display for RecvError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Empty => f.write_str("channel is empty"),
            Self::Closed => f.write_str("channel is closed or disconnected"),
        }
    }
}

impl std::error::Error for RecvError {}
