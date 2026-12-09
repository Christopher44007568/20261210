use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Barrier};
use std::thread;
use std::time::{Duration, Instant};

use bounded_mpmc_queue::Queue;

fn percentile(samples: &[u64], p: f64) -> u64 {
    let mut sorted = samples.to_vec();
    sorted.sort_unstable();
    let index = ((sorted.len() as f64 * p).ceil() as usize).saturating_sub(1);
    sorted[index.min(sorted.len() - 1)]
}

fn summarize(name: &str, operations: usize, elapsed: Duration, samples: &[Vec<u64>]) {
    let mut all: Vec<u64> = samples.iter().flatten().copied().collect();
    all.sort_unstable();
    let p50 = percentile(&all, 0.50);
    let p99 = percentile(&all, 0.99);
    let p999 = percentile(&all, 0.999);
    let ops_per_sec = operations as f64 / elapsed.as_secs_f64();
    println!(
        "{name}: ops={operations} elapsed={:.3}ms throughput={:.2}M/s p50={p50}ns p99={p99}ns p999={p999}ns",
        elapsed.as_secs_f64() * 1000.0,
        ops_per_sec / 1e6
    );
}

fn run_spsc(per_side: usize, capacity: usize) {
    let queue = Arc::new(Queue::<u64>::new(capacity));
    let barrier = Arc::new(Barrier::new(2));
    let producer_q = queue.clone();
    let producer_b = barrier.clone();
    let producer = thread::spawn(move || {
        producer_b.wait();
        let mut samples = vec![0u64; per_side];
        let start = Instant::now();
        for (index, sample) in samples.iter_mut().enumerate() {
            let began = Instant::now();
            producer_q.push(index as u64).unwrap();
            *sample = began.elapsed().as_nanos() as u64;
        }
        (start.elapsed(), samples)
    });

    let consumer_q = queue.clone();
    let consumer_b = barrier.clone();
    let consumer = thread::spawn(move || {
        consumer_b.wait();
        let mut samples = vec![0u64; per_side];
        let mut checksum = 0u64;
        let start = Instant::now();
        for (index, sample) in samples.iter_mut().enumerate() {
            let began = Instant::now();
            let value = consumer_q.pop().unwrap();
            *sample = began.elapsed().as_nanos() as u64;
            assert_eq!(value, index as u64);
            checksum = checksum.wrapping_add(value);
        }
        (start.elapsed(), samples, checksum)
    });

    let (producer_elapsed, producer_samples) = producer.join().unwrap();
    let (consumer_elapsed, consumer_samples, checksum) = consumer.join().unwrap();
    assert_eq!(checksum, (per_side as u64 * (per_side as u64 - 1)) / 2);
    summarize(
        &format!("spsc cap={capacity}"),
        per_side * 2,
        producer_elapsed.max(consumer_elapsed),
        &[producer_samples, consumer_samples],
    );
}

fn run_mpmc(producers: usize, consumers: usize, per_producer: usize, capacity: usize) {
    let total = producers * per_producer;
    let per_consumer = total / consumers;
    assert_eq!(total, per_consumer * consumers);
    let queue = Arc::new(Queue::<u64>::new(capacity));
    let barrier = Arc::new(Barrier::new(producers + consumers));
    let next_id = Arc::new(AtomicU64::new(0));

    let mut producer_handles = Vec::new();
    for _ in 0..producers {
        let queue = queue.clone();
        let barrier = barrier.clone();
        let next_id = next_id.clone();
        producer_handles.push(thread::spawn(move || {
            barrier.wait();
            let mut samples = vec![0u64; per_producer];
            let start = Instant::now();
            for sample in &mut samples {
                let id = next_id.fetch_add(1, Ordering::Relaxed);
                let began = Instant::now();
                queue.push(id).unwrap();
                *sample = began.elapsed().as_nanos() as u64;
            }
            (start.elapsed(), samples)
        }));
    }

    let mut consumer_handles = Vec::new();
    let consumed = Arc::new(AtomicU64::new(0));
    for _ in 0..consumers {
        let queue = queue.clone();
        let barrier = barrier.clone();
        let consumed = consumed.clone();
        consumer_handles.push(thread::spawn(move || {
            barrier.wait();
            let mut samples = vec![0u64; per_consumer];
            let mut checksum = 0u64;
            let start = Instant::now();
            for sample in &mut samples {
                let began = Instant::now();
                let value = queue.pop().unwrap();
                *sample = began.elapsed().as_nanos() as u64;
                checksum = checksum.wrapping_add(value);
                consumed.fetch_add(1, Ordering::Relaxed);
            }
            (start.elapsed(), samples, checksum)
        }));
    }

    let mut elapsed = Duration::ZERO;
    let mut checksum = 0u64;
    let mut all_samples = Vec::new();
    for handle in producer_handles {
        let (thread_elapsed, samples) = handle.join().unwrap();
        elapsed = elapsed.max(thread_elapsed);
        all_samples.push(samples);
    }
    for handle in consumer_handles {
        let (thread_elapsed, samples, thread_checksum) = handle.join().unwrap();
        elapsed = elapsed.max(thread_elapsed);
        all_samples.push(samples);
        checksum = checksum.wrapping_add(thread_checksum);
    }
    assert_eq!(consumed.load(Ordering::Relaxed) as usize, total);
    let expected = (total as u64 * (total as u64 - 1)) / 2;
    assert_eq!(checksum, expected);
    summarize(
        &format!("mpmc p={producers} c={consumers} cap={capacity}"),
        total * 2,
        elapsed,
        &all_samples,
    );
}

fn main() {
    let ops = std::env::var("QUEUE_BENCH_OPS")
        .ok()
        .and_then(|value| value.parse().ok())
        .unwrap_or(1_000_000usize);
    run_spsc(ops, 1024);
    run_spsc(ops / 2, 16);
    run_mpmc(4, 4, ops / 4, 1024);
    run_mpmc(4, 4, ops / 4, 64);
    run_mpmc(8, 8, ops / 8, 1024);
}
