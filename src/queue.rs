use std::cell::UnsafeCell;
use std::fmt;
use std::mem::MaybeUninit;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use crate::error::{PopError, PushError, TryPopError, TryPushError};
use crate::token::CancellationToken;

const CANCEL_POLL: Duration = Duration::from_micros(100);
const SPIN_ATTEMPTS: u32 = 32;
const SPIN_PAUSES: u32 = 4;
const FAST_SPIN_LIMIT: u32 = 128;
const UNTRACKED_HANDLES: usize = usize::MAX;

#[inline]
fn spin_bounded(pauses: u32) {
    for _ in 0..pauses {
        std::hint::spin_loop();
    }
}

struct Slot<T> {
    sequence: AtomicUsize,
    payload: UnsafeCell<MaybeUninit<T>>,
}

impl<T> Slot<T> {
    fn new(sequence: usize) -> Self {
        Self {
            sequence: AtomicUsize::new(sequence),
            payload: UnsafeCell::new(MaybeUninit::uninit()),
        }
    }

    #[inline]
    unsafe fn write_payload(&self, value: T) {
        std::ptr::write(self.payload.get().cast::<T>(), value);
    }

    #[inline]
    unsafe fn read_payload(&self) -> T {
        std::ptr::read(self.payload.get().cast::<T>())
    }

    #[inline]
    unsafe fn drop_payload(&self) {
        std::ptr::drop_in_place(self.payload.get().cast::<T>());
    }
}

struct WaitGate {
    mutex: Mutex<()>,
    condvar: Condvar,
    waiters: AtomicUsize,
}

impl WaitGate {
    fn new() -> Self {
        Self {
            mutex: Mutex::new(()),
            condvar: Condvar::new(),
            waiters: AtomicUsize::new(0),
        }
    }

    fn lock(&self) -> MutexGuard<'_, ()> {
        self.mutex
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    #[inline]
    fn add_waiter(&self) {
        self.waiters.fetch_add(1, Ordering::AcqRel);
    }

    #[inline]
    fn remove_waiter(&self) {
        self.waiters.fetch_sub(1, Ordering::AcqRel);
    }

    fn notify_one(&self) {
        if self.waiters.load(Ordering::Acquire) != 0 {
            let _guard = self.lock();
            self.condvar.notify_one();
        }
    }

    fn notify_all(&self) {
        if self.waiters.load(Ordering::Acquire) != 0 {
            let _guard = self.lock();
            self.condvar.notify_all();
        }
    }
}

enum PushClaimError<T> {
    NotReady(T),
    Contended(T),
}

impl<T> PushClaimError<T> {
    fn into_value(self) -> T {
        match self {
            Self::NotReady(value) | Self::Contended(value) => value,
        }
    }
}

enum PopClaimError {
    NotReady,
    Contended,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum WaitOutcome {
    Ready,
    Closed,
    Cancelled,
    Timeout,
}

struct SingleSlot<T> {
    data: Mutex<Option<T>>,
    not_full: Condvar,
    not_empty: Condvar,
}

impl<T> SingleSlot<T> {
    fn new() -> Self {
        Self {
            data: Mutex::new(None),
            not_full: Condvar::new(),
            not_empty: Condvar::new(),
        }
    }

    fn lock_data(&self) -> MutexGuard<'_, Option<T>> {
        self.data
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

struct Inner<T> {
    slots: Box<[Slot<T>]>,
    capacity: usize,
    single: Option<SingleSlot<T>>,
    enqueue_next: AtomicUsize,
    dequeue_next: AtomicUsize,
    closed: AtomicBool,
    producers: AtomicUsize,
    consumers: AtomicUsize,
    push_gate: WaitGate,
    pop_gate: WaitGate,
}

impl<T> Drop for Inner<T> {
    fn drop(&mut self) {
        if self.capacity == 0 {
            return;
        }
        for (index, slot) in self.slots.iter().enumerate() {
            let sequence = slot.sequence.load(Ordering::Acquire);
            let occupied_modulus = (index + 1) % self.capacity;
            if sequence % self.capacity == occupied_modulus {
                unsafe {
                    slot.drop_payload();
                }
            }
        }
    }
}

/// A fixed-capacity FIFO MPMC queue.
///
/// Cloning a `Queue` shares the same ring. The queue is `Send + Sync` for
/// `T: Send`; all slot ownership transfers are synchronized by sequence
/// atomics and the published/released state transitions.
pub struct Queue<T> {
    inner: Arc<Inner<T>>,
}

impl<T> Clone for Queue<T> {
    fn clone(&self) -> Self {
        Self {
            inner: self.inner.clone(),
        }
    }
}

impl<T> fmt::Debug for Queue<T> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Queue")
            .field("capacity", &self.capacity())
            .field("len", &self.len())
            .field("closed", &self.is_closed())
            .finish()
    }
}

unsafe impl<T: Send> Send for Queue<T> {}
unsafe impl<T: Send> Sync for Queue<T> {}

impl<T> Queue<T> {
    /// Creates a queue with exactly `capacity` slots. `capacity == 0` is valid.
    pub fn new(capacity: usize) -> Self {
        Self::build(capacity, UNTRACKED_HANDLES, UNTRACKED_HANDLES)
    }

    pub(crate) fn new_tracked(capacity: usize) -> Self {
        Self::build(capacity, 1, 1)
    }

    fn build(capacity: usize, producers: usize, consumers: usize) -> Self {
        let slots = (0..capacity)
            .map(Slot::new)
            .collect::<Vec<_>>()
            .into_boxed_slice();
        Self {
            inner: Arc::new(Inner {
                slots,
                capacity,
                single: (capacity == 1).then(SingleSlot::new),
                enqueue_next: AtomicUsize::new(0),
                dequeue_next: AtomicUsize::new(0),
                closed: AtomicBool::new(false),
                producers: AtomicUsize::new(producers),
                consumers: AtomicUsize::new(consumers),
                push_gate: WaitGate::new(),
                pop_gate: WaitGate::new(),
            }),
        }
    }

    #[inline]
    pub fn capacity(&self) -> usize {
        self.inner.capacity
    }

    /// Approximate current number of claimed-but-not-yet-consumed items.
    /// The value is linearizable at each completed operation.
    #[inline]
    pub fn len(&self) -> usize {
        if self.inner.capacity == 1 {
            return self
                .inner
                .single
                .as_ref()
                .map(|single| usize::from(single.lock_data().is_some()))
                .unwrap_or(0);
        }
        let enqueued = self.inner.enqueue_next.load(Ordering::Acquire);
        let dequeued = self.inner.dequeue_next.load(Ordering::Acquire);
        enqueued.saturating_sub(dequeued)
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[inline]
    pub fn is_full(&self) -> bool {
        self.len() >= self.inner.capacity
    }

    #[inline]
    pub fn is_closed(&self) -> bool {
        self.inner.closed.load(Ordering::Acquire)
    }

    /// Exact payload array size in bytes.
    #[inline]
    pub fn payload_bytes(&self) -> usize {
        self.capacity() * std::mem::size_of::<T>()
    }

    /// Allocated ring slot size including the per-slot sequence word.
    #[inline]
    pub fn slot_bytes(&self) -> usize {
        self.capacity() * std::mem::size_of::<Slot<T>>()
    }

    /// Approximate heap memory owned by this queue, excluding allocator headers.
    #[inline]
    pub fn memory_bytes(&self) -> usize {
        self.slot_bytes() + std::mem::size_of::<Inner<T>>()
    }

    pub fn close(&self) {
        self.inner.closed.store(true, Ordering::Release);
        self.inner.push_gate.notify_all();
        self.inner.pop_gate.notify_all();
        if let Some(single) = &self.inner.single {
            single.not_full.notify_all();
            single.not_empty.notify_all();
        }
    }

    pub(crate) fn retain_producer(&self) {
        self.inner.producers.fetch_add(1, Ordering::AcqRel);
    }

    pub(crate) fn release_producer(&self) {
        let previous = self.inner.producers.fetch_sub(1, Ordering::AcqRel);
        debug_assert!(previous > 0);
        if self.inner.producers.load(Ordering::Acquire) == 0 {
            self.inner.pop_gate.notify_all();
            if let Some(single) = &self.inner.single {
                single.not_empty.notify_all();
            }
        }
    }

    pub(crate) fn retain_consumer(&self) {
        self.inner.consumers.fetch_add(1, Ordering::AcqRel);
    }

    pub(crate) fn release_consumer(&self) {
        let previous = self.inner.consumers.fetch_sub(1, Ordering::AcqRel);
        debug_assert!(previous > 0);
        if self.inner.consumers.load(Ordering::Acquire) == 0 {
            self.inner.push_gate.notify_all();
            if let Some(single) = &self.inner.single {
                single.not_full.notify_all();
            }
        }
    }

    #[inline]
    fn push_terminal(&self) -> Option<&'static str> {
        if self.inner.closed.load(Ordering::Acquire) {
            Some("closed")
        } else if self.inner.consumers.load(Ordering::Acquire) == 0 {
            Some("consumers-gone")
        } else {
            None
        }
    }

    #[inline]
    fn pop_terminal(&self) -> Option<&'static str> {
        if self.inner.closed.load(Ordering::Acquire) {
            Some("closed")
        } else if self.inner.producers.load(Ordering::Acquire) == 0 {
            Some("producers-gone")
        } else {
            None
        }
    }

    #[inline]
    fn push_ready(&self) -> bool {
        if self.inner.capacity == 0 {
            return false;
        }
        let position = self.inner.enqueue_next.load(Ordering::Acquire);
        let slot = &self.inner.slots[position % self.inner.capacity];
        slot.sequence.load(Ordering::Acquire) == position
    }

    #[inline]
    fn pop_ready(&self) -> bool {
        if self.inner.capacity == 0 {
            return false;
        }
        let position = self.inner.dequeue_next.load(Ordering::Acquire);
        let slot = &self.inner.slots[position % self.inner.capacity];
        slot.sequence.load(Ordering::Acquire) == position + 1
    }

    #[inline]
    fn claim_push(&self, value: T) -> Result<(), PushClaimError<T>> {
        if self.inner.capacity == 0 {
            return Err(PushClaimError::NotReady(value));
        }
        let position = self.inner.enqueue_next.load(Ordering::Acquire);
        let slot = &self.inner.slots[position % self.inner.capacity];
        if slot.sequence.load(Ordering::Acquire) != position {
            return Err(PushClaimError::NotReady(value));
        }
        match self.inner.enqueue_next.compare_exchange(
            position,
            position + 1,
            Ordering::AcqRel,
            Ordering::Acquire,
        ) {
            Ok(_) => {
                unsafe { slot.write_payload(value) };
                slot.sequence.store(position + 1, Ordering::Release);
                self.inner.pop_gate.notify_one();
                Ok(())
            }
            Err(_) => Err(PushClaimError::Contended(value)),
        }
    }

    #[inline]
    fn claim_pop(&self) -> Result<T, PopClaimError> {
        if self.inner.capacity == 0 {
            return Err(PopClaimError::NotReady);
        }
        let position = self.inner.dequeue_next.load(Ordering::Acquire);
        let slot = &self.inner.slots[position % self.inner.capacity];
        if slot.sequence.load(Ordering::Acquire) != position + 1 {
            return Err(PopClaimError::NotReady);
        }
        match self.inner.dequeue_next.compare_exchange(
            position,
            position + 1,
            Ordering::AcqRel,
            Ordering::Acquire,
        ) {
            Ok(_) => {
                let value = unsafe { slot.read_payload() };
                slot.sequence
                    .store(position + self.inner.capacity, Ordering::Release);
                self.inner.push_gate.notify_one();
                Ok(value)
            }
            Err(_) => Err(PopClaimError::Contended),
        }
    }

    /// Attempts an immediate enqueue.
    pub fn try_push(&self, value: T) -> Result<(), TryPushError<T>> {
        if self.inner.capacity == 1 {
            return self.single_try_push(value);
        }
        if self.push_terminal().is_some() {
            return Err(TryPushError::Closed(value));
        }
        match self.claim_push(value) {
            Ok(()) => Ok(()),
            Err(error) => Err(TryPushError::Full(error.into_value())),
        }
    }

    /// Attempts an immediate dequeue.
    pub fn try_pop(&self) -> Result<T, TryPopError> {
        if self.inner.capacity == 1 {
            return self.single_try_pop();
        }
        match self.claim_pop() {
            Ok(value) => Ok(value),
            Err(PopClaimError::Contended) => {
                if self.pop_terminal().is_some() {
                    Err(TryPopError::Closed)
                } else {
                    Err(TryPopError::Empty)
                }
            }
            Err(PopClaimError::NotReady) => {
                if self.pop_terminal().is_some() {
                    Err(TryPopError::Closed)
                } else {
                    Err(TryPopError::Empty)
                }
            }
        }
    }

    /// Blocks until a slot is available or the queue is closed.
    pub fn push(&self, value: T) -> Result<(), PushError<T>> {
        if self.inner.capacity == 1 {
            return self.single_push_wait(value, None, None);
        }
        if self.inner.consumers.load(Ordering::Acquire) == UNTRACKED_HANDLES {
            self.push_fast(value)
        } else {
            self.push_wait(value, None, None)
        }
    }

    /// Blocks for at most `timeout` while waiting for a slot.
    pub fn push_timeout(&self, value: T, timeout: Duration) -> Result<(), PushError<T>> {
        if self.inner.capacity == 1 {
            return self.single_push_wait(value, Some(timeout), None);
        }
        self.push_wait(value, Some(timeout), None)
    }

    /// Blocks until a slot is available, cancellation is requested, or close.
    pub fn push_cancellable(
        &self,
        value: T,
        token: &CancellationToken,
    ) -> Result<(), PushError<T>> {
        if self.inner.capacity == 1 {
            return self.single_push_wait(value, None, Some(token));
        }
        self.push_wait(value, None, Some(token))
    }

    /// Blocks until an item is available or the queue is closed.
    pub fn pop(&self) -> Result<T, PopError> {
        if self.inner.capacity == 1 {
            return self.single_pop_wait(None, None);
        }
        if self.inner.producers.load(Ordering::Acquire) == UNTRACKED_HANDLES {
            self.pop_fast()
        } else {
            self.pop_wait(None, None)
        }
    }

    /// Blocks for at most `timeout` while waiting for an item.
    pub fn pop_timeout(&self, timeout: Duration) -> Result<T, PopError> {
        if self.inner.capacity == 1 {
            return self.single_pop_wait(Some(timeout), None);
        }
        self.pop_wait(Some(timeout), None)
    }

    /// Blocks until an item is available, cancellation is requested, or close.
    pub fn pop_cancellable(&self, token: &CancellationToken) -> Result<T, PopError> {
        if self.inner.capacity == 1 {
            return self.single_pop_wait(None, Some(token));
        }
        self.pop_wait(None, Some(token))
    }

    fn single_try_push(&self, value: T) -> Result<(), TryPushError<T>> {
        let single = self.inner.single.as_ref().expect("capacity-one slot");
        let mut data = single.lock_data();
        if self.push_terminal().is_some() {
            return Err(TryPushError::Closed(value));
        }
        if data.is_some() {
            return Err(TryPushError::Full(value));
        }
        *data = Some(value);
        single.not_empty.notify_one();
        Ok(())
    }

    fn single_try_pop(&self) -> Result<T, TryPopError> {
        let single = self.inner.single.as_ref().expect("capacity-one slot");
        let mut data = single.lock_data();
        if let Some(value) = data.take() {
            single.not_full.notify_one();
            return Ok(value);
        }
        if self.pop_terminal().is_some() {
            Err(TryPopError::Closed)
        } else {
            Err(TryPopError::Empty)
        }
    }

    fn single_push_wait(
        &self,
        value: T,
        timeout: Option<Duration>,
        token: Option<&CancellationToken>,
    ) -> Result<(), PushError<T>> {
        let single = self.inner.single.as_ref().expect("capacity-one slot");
        let deadline = timeout.map(|duration| Instant::now() + duration);
        let mut payload = Some(value);
        let mut data = single.lock_data();

        loop {
            if self.push_terminal().is_some() {
                return Err(PushError::Closed(payload.take().unwrap()));
            }
            if token.is_some_and(CancellationToken::is_cancelled) {
                return Err(PushError::Cancelled(payload.take().unwrap()));
            }
            if deadline.is_some_and(|deadline| Instant::now() >= deadline) {
                return Err(PushError::Timeout(payload.take().unwrap()));
            }

            if data.is_none() {
                *data = Some(payload.take().unwrap());
                single.not_empty.notify_one();
                return Ok(());
            }

            let wait = if let Some(deadline) = deadline {
                let remaining = deadline.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    return Err(PushError::Timeout(payload.take().unwrap()));
                }
                if token.is_some() {
                    remaining.min(CANCEL_POLL)
                } else {
                    remaining
                }
            } else if token.is_some() {
                CANCEL_POLL
            } else {
                Duration::from_secs(u64::MAX / 2)
            };

            if deadline.is_none() && token.is_none() {
                data = single
                    .not_full
                    .wait(data)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
            } else {
                let (guard, _) = single
                    .not_full
                    .wait_timeout(data, wait)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                data = guard;
            }
        }
    }

    fn single_pop_wait(
        &self,
        timeout: Option<Duration>,
        token: Option<&CancellationToken>,
    ) -> Result<T, PopError> {
        let single = self.inner.single.as_ref().expect("capacity-one slot");
        let deadline = timeout.map(|duration| Instant::now() + duration);
        let mut data = single.lock_data();

        loop {
            if token.is_some_and(CancellationToken::is_cancelled) {
                return Err(PopError::Cancelled);
            }
            if deadline.is_some_and(|deadline| Instant::now() >= deadline) {
                return Err(PopError::Timeout);
            }

            if let Some(value) = data.take() {
                single.not_full.notify_one();
                return Ok(value);
            }
            if self.pop_terminal().is_some() {
                return Err(PopError::Closed);
            }

            let wait = if let Some(deadline) = deadline {
                let remaining = deadline.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    return Err(PopError::Timeout);
                }
                if token.is_some() {
                    remaining.min(CANCEL_POLL)
                } else {
                    remaining
                }
            } else if token.is_some() {
                CANCEL_POLL
            } else {
                Duration::from_secs(u64::MAX / 2)
            };

            if deadline.is_none() && token.is_none() {
                data = single
                    .not_empty
                    .wait(data)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
            } else {
                let (guard, _) = single
                    .not_empty
                    .wait_timeout(data, wait)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                data = guard;
            }
        }
    }

    fn wait_push_gate(
        &self,
        token: Option<&CancellationToken>,
        deadline: Option<Instant>,
    ) -> WaitOutcome {
        let gate = &self.inner.push_gate;
        let mut guard = gate.lock();
        gate.add_waiter();

        let outcome = loop {
            if self.push_ready() {
                break WaitOutcome::Ready;
            }
            if self.push_terminal().is_some() {
                break WaitOutcome::Closed;
            }
            if token.is_some_and(CancellationToken::is_cancelled) {
                break WaitOutcome::Cancelled;
            }

            if let Some(deadline) = deadline {
                let remaining = deadline.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    break WaitOutcome::Timeout;
                }
                let wait = if token.is_some() {
                    remaining.min(CANCEL_POLL)
                } else {
                    remaining
                };
                let (new_guard, _) = gate
                    .condvar
                    .wait_timeout(guard, wait)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                guard = new_guard;
            } else if token.is_some() {
                let (new_guard, _) = gate
                    .condvar
                    .wait_timeout(guard, CANCEL_POLL)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                guard = new_guard;
            } else {
                guard = gate
                    .condvar
                    .wait(guard)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
            }
        };

        gate.remove_waiter();
        outcome
    }

    fn wait_pop_gate(
        &self,
        token: Option<&CancellationToken>,
        deadline: Option<Instant>,
    ) -> WaitOutcome {
        let gate = &self.inner.pop_gate;
        let mut guard = gate.lock();
        gate.add_waiter();

        let outcome = loop {
            if self.pop_ready() {
                break WaitOutcome::Ready;
            }
            if self.pop_terminal().is_some() {
                break WaitOutcome::Closed;
            }
            if token.is_some_and(CancellationToken::is_cancelled) {
                break WaitOutcome::Cancelled;
            }

            if let Some(deadline) = deadline {
                let remaining = deadline.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    break WaitOutcome::Timeout;
                }
                let wait = if token.is_some() {
                    remaining.min(CANCEL_POLL)
                } else {
                    remaining
                };
                let (new_guard, _) = gate
                    .condvar
                    .wait_timeout(guard, wait)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                guard = new_guard;
            } else if token.is_some() {
                let (new_guard, _) = gate
                    .condvar
                    .wait_timeout(guard, CANCEL_POLL)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
                guard = new_guard;
            } else {
                guard = gate
                    .condvar
                    .wait(guard)
                    .unwrap_or_else(|poisoned| poisoned.into_inner());
            }
        };

        gate.remove_waiter();
        outcome
    }

    fn push_wait(
        &self,
        value: T,
        timeout: Option<Duration>,
        token: Option<&CancellationToken>,
    ) -> Result<(), PushError<T>> {
        let deadline = timeout.map(|duration| Instant::now() + duration);
        let mut payload = Some(value);
        let mut spin_left = SPIN_ATTEMPTS;

        loop {
            if self.push_terminal().is_some() {
                return Err(PushError::Closed(payload.take().unwrap()));
            }
            if token.is_some_and(CancellationToken::is_cancelled) {
                return Err(PushError::Cancelled(payload.take().unwrap()));
            }
            if deadline.is_some_and(|deadline| Instant::now() >= deadline) {
                return Err(PushError::Timeout(payload.take().unwrap()));
            }

            let value = payload.take().unwrap();
            match self.claim_push(value) {
                Ok(()) => return Ok(()),
                Err(error) => payload = Some(error.into_value()),
            }

            if spin_left > 0 {
                spin_left -= 1;
                spin_bounded(SPIN_PAUSES);
                continue;
            }

            spin_left = SPIN_ATTEMPTS;
            match self.wait_push_gate(token, deadline) {
                WaitOutcome::Ready => {}
                WaitOutcome::Closed => {
                    return Err(PushError::Closed(payload.unwrap()));
                }
                WaitOutcome::Cancelled => {
                    return Err(PushError::Cancelled(payload.unwrap()));
                }
                WaitOutcome::Timeout => {
                    return Err(PushError::Timeout(payload.unwrap()));
                }
            }
        }
    }

    /// High-throughput FIFO path for a direct `Queue`. The monotonic ticket is
    /// reserved with one relaxed fetch-add; sequence loads provide acquire
    /// synchronization. A bounded spin phase is followed by yielding so an
    /// oversubscribed machine remains fair.
    fn push_fast(&self, value: T) -> Result<(), PushError<T>> {
        if self.inner.capacity == 0 {
            return self.push_wait(value, None, None);
        }
        if self.inner.closed.load(Ordering::Acquire) {
            return Err(PushError::Closed(value));
        }
        let position = self.inner.enqueue_next.fetch_add(1, Ordering::Relaxed);
        let slot = &self.inner.slots[position % self.inner.capacity];
        let mut fast_spins = 0u32;

        loop {
            if slot.sequence.load(Ordering::Acquire) == position {
                unsafe { slot.write_payload(value) };
                slot.sequence.store(position + 1, Ordering::Release);
                self.inner.pop_gate.notify_one();
                return Ok(());
            }

            if self.inner.closed.load(Ordering::Acquire) {
                return Err(PushError::Closed(value));
            }

            if fast_spins < FAST_SPIN_LIMIT {
                std::hint::spin_loop();
                fast_spins += 1;
            } else {
                std::thread::yield_now();
                fast_spins = 0;
            }
        }
    }

    fn pop_fast(&self) -> Result<T, PopError> {
        if self.inner.capacity == 0 {
            return self.pop_wait(None, None);
        }
        if self.inner.closed.load(Ordering::Acquire) && !self.pop_ready() {
            return Err(PopError::Closed);
        }
        let position = self.inner.dequeue_next.fetch_add(1, Ordering::Relaxed);
        let slot = &self.inner.slots[position % self.inner.capacity];
        let mut fast_spins = 0u32;

        loop {
            if slot.sequence.load(Ordering::Acquire) == position + 1 {
                let value = unsafe { slot.read_payload() };
                slot.sequence
                    .store(position + self.inner.capacity, Ordering::Release);
                self.inner.push_gate.notify_one();
                return Ok(value);
            }

            if self.inner.closed.load(Ordering::Acquire) {
                return Err(PopError::Closed);
            }

            if fast_spins < FAST_SPIN_LIMIT {
                std::hint::spin_loop();
                fast_spins += 1;
            } else {
                std::thread::yield_now();
                fast_spins = 0;
            }
        }
    }

    fn pop_wait(
        &self,
        timeout: Option<Duration>,
        token: Option<&CancellationToken>,
    ) -> Result<T, PopError> {
        let deadline = timeout.map(|duration| Instant::now() + duration);
        let mut spin_left = SPIN_ATTEMPTS;

        loop {
            if token.is_some_and(CancellationToken::is_cancelled) {
                return Err(PopError::Cancelled);
            }
            if deadline.is_some_and(|deadline| Instant::now() >= deadline) {
                return Err(PopError::Timeout);
            }

            if let Ok(value) = self.claim_pop() {
                return Ok(value);
            }
            if self.pop_terminal().is_some() {
                return Err(PopError::Closed);
            }

            if spin_left > 0 {
                spin_left -= 1;
                spin_bounded(SPIN_PAUSES);
                continue;
            }

            spin_left = SPIN_ATTEMPTS;
            match self.wait_pop_gate(token, deadline) {
                WaitOutcome::Ready => {}
                WaitOutcome::Closed => return Err(PopError::Closed),
                WaitOutcome::Cancelled => return Err(PopError::Cancelled),
                WaitOutcome::Timeout => return Err(PopError::Timeout),
            }
        }
    }
}
