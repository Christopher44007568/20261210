use std::time::Duration;

use crate::error::{PopError, RecvError, SendError, TryPopError, TryPushError};
use crate::queue::Queue;
use crate::token::CancellationToken;

/// Creates a bounded MPMC channel and returns its producer and consumer handles.
///
/// The ring has exactly `capacity` slots. Dropping the last [`Sender`] makes
/// receivers drain retained items and then receive [`RecvError::Closed`].
/// Dropping the last [`Receiver`] makes subsequent sends fail.
pub fn bounded<T>(capacity: usize) -> (Sender<T>, Receiver<T>) {
    let queue = Queue::new_tracked(capacity);
    let sender = Sender {
        queue: queue.clone(),
    };
    let receiver = Receiver { queue };
    (sender, receiver)
}

/// A producer handle for a [`bounded`] channel.
pub struct Sender<T> {
    queue: Queue<T>,
}

impl<T> Sender<T> {
    pub fn send(&self, value: T) -> Result<(), SendError<T>> {
        self.queue.push(value).map_err(|error| match error {
            crate::error::PushError::Cancelled(value)
            | crate::error::PushError::Timeout(value)
            | crate::error::PushError::Closed(value) => SendError::Closed(value),
        })
    }

    pub fn try_send(&self, value: T) -> Result<(), SendError<T>> {
        match self.queue.try_push(value) {
            Ok(()) => Ok(()),
            Err(TryPushError::Full(value)) => Err(SendError::Full(value)),
            Err(TryPushError::Closed(value)) => Err(SendError::Closed(value)),
        }
    }

    pub fn send_timeout(&self, value: T, timeout: Duration) -> Result<(), SendError<T>> {
        match self.queue.push_timeout(value, timeout) {
            Ok(()) => Ok(()),
            Err(crate::error::PushError::Timeout(value)) => Err(SendError::Full(value)),
            Err(crate::error::PushError::Closed(value)) => Err(SendError::Closed(value)),
            Err(crate::error::PushError::Cancelled(value)) => Err(SendError::Closed(value)),
        }
    }

    pub fn send_cancellable(
        &self,
        value: T,
        token: &CancellationToken,
    ) -> Result<(), crate::error::PushError<T>> {
        self.queue.push_cancellable(value, token)
    }

    pub fn close(&self) {
        self.queue.close();
    }

    pub fn capacity(&self) -> usize {
        self.queue.capacity()
    }

    pub fn len(&self) -> usize {
        self.queue.len()
    }

    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }

    pub fn is_full(&self) -> bool {
        self.queue.is_full()
    }
}

impl<T> Clone for Sender<T> {
    fn clone(&self) -> Self {
        self.queue.retain_producer();
        Self {
            queue: self.queue.clone(),
        }
    }
}

impl<T> Drop for Sender<T> {
    fn drop(&mut self) {
        self.queue.release_producer();
    }
}

/// A consumer handle for a [`bounded`] channel.
pub struct Receiver<T> {
    queue: Queue<T>,
}

impl<T> Receiver<T> {
    pub fn recv(&self) -> Result<T, RecvError> {
        self.queue.pop().map_err(|error| match error {
            PopError::Closed => RecvError::Closed,
            PopError::Cancelled | PopError::Timeout => RecvError::Empty,
        })
    }

    pub fn try_recv(&self) -> Result<T, RecvError> {
        match self.queue.try_pop() {
            Ok(value) => Ok(value),
            Err(TryPopError::Empty) => Err(RecvError::Empty),
            Err(TryPopError::Closed) => Err(RecvError::Closed),
        }
    }

    pub fn recv_timeout(&self, timeout: Duration) -> Result<T, RecvError> {
        match self.queue.pop_timeout(timeout) {
            Ok(value) => Ok(value),
            Err(PopError::Timeout) => Err(RecvError::Empty),
            Err(PopError::Closed) => Err(RecvError::Closed),
            Err(PopError::Cancelled) => Err(RecvError::Empty),
        }
    }

    pub fn recv_cancellable(&self, token: &CancellationToken) -> Result<T, PopError> {
        self.queue.pop_cancellable(token)
    }

    pub fn close(&self) {
        self.queue.close();
    }

    pub fn capacity(&self) -> usize {
        self.queue.capacity()
    }

    pub fn len(&self) -> usize {
        self.queue.len()
    }

    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }

    pub fn is_full(&self) -> bool {
        self.queue.is_full()
    }
}

impl<T> Clone for Receiver<T> {
    fn clone(&self) -> Self {
        self.queue.retain_consumer();
        Self {
            queue: self.queue.clone(),
        }
    }
}

impl<T> Drop for Receiver<T> {
    fn drop(&mut self) {
        self.queue.release_consumer();
    }
}
