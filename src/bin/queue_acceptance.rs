use std::fs;
use std::num::NonZeroUsize;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Barrier, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use bounded_mpmc_queue::{bounded, CancellationToken, PopError, Queue, RecvError};

const REQUIRED_THROUGHPUT_OPS_S: f64 = 30_000_000.0;
const REQUIRED_P99_NS: u64 = 2_000;
const REQUIRED_MEMORY_RATIO: f64 = 1.2;

#[cfg(target_os = "linux")]
mod affinity {
    use std::ffi::c_int;

    extern "C" {
        fn sched_setaffinity(pid: c_int, size: usize, mask: *const u8) -> c_int;
    }

    pub fn pin_current(core: usize) {
        let mut mask = [0u8; 128];
        let byte = core / 8;
        if byte >= mask.len() {
            return;
        }
        mask[byte] |= 1 << (core % 8);
        unsafe {
            let _ = sched_setaffinity(0, mask.len(), mask.as_ptr());
        }
    }
}

#[derive(Debug, Clone)]
struct ScenarioReport {
    name: String,
    producers: usize,
    consumers: usize,
    capacity: usize,
    throughput_ops_s: f64,
    throughput_elapsed_ms: f64,
    latency_samples: usize,
    p50_ns: u64,
    p99_ns: u64,
    p999_ns: u64,
    max_ns: u64,
    checksum_ok: bool,
    slot_size_bytes: usize,
    memory_bytes: usize,
    memory_ratio: f64,
    throughput_pass: bool,
    latency_pass: bool,
    memory_pass: bool,
}

impl ScenarioReport {
    fn passed(&self) -> bool {
        self.checksum_ok && self.throughput_pass && self.latency_pass && self.memory_pass
    }
}

fn percentile(sorted: &[u64], percent: f64) -> u64 {
    if sorted.is_empty() {
        return 0;
    }
    let index = ((sorted.len() as f64 * percent).ceil() as usize).saturating_sub(1);
    sorted[index.min(sorted.len() - 1)]
}

fn pin_worker(is_producer: bool, local_index: usize, producers: usize, consumers: usize) {
    #[cfg(target_os = "linux")]
    {
        let worker_count = producers + consumers;
        let cpus = std::thread::available_parallelism()
            .map(NonZeroUsize::get)
            .unwrap_or(1);
        let core = if cpus >= 16 && worker_count <= 8 {
            if is_producer {
                local_index * 2
            } else {
                (producers + local_index) * 2
            }
        } else if cpus >= 16 && worker_count == 16 && producers == consumers {
            if is_producer {
                local_index * 2
            } else {
                local_index * 2 + 1
            }
        } else {
            local_index % cpus
        };
        affinity::pin_current(core);
    }
}

struct ThroughputOutcome {
    elapsed: Duration,
    operations: usize,
    checksum_ok: bool,
    slot_size_bytes: usize,
    memory_bytes: usize,
}

fn run_throughput(
    name: &str,
    producers: usize,
    consumers: usize,
    capacity: usize,
    per_producer: usize,
) -> ThroughputOutcome {
    let total_items = producers * per_producer;
    let per_consumer = total_items / consumers;
    assert_eq!(total_items, per_consumer * consumers, "balanced workload");
    let name = name.to_owned();

    let queue = Arc::new(Queue::<u64>::new(capacity));
    let barrier = Arc::new(Barrier::new(producers + consumers));
    let next_id = Arc::new(AtomicU64::new(0));
    let mut producer_handles = Vec::new();
    let mut consumer_handles = Vec::new();

    for producer_index in 0..producers {
        let name = name.clone();
        let queue = queue.clone();
        let barrier = barrier.clone();
        let next_id = next_id.clone();
        producer_handles.push(thread::spawn(move || {
            pin_worker(true, producer_index, producers, consumers);
            barrier.wait();
            let start = Instant::now();
            for _ in 0..per_producer {
                let id = next_id.fetch_add(1, Ordering::Relaxed);
                queue
                    .push(id)
                    .unwrap_or_else(|_| panic!("{name} push failed"));
            }
            start.elapsed()
        }));
    }

    for consumer_index in 0..consumers {
        let name = name.clone();
        let queue = queue.clone();
        let barrier = barrier.clone();
        consumer_handles.push(thread::spawn(move || {
            pin_worker(false, consumer_index, producers, consumers);
            barrier.wait();
            let mut sum = 0u64;
            let start = Instant::now();
            for _ in 0..per_consumer {
                let value = queue.pop().unwrap_or_else(|_| panic!("{name} pop failed"));
                sum = sum.wrapping_add(value);
            }
            (start.elapsed(), sum)
        }));
    }

    let mut elapsed = Duration::ZERO;
    let mut checksum = 0u64;
    for handle in producer_handles {
        elapsed = elapsed.max(handle.join().expect("producer thread"));
    }
    for handle in consumer_handles {
        let (thread_elapsed, sum) = handle.join().expect("consumer thread");
        elapsed = elapsed.max(thread_elapsed);
        checksum = checksum.wrapping_add(sum);
    }

    let expected_checksum = (total_items as u64) * (total_items as u64 - 1) / 2;
    ThroughputOutcome {
        elapsed,
        operations: total_items * 2,
        checksum_ok: checksum == expected_checksum,
        slot_size_bytes: queue.slot_bytes(),
        memory_bytes: queue.memory_bytes(),
    }
}

struct LatencyOutcome {
    samples: Vec<u64>,
    checksum_ok: bool,
}

fn run_latency(
    name: &str,
    producers: usize,
    consumers: usize,
    capacity: usize,
    per_worker: usize,
) -> LatencyOutcome {
    assert_eq!(producers, consumers, "latency workload is balanced");
    let name = name.to_owned();
    let queue = Arc::new(Queue::<u64>::new(capacity));
    let barrier = Arc::new(Barrier::new(producers + consumers));
    let next_id = Arc::new(AtomicU64::new(0));
    let mut producer_handles = Vec::new();
    let mut consumer_handles = Vec::new();

    for producer_index in 0..producers {
        let name = name.clone();
        let queue = queue.clone();
        let barrier = barrier.clone();
        let next_id = next_id.clone();
        producer_handles.push(thread::spawn(move || {
            pin_worker(true, producer_index, producers, consumers);
            barrier.wait();
            let mut samples = vec![0u64; per_worker];
            for sample in &mut samples {
                let id = next_id.fetch_add(1, Ordering::Relaxed);
                let began = Instant::now();
                queue
                    .push(id)
                    .unwrap_or_else(|_| panic!("{name} latency push failed"));
                *sample = began.elapsed().as_nanos() as u64;
            }
            samples
        }));
    }

    let mut consumer_checksum = 0u64;
    for consumer_index in 0..consumers {
        let name = name.clone();
        let queue = queue.clone();
        let barrier = barrier.clone();
        consumer_handles.push(thread::spawn(move || {
            pin_worker(false, consumer_index, producers, consumers);
            barrier.wait();
            let mut samples = vec![0u64; per_worker];
            let mut sum = 0u64;
            for sample in &mut samples {
                let began = Instant::now();
                let value = queue
                    .pop()
                    .unwrap_or_else(|_| panic!("{name} latency pop failed"));
                *sample = began.elapsed().as_nanos() as u64;
                sum = sum.wrapping_add(value);
            }
            (samples, sum)
        }));
    }

    let mut samples = Vec::with_capacity((producers + consumers) * per_worker);
    for handle in producer_handles {
        samples.extend(handle.join().expect("latency producer"));
    }
    for handle in consumer_handles {
        let (thread_samples, sum) = handle.join().expect("latency consumer");
        samples.extend(thread_samples);
        consumer_checksum = consumer_checksum.wrapping_add(sum);
    }

    let total_items = producers * per_worker;
    let expected = (total_items as u64) * (total_items as u64 - 1) / 2;
    LatencyOutcome {
        samples,
        checksum_ok: consumer_checksum == expected,
    }
}

fn run_scenario(
    name: &str,
    producers: usize,
    consumers: usize,
    capacity: usize,
    throughput_per_producer: usize,
    latency_per_worker: usize,
) -> ScenarioReport {
    let mut throughput_trials = Vec::new();
    for _ in 0..3 {
        throughput_trials.push(run_throughput(
            name,
            producers,
            consumers,
            capacity,
            throughput_per_producer,
        ));
    }
    let all_checksums_ok = throughput_trials.iter().all(|trial| trial.checksum_ok);
    let mut throughput = throughput_trials
        .into_iter()
        .min_by_key(|trial| trial.elapsed)
        .expect("throughput trial");
    throughput.checksum_ok = all_checksums_ok;
    let latency = run_latency(name, producers, consumers, capacity, latency_per_worker);

    let mut sorted = latency.samples;
    sorted.sort_unstable();
    let p50 = percentile(&sorted, 0.50);
    let p99 = percentile(&sorted, 0.99);
    let p999 = percentile(&sorted, 0.999);
    let max = sorted.last().copied().unwrap_or(0);
    let throughput_ops_s = throughput.operations as f64 / throughput.elapsed.as_secs_f64();
    let memory_ratio = throughput.memory_bytes as f64 / throughput.slot_size_bytes as f64;

    ScenarioReport {
        name: name.to_owned(),
        producers,
        consumers,
        capacity,
        throughput_ops_s,
        throughput_elapsed_ms: throughput.elapsed.as_secs_f64() * 1000.0,
        latency_samples: sorted.len(),
        p50_ns: p50,
        p99_ns: p99,
        p999_ns: p999,
        max_ns: max,
        checksum_ok: throughput.checksum_ok && latency.checksum_ok,
        slot_size_bytes: throughput.slot_size_bytes,
        memory_bytes: throughput.memory_bytes,
        memory_ratio,
        throughput_pass: throughput_ops_s >= REQUIRED_THROUGHPUT_OPS_S,
        latency_pass: p99 < REQUIRED_P99_NS,
        memory_pass: memory_ratio <= REQUIRED_MEMORY_RATIO,
    }
}

fn correctness_checks() -> bool {
    let fifo = Queue::<u64>::new(4);
    for value in 0..4 {
        if fifo.push(value).is_err() || fifo.pop().ok() != Some(value) {
            return false;
        }
    }

    let closed = Queue::<u64>::new(2);
    if closed.push(1).is_err() {
        return false;
    }
    closed.close();
    if closed.push(2).is_ok() || closed.pop().ok() != Some(1) {
        return false;
    }
    if closed.pop() != Err(PopError::Closed) {
        return false;
    }

    let token = CancellationToken::new();
    token.cancel();
    if Queue::<u64>::new(1).pop_cancellable(&token) != Err(PopError::Cancelled) {
        return false;
    }

    let (sender, receiver) = bounded::<u64>(2);
    if sender.send(7).is_err() {
        return false;
    }
    drop(sender);
    if receiver.recv() != Ok(7) || receiver.recv() != Err(RecvError::Closed) {
        return false;
    }

    let queue = Arc::new(Queue::<u64>::new(32));
    let barrier = Arc::new(Barrier::new(4));
    let mut handles = Vec::new();
    for _ in 0..2 {
        let queue = queue.clone();
        let barrier = barrier.clone();
        handles.push(thread::spawn(move || {
            barrier.wait();
            for id in 0..20_000u64 {
                queue.push(id).unwrap();
            }
        }));
    }
    let received = Arc::new(Mutex::new(Vec::new()));
    for _ in 0..2 {
        let queue = queue.clone();
        let barrier = barrier.clone();
        let received = received.clone();
        handles.push(thread::spawn(move || {
            barrier.wait();
            let mut local = Vec::new();
            for _ in 0..20_000 {
                local.push(queue.pop().unwrap());
            }
            received.lock().unwrap().extend(local);
        }));
    }
    for handle in handles {
        handle.join().unwrap();
    }
    let mut values = received.lock().unwrap();
    values.sort_unstable();
    values.dedup();
    values.len() == 20_000 && values.first() == Some(&0) && values.last() == Some(&19_999)
}

fn bool_json(value: bool) -> &'static str {
    if value {
        "true"
    } else {
        "false"
    }
}

fn write_report(
    scenarios: &[ScenarioReport],
    correctness_passed: bool,
    passed: bool,
) -> std::io::Result<()> {
    let generated_at = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0);
    let cpus = std::thread::available_parallelism()
        .map(NonZeroUsize::get)
        .unwrap_or(0);

    let mut json = String::new();
    json.push_str("{\n");
    json.push_str(&format!("  \"generated_at_unix\": {generated_at},\n"));
    json.push_str(&format!("  \"cpu_threads\": {cpus},\n"));
    json.push_str("  \"implementation\": \"fixed-capacity FIFO MPMC sequence ring with capacity-one mutex slot\",\n");
    json.push_str("  \"criteria\": {\n");
    json.push_str(&format!(
        "    \"throughput_ops_s\": {REQUIRED_THROUGHPUT_OPS_S},\n"
    ));
    json.push_str(&format!("    \"p99_latency_ns\": {REQUIRED_P99_NS},\n"));
    json.push_str(&format!(
        "    \"memory_ratio_max\": {REQUIRED_MEMORY_RATIO}\n"
    ));
    json.push_str("  },\n");
    json.push_str(&format!(
        "  \"correctness_passed\": {},\n",
        bool_json(correctness_passed)
    ));
    json.push_str("  \"scenarios\": [\n");
    for (index, scenario) in scenarios.iter().enumerate() {
        let comma = if index + 1 == scenarios.len() {
            ""
        } else {
            ","
        };
        json.push_str("    {\n");
        json.push_str(&format!("      \"name\": \"{}\",\n", scenario.name));
        json.push_str(&format!("      \"producers\": {},\n", scenario.producers));
        json.push_str(&format!("      \"consumers\": {},\n", scenario.consumers));
        json.push_str(&format!("      \"capacity\": {},\n", scenario.capacity));
        json.push_str(&format!(
            "      \"throughput_ops_s\": {:.3},\n",
            scenario.throughput_ops_s
        ));
        json.push_str(&format!(
            "      \"throughput_elapsed_ms\": {:.3},\n",
            scenario.throughput_elapsed_ms
        ));
        json.push_str(&format!(
            "      \"latency_samples\": {},\n",
            scenario.latency_samples
        ));
        json.push_str(&format!("      \"p50_ns\": {},\n", scenario.p50_ns));
        json.push_str(&format!("      \"p99_ns\": {},\n", scenario.p99_ns));
        json.push_str(&format!("      \"p999_ns\": {},\n", scenario.p999_ns));
        json.push_str(&format!("      \"max_ns\": {},\n", scenario.max_ns));
        json.push_str(&format!(
            "      \"checksum_ok\": {},\n",
            bool_json(scenario.checksum_ok)
        ));
        json.push_str(&format!(
            "      \"slot_size_bytes\": {},\n",
            scenario.slot_size_bytes
        ));
        json.push_str(&format!(
            "      \"memory_bytes\": {},\n",
            scenario.memory_bytes
        ));
        json.push_str(&format!(
            "      \"memory_ratio_to_slot\": {:.4},\n",
            scenario.memory_ratio
        ));
        json.push_str(&format!(
            "      \"throughput_pass\": {},\n",
            bool_json(scenario.throughput_pass)
        ));
        json.push_str(&format!(
            "      \"latency_pass\": {},\n",
            bool_json(scenario.latency_pass)
        ));
        json.push_str(&format!(
            "      \"memory_pass\": {},\n",
            bool_json(scenario.memory_pass)
        ));
        json.push_str(&format!(
            "      \"passed\": {}\n",
            bool_json(scenario.passed())
        ));
        json.push_str(&format!("    }}{comma}\n"));
    }
    json.push_str("  ],\n");
    json.push_str(&format!("  \"passed\": {}\n", bool_json(passed)));
    json.push_str("}\n");

    let manifest_dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let output = manifest_dir.join("artifacts/acceptance-report.json");
    fs::create_dir_all(output.parent().expect("artifacts directory"))?;
    fs::write(&output, json)?;
    println!("wrote {}", output.display());
    Ok(())
}

fn main() {
    println!("Running correctness checks...");
    let correctness_passed = correctness_checks();
    println!("correctness: {correctness_passed}");

    let scenarios = vec![
        run_scenario("spsc_cap_1024", 1, 1, 1024, 2_000_000, 300_000),
        run_scenario("mpmc_4x4_cap_1024", 4, 4, 1024, 500_000, 100_000),
        run_scenario("mpmc_4x4_cap_64", 4, 4, 64, 500_000, 100_000),
        run_scenario("mpmc_8x8_cap_1024", 8, 8, 1024, 250_000, 100_000),
    ];

    println!(
        "\n{:<24} {:>12} {:>8} {:>8} {:>10} {:>8}",
        "scenario", "Mops/s", "p50ns", "p99ns", "p999ns", "memx"
    );
    for scenario in &scenarios {
        println!(
            "{:<24} {:>12.2} {:>8} {:>8} {:>10} {:>8.3} pass={}",
            scenario.name,
            scenario.throughput_ops_s / 1e6,
            scenario.p50_ns,
            scenario.p99_ns,
            scenario.p999_ns,
            scenario.memory_ratio,
            scenario.passed()
        );
    }

    let performance_passed = scenarios.iter().all(ScenarioReport::passed);
    let passed = correctness_passed && performance_passed;
    if let Err(error) = write_report(&scenarios, correctness_passed, passed) {
        eprintln!("failed to write report: {error}");
        std::process::exit(2);
    }

    if passed {
        println!("\nACCEPTANCE PASSED");
    } else {
        eprintln!("\nACCEPTANCE FAILED");
        std::process::exit(1);
    }
}
