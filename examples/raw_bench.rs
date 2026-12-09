use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Barrier};
use std::thread;
use std::time::Instant;

use bounded_mpmc_queue::Queue;

fn spsc(n: usize, cap: usize) {
    let queue = Arc::new(Queue::<u64>::new(cap));
    let barrier = Arc::new(Barrier::new(2));
    let qp = queue.clone();
    let bp = barrier.clone();
    let producer = thread::spawn(move || {
        bp.wait();
        let start = Instant::now();
        for i in 0..n as u64 {
            qp.push(i).unwrap();
        }
        start.elapsed()
    });
    let qc = queue.clone();
    let bc = barrier.clone();
    let consumer = thread::spawn(move || {
        bc.wait();
        let mut sum = 0u64;
        let start = Instant::now();
        for expected in 0..n as u64 {
            let value = qc.pop().unwrap();
            assert_eq!(value, expected);
            sum = sum.wrapping_add(value);
        }
        (start.elapsed(), sum)
    });
    let producer_time = producer.join().unwrap();
    let (consumer_time, sum) = consumer.join().unwrap();
    let elapsed = producer_time.max(consumer_time);
    let ops = n * 2;
    println!(
        "spsc n={n} cap={cap}: {:.3} ms total, {:.2} M ops/s, per-side {:.2} M/s, sum={sum}",
        elapsed.as_secs_f64() * 1000.0,
        ops as f64 / elapsed.as_secs_f64() / 1e6,
        n as f64 / elapsed.as_secs_f64() / 1e6
    );
}

fn mpmc(p: usize, c: usize, per_producer: usize, cap: usize) {
    let total = p * per_producer;
    let per_consumer = total / c;
    let queue = Arc::new(Queue::<u64>::new(cap));
    let barrier = Arc::new(Barrier::new(p + c));
    let next = Arc::new(AtomicU64::new(0));
    let mut producers = Vec::new();
    for _ in 0..p {
        let queue = queue.clone();
        let barrier = barrier.clone();
        let next = next.clone();
        producers.push(thread::spawn(move || {
            barrier.wait();
            let start = Instant::now();
            for _ in 0..per_producer {
                let id = next.fetch_add(1, Ordering::Relaxed);
                queue.push(id).unwrap();
            }
            start.elapsed()
        }));
    }
    let mut consumers = Vec::new();
    for _ in 0..c {
        let queue = queue.clone();
        let barrier = barrier.clone();
        consumers.push(thread::spawn(move || {
            barrier.wait();
            let mut sum = 0u64;
            let start = Instant::now();
            for _ in 0..per_consumer {
                let value = queue.pop().unwrap();
                sum = sum.wrapping_add(value);
            }
            (start.elapsed(), sum)
        }));
    }
    let mut elapsed = std::time::Duration::ZERO;
    for handle in producers {
        elapsed = elapsed.max(handle.join().unwrap());
    }
    let mut sum = 0u64;
    for handle in consumers {
        let (time, thread_sum) = handle.join().unwrap();
        elapsed = elapsed.max(time);
        sum = sum.wrapping_add(thread_sum);
    }
    assert_eq!(sum, (total as u64 * (total as u64 - 1)) / 2);
    println!(
        "mpmc p={p} c={c} total={total} cap={cap}: {:.3} ms, {:.2} M ops/s",
        elapsed.as_secs_f64() * 1000.0,
        total as f64 * 2.0 / elapsed.as_secs_f64() / 1e6
    );
}

fn main() {
    let n: usize = std::env::args()
        .nth(1)
        .and_then(|value| value.parse().ok())
        .unwrap_or(5_000_000);
    spsc(n, 1024);
    spsc(n, 16);
    mpmc(4, 4, n / 4, 1024);
    mpmc(4, 4, n / 4, 64);
    mpmc(8, 8, n / 8, 1024);
    mpmc(8, 8, n / 8, 64);
}
