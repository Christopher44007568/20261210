//! Fixed-capacity, MPMC FIFO queue with cancellation and lifecycle handling.
//!
//! The implementation uses one exact-size ring allocation and a small mutex /
//! condition-variable coordination layer. The ring itself never grows; failed
//! or cancelled waits do not reserve a slot.

mod channel;
mod error;
mod queue;
mod token;

pub use channel::{bounded, Receiver, Sender};
pub use error::{PopError, PushError, RecvError, SendError, TryPopError, TryPushError};
pub use queue::Queue;
pub use token::CancellationToken;
