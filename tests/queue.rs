use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Barrier, Mutex};
use std::thread;
use std::time::Duration;

use bounded_mpmc_queue::{
    bounded, CancellationToken, PopError, PushError, Queue, RecvError, TryPopError, TryPushError,
};

fn assert_fifo_u64(capacity: usize, count: usize) {
    let queue = Queue::<u64>::new(capacity);
    for value in 0..count as u64 {
        queue.push(value).unwrap();
        assert_eq!(queue.pop().unwrap(), value);
    }
    assert!(queue.is_empty());
}

#[test]
fn sequential_fifo_and_zero_sized_payloads() {
    assert_fifo_u64(1, 100);
    assert_fifo_u64(17, 10_000);
    assert_fifo_u64(1024, 100_000);

    let unit = Queue::<()>::new(8);
    for _ in 0..1000 {
        unit.push(()).unwrap();
        unit.pop().unwrap();
    }

    let empty_array = Queue::<[u8; 0]>::new(8);
    for _ in 0..1000 {
        empty_array.push([0u8; 0]).unwrap();
        assert_eq!(empty_array.pop().unwrap(), [0u8; 0]);
    }

    let vectors = Queue::<Vec<u8>>::new(8);
    let payloads = vec![
        Vec::new(),
        vec![],
        vec![0],
        vec![1, 2, 3, 4],
        (0..64u8).collect(),
    ];
    for payload in &payloads {
        vectors.push(payload.clone()).unwrap();
    }
    for expected in &payloads {
        assert_eq!(&vectors.pop().unwrap(), expected);
    }
}

#[test]
fn try_boundary_returns_payload_and_preserves_fifo() {
    let queue = Queue::<u64>::new(2);
    assert_eq!(queue.try_push(1), Ok(()));
    assert_eq!(queue.try_push(2), Ok(()));
    match queue.try_push(3) {
        Err(TryPushError::Full(value)) => assert_eq!(value, 3),
        other => panic!("expected full, got {other:?}"),
    }
    assert_eq!(queue.try_push(4).unwrap_err().into_value(), 4);

    assert_eq!(queue.try_pop(), Ok(1));
    assert_eq!(queue.try_pop(), Ok(2));
    assert_eq!(queue.try_pop(), Err(TryPopError::Empty));
    assert_eq!(queue.try_push(5), Ok(()));
    assert_eq!(queue.pop().unwrap(), 5);
}

#[test]
fn close_drains_but_rejects_new_success() {
    let queue = Queue::<u64>::new(4);
    queue.push(1).unwrap();
    queue.push(2).unwrap();
    queue.close();
    queue.close();
    assert!(queue.is_closed());

    match queue.try_push(3) {
        Err(TryPushError::Closed(value)) => assert_eq!(value, 3),
        other => panic!("expected closed push, got {other:?}"),
    }
    assert!(queue.push(4).is_err());
    assert_eq!(queue.pop().unwrap(), 1);
    assert_eq!(queue.pop().unwrap(), 2);
    assert_eq!(queue.try_pop(), Err(TryPopError::Closed));
    assert_eq!(queue.pop(), Err(PopError::Closed));
    assert_eq!(
        queue.pop_timeout(Duration::from_millis(1)),
        Err(PopError::Closed)
    );
}

#[test]
fn blocking_full_empty_and_timeouts() {
    let full = Queue::<u64>::new(1);
    full.push(1).unwrap();
    let waiting_push = Arc::new(full);
    let push_handle = {
        let queue = waiting_push.clone();
        thread::spawn(move || queue.push_timeout(2, Duration::from_millis(50)))
    };
    let error = push_handle.join().unwrap().unwrap_err();
    assert!(error.is_timeout());
    assert_eq!(error.into_value(), 2);

    let empty = Queue::<u64>::new(1);
    assert_eq!(
        empty.pop_timeout(Duration::from_millis(20)),
        Err(PopError::Timeout)
    );

    let waiting_pop = Arc::new(Queue::<u64>::new(1));
    let consumer = waiting_pop.clone();
    let consumer_handle = thread::spawn(move || consumer.pop());
    thread::sleep(Duration::from_millis(20));
    waiting_pop.push(7).unwrap();
    assert_eq!(consumer_handle.join().unwrap().unwrap(), 7);

    let full = Arc::new(Queue::<u64>::new(1));
    full.push(1).unwrap();
    let producer_queue = full.clone();
    let producer_handle = thread::spawn(move || producer_queue.push(3));
    thread::sleep(Duration::from_millis(20));
    assert_eq!(full.pop().unwrap(), 1);
    producer_handle.join().unwrap().unwrap();
    assert_eq!(full.pop().unwrap(), 3);
}

#[test]
fn cancellation_is_cooperative_and_does_not_change_count() {
    let token = CancellationToken::new();
    token.cancel();
    let empty = Queue::<u64>::new(4);
    assert_eq!(empty.pop_cancellable(&token), Err(PopError::Cancelled));
    assert!(empty.is_empty());
    empty.push(1).unwrap();
    assert_eq!(empty.pop().unwrap(), 1);

    let full = Arc::new(Queue::<u64>::new(1));
    full.push(1).unwrap();
    let push_token = CancellationToken::new();
    let waiter = full.clone();
    let token_clone = push_token.clone();
    let handle = thread::spawn(move || waiter.push_cancellable(2, &token_clone));
    thread::sleep(Duration::from_millis(20));
    push_token.cancel();
    let error = handle.join().unwrap().unwrap_err();
    assert!(error.is_cancelled());
    assert_eq!(error.into_value(), 2);
    assert_eq!(full.len(), 1);
    assert_eq!(full.pop().unwrap(), 1);
    full.push(3).unwrap();
    assert_eq!(full.pop().unwrap(), 3);

    let empty_pop = Arc::new(Queue::<u64>::new(4));
    let pop_token = CancellationToken::new();
    let waiter = empty_pop.clone();
    let token_clone = pop_token.clone();
    let handle = thread::spawn(move || waiter.pop_cancellable(&token_clone));
    thread::sleep(Duration::from_millis(20));
    pop_token.cancel();
    assert_eq!(handle.join().unwrap(), Err(PopError::Cancelled));
    empty_pop.push(4).unwrap();
    assert_eq!(empty_pop.pop().unwrap(), 4);
}

#[test]
fn channel_producer_exit_drains_then_disconnects() {
    let (sender, receiver) = bounded::<u64>(4);
    sender.send(1).unwrap();
    sender.send(2).unwrap();
    drop(sender);

    assert_eq!(receiver.recv().unwrap(), 1);
    assert_eq!(receiver.recv().unwrap(), 2);
    assert_eq!(receiver.recv(), Err(RecvError::Closed));
    assert_eq!(receiver.try_recv(), Err(RecvError::Closed));
}

#[test]
fn channel_multiple_producers_consume_every_id_once() {
    let (sender, receiver) = bounded::<u64>(64);
    let producer_count = 4usize;
    let per_producer = 1_000usize;
    let total = producer_count * per_producer;
    let next_id = Arc::new(AtomicUsize::new(0));

    let mut handles = Vec::new();
    for _ in 0..producer_count {
        let sender = sender.clone();
        let next_id = next_id.clone();
        handles.push(thread::spawn(move || {
            for _ in 0..per_producer {
                let id = next_id.fetch_add(1, Ordering::Relaxed) as u64;
                sender.send(id).unwrap();
            }
            drop(sender);
        }));
    }
    drop(sender);

    let mut received = Vec::with_capacity(total);
    while let Ok(value) = receiver.recv() {
        received.push(value);
    }
    for handle in handles {
        handle.join().unwrap();
    }

    assert_eq!(received.len(), total);
    received.sort_unstable();
    assert_eq!(received, (0..total as u64).collect::<Vec<_>>());
}

#[test]
fn mpmc_stress_preserves_exactly_once_conservation() {
    let producers = 4usize;
    let consumers = 4usize;
    let per_producer = 20_000usize;
    let total = producers * per_producer;
    let per_consumer = total / consumers;
    let queue = Arc::new(Queue::<u64>::new(128));
    let barrier = Arc::new(Barrier::new(producers + consumers));
    let next_id = Arc::new(AtomicUsize::new(0));
    let received = Arc::new(Mutex::new(Vec::<u64>::with_capacity(total)));

    let mut handles = Vec::new();
    for _ in 0..producers {
        let queue = queue.clone();
        let barrier = barrier.clone();
        let next_id = next_id.clone();
        handles.push(thread::spawn(move || {
            barrier.wait();
            for _ in 0..per_producer {
                let id = next_id.fetch_add(1, Ordering::Relaxed) as u64;
                queue.push(id).unwrap();
            }
        }));
    }

    for _ in 0..consumers {
        let queue = queue.clone();
        let barrier = barrier.clone();
        let received = received.clone();
        handles.push(thread::spawn(move || {
            barrier.wait();
            let mut local = Vec::with_capacity(per_consumer);
            for _ in 0..per_consumer {
                local.push(queue.pop().unwrap());
            }
            received.lock().unwrap().extend(local);
        }));
    }

    for handle in handles {
        handle.join().unwrap();
    }

    let mut values = received.lock().unwrap();
    assert_eq!(values.len(), total);
    values.sort_unstable();
    assert_eq!(&*values, &(0..total as u64).collect::<Vec<_>>());
    assert_eq!(queue.len(), 0);
}

#[test]
fn repeated_random_capacity_stress() {
    for round in 0..12 {
        let capacity = 1 + round * 7;
        let queue = Arc::new(Queue::<u64>::new(capacity));
        let total = 21_000usize;
        let consumers = 3usize;
        let per_consumer = total / consumers;
        assert_eq!(total, per_consumer * consumers);
        let received = Arc::new(Mutex::new(Vec::new()));

        let producer = queue.clone();
        let producer_handle = thread::spawn(move || {
            for id in 0..total as u64 {
                producer.push(id).unwrap();
            }
        });

        let mut consumer_handles = Vec::new();
        for _ in 0..consumers {
            let queue = queue.clone();
            let received = received.clone();
            consumer_handles.push(thread::spawn(move || {
                let mut local = Vec::new();
                for _ in 0..per_consumer {
                    local.push(queue.pop().unwrap());
                }
                received.lock().unwrap().extend(local);
            }));
        }

        producer_handle.join().unwrap();
        for handle in consumer_handles {
            handle.join().unwrap();
        }

        let mut values = received.lock().unwrap();
        values.sort_unstable();
        assert_eq!(values.len(), total);
        assert_eq!(*values, (0..total as u64).collect::<Vec<_>>());
    }
}

#[derive(Debug)]
struct DropCounter {
    count: Arc<AtomicUsize>,
}

impl Drop for DropCounter {
    fn drop(&mut self) {
        self.count.fetch_add(1, Ordering::Relaxed);
    }
}

#[test]
fn payloads_are_dropped_exactly_once() {
    let count = Arc::new(AtomicUsize::new(0));
    let queue = Queue::<DropCounter>::new(4);
    for _ in 0..3 {
        queue
            .push(DropCounter {
                count: count.clone(),
            })
            .unwrap();
    }
    let consumed = queue.pop().unwrap();
    assert_eq!(count.load(Ordering::Relaxed), 0);
    drop(consumed);
    assert_eq!(count.load(Ordering::Relaxed), 1);
    drop(queue);
    assert_eq!(count.load(Ordering::Relaxed), 3);
}

#[test]
fn memory_accounting_is_bounded_by_slot_allocation() {
    let queue = Queue::<u64>::new(1024);
    assert_eq!(queue.capacity(), 1024);
    assert_eq!(queue.payload_bytes(), 8 * 1024);
    assert!(queue.slot_bytes() >= queue.payload_bytes());
    let budget = queue.slot_bytes() * 6 / 5;
    assert!(queue.memory_bytes() <= budget);
}

#[test]
fn concurrent_close_unblocks_fast_waiters_and_drains() {
    let queue = Arc::new(Queue::<u64>::new(2));
    queue.push(1).unwrap();
    queue.push(2).unwrap();

    let waiting_push = queue.clone();
    let push_handle = thread::spawn(move || waiting_push.push(3));
    thread::sleep(Duration::from_millis(20));
    queue.close();

    let error = push_handle.join().unwrap().unwrap_err();
    assert!(matches!(error, PushError::Closed(3)));

    assert_eq!(queue.pop().unwrap(), 1);
    assert_eq!(queue.pop().unwrap(), 2);
    assert_eq!(queue.pop(), Err(PopError::Closed));

    let empty = Arc::new(Queue::<u64>::new(2));
    let waiting_pop = empty.clone();
    let pop_handle = thread::spawn(move || waiting_pop.pop());
    thread::sleep(Duration::from_millis(20));
    empty.close();
    assert_eq!(pop_handle.join().unwrap(), Err(PopError::Closed));
}
