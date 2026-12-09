use std::collections::HashSet;
use std::hint::black_box;
use std::time::{Duration, Instant};

use crate::reference;
use crate::Bitmap;

pub const SPEED_GATE: f64 = 12.0;
pub const MEMORY_GATE: f64 = 1.3;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Operation {
    Intersection,
    Union,
    Difference,
    ContainsBatch,
}

impl Operation {
    pub fn name(self) -> &'static str {
        match self {
            Operation::Intersection => "intersection",
            Operation::Union => "union",
            Operation::Difference => "difference",
            Operation::ContainsBatch => "contains_batch",
        }
    }
}

#[derive(Clone, Debug)]
pub struct BenchConfig {
    pub domain_bits: u32,
    pub left_density_permille: u32,
    pub right_density_permille: u32,
    pub warmup: usize,
    pub samples: usize,
}

impl Default for BenchConfig {
    fn default() -> Self {
        Self {
            domain_bits: 20,
            left_density_permille: 600,
            right_density_permille: 500,
            warmup: 3,
            samples: 15,
        }
    }
}

impl BenchConfig {
    pub fn quick() -> Self {
        Self {
            domain_bits: 18,
            left_density_permille: 600,
            right_density_permille: 500,
            warmup: 2,
            samples: 7,
        }
    }
}

#[derive(Clone, Debug)]
pub struct OperationReport {
    pub operation: String,
    pub bitmap_median_ns: u128,
    pub hash_median_ns: u128,
    pub speedup: f64,
    pub processed_elements: u64,
    pub bitmap_elements_per_second: f64,
    pub hash_elements_per_second: f64,
    pub exact_match: bool,
    pub result_len: u64,
    pub result_memory_bytes: Option<usize>,
    pub memory_ratio: Option<f64>,
}

#[derive(Clone, Debug)]
pub struct BenchReport {
    pub domain: u64,
    pub left_ids: usize,
    pub right_ids: usize,
    pub left_memory_bytes: usize,
    pub right_memory_bytes: usize,
    pub input_memory_bytes: usize,
    pub operations: Vec<OperationReport>,
}

impl BenchReport {
    pub fn min_speedup(&self) -> f64 {
        self.operations
            .iter()
            .map(|operation| operation.speedup)
            .fold(f64::INFINITY, f64::min)
    }

    pub fn max_memory_ratio(&self) -> f64 {
        self.operations
            .iter()
            .filter_map(|operation| operation.memory_ratio)
            .fold(0.0, f64::max)
    }

    pub fn passes_speed_gate(&self, threshold: f64) -> bool {
        self.operations
            .iter()
            .all(|operation| operation.exact_match && operation.speedup >= threshold)
    }

    pub fn passes_memory_gate(&self, threshold: f64) -> bool {
        self.operations
            .iter()
            .filter_map(|operation| operation.memory_ratio)
            .all(|ratio| ratio <= threshold)
    }

    pub fn print_human(&self) {
        println!(
            "workload domain={} left={} ids right={} ids input_bitmap={:.2} KiB",
            self.domain,
            self.left_ids,
            self.right_ids,
            self.input_memory_bytes as f64 / 1024.0
        );
        println!(
            "{:<18} {:>14} {:>14} {:>9} {:>12} {:>10} {:>8}",
            "operation", "bitmap_ms", "hash_ms", "speedup", "bitmap_Meps", "hash_Meps", "memory_x"
        );
        for operation in &self.operations {
            println!(
                "{:<18} {:>14.4} {:>14.4} {:>8.2}x {:>12.2} {:>10.2} {:>8}",
                operation.operation,
                operation.bitmap_median_ns as f64 / 1_000_000.0,
                operation.hash_median_ns as f64 / 1_000_000.0,
                operation.speedup,
                operation.bitmap_elements_per_second / 1_000_000.0,
                operation.hash_elements_per_second / 1_000_000.0,
                operation
                    .memory_ratio
                    .map(|ratio| format!("{ratio:.3}"))
                    .unwrap_or_else(|| "-".into())
            );
        }
        println!(
            "minimum speedup={:.2}x gate={SPEED_GATE:.1}x; maximum result/input memory ratio={:.3} gate={MEMORY_GATE:.2}x",
            self.min_speedup(),
            self.max_memory_ratio()
        );
    }

    pub fn to_json(&self) -> String {
        let operations = self
            .operations
            .iter()
            .map(|operation| {
                let memory_ratio = operation
                    .memory_ratio
                    .map(|value| format!("{value:.6}"))
                    .unwrap_or_else(|| "null".into());
                format!(
                    r#"{{"operation":"{}","bitmap_median_ns":{},"hash_median_ns":{},"speedup":{:.6},"processed_elements":{},"bitmap_elements_per_second":{:.3},"hash_elements_per_second":{:.3},"exact_match":{},"result_len":{},"result_memory_bytes":{},"memory_ratio":{}}}"#,
                    operation.operation,
                    operation.bitmap_median_ns,
                    operation.hash_median_ns,
                    operation.speedup,
                    operation.processed_elements,
                    operation.bitmap_elements_per_second,
                    operation.hash_elements_per_second,
                    operation.exact_match,
                    operation.result_len,
                    operation.result_memory_bytes
                        .map(|value| value.to_string())
                        .unwrap_or_else(|| "null".into()),
                    memory_ratio
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        format!(
            r#"{{"domain":{},"left_ids":{},"right_ids":{},"left_memory_bytes":{},"right_memory_bytes":{},"input_memory_bytes":{},"min_speedup":{:.6},"max_memory_ratio":{:.6},"operations":[{operations}]}}"#,
            self.domain,
            self.left_ids,
            self.right_ids,
            self.left_memory_bytes,
            self.right_memory_bytes,
            self.input_memory_bytes,
            self.min_speedup(),
            self.max_memory_ratio()
        )
    }
}

fn splitmix64(mut value: u64) -> u64 {
    value = value.wrapping_add(0x9e37_79b9_7f4a_7c15);
    let mut z = value;
    z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1333_111d);
    z ^ (z >> 31)
}

pub fn generate_sorted_pair(config: &BenchConfig) -> (Vec<u64>, Vec<u64>) {
    let domain = 1u64 << config.domain_bits;
    let mut left = Vec::new();
    let mut right = Vec::new();
    for id in 0..domain {
        let left_hash = splitmix64(id ^ 0x1234_5678_9abc_def0);
        if left_hash % 1000 < u64::from(config.left_density_permille) {
            left.push(id);
        }
        let right_hash = splitmix64(id ^ 0x0fed_cba9_8765_4321);
        if right_hash % 1000 < u64::from(config.right_density_permille) {
            right.push(id);
        }
    }
    (left, right)
}

fn median_duration(mut durations: Vec<Duration>) -> Duration {
    durations.sort_unstable();
    durations[durations.len() / 2]
}

fn measure<R, F>(warmup: usize, samples: usize, mut operation: F) -> Duration
where
    F: FnMut() -> R,
{
    for _ in 0..warmup {
        black_box(operation());
    }
    let mut durations = Vec::with_capacity(samples);
    for _ in 0..samples {
        let start = Instant::now();
        let result = operation();
        durations.push(start.elapsed());
        black_box(result);
    }
    median_duration(durations)
}

fn hash_intersection(left: &HashSet<u64>, right: &HashSet<u64>) -> HashSet<u64> {
    let (small, large) = if left.len() <= right.len() {
        (left, right)
    } else {
        (right, left)
    };
    small
        .iter()
        .filter(|id| large.contains(id))
        .copied()
        .collect()
}

fn hash_union(left: &HashSet<u64>, right: &HashSet<u64>) -> HashSet<u64> {
    let mut result = HashSet::with_capacity(left.len() + right.len());
    result.extend(left.iter().copied());
    result.extend(right.iter().copied());
    result
}

fn hash_difference(left: &HashSet<u64>, right: &HashSet<u64>) -> HashSet<u64> {
    left.iter()
        .filter(|id| !right.contains(id))
        .copied()
        .collect()
}

fn speedup(bitmap: Duration, hash: Duration) -> f64 {
    hash.as_secs_f64() / bitmap.as_secs_f64().max(f64::MIN_POSITIVE)
}

pub fn run(config: &BenchConfig) -> BenchReport {
    let (left_ids, right_ids) = generate_sorted_pair(config);
    let left = Bitmap::from_sorted_unique_ids(&left_ids).expect("generated left ids are sorted");
    let right = Bitmap::from_sorted_unique_ids(&right_ids).expect("generated right ids are sorted");
    let left_hash: HashSet<u64> = left_ids.iter().copied().collect();
    let right_hash: HashSet<u64> = right_ids.iter().copied().collect();

    let left_memory = left.memory_bytes();
    let right_memory = right.memory_bytes();
    let input_memory = left_memory + right_memory;
    let query_ids = &left_ids;

    let mut reports = Vec::new();

    let intersection = left.intersection(&right);
    let expected_intersection = reference::intersection_ids(&left_ids, &right_ids);
    assert_eq!(intersection.to_ids(), expected_intersection);
    let encoded = intersection.encode();
    assert_eq!(Bitmap::decode(&encoded).unwrap(), intersection);
    let bitmap_time = measure(config.warmup, config.samples, || left.intersection(&right));
    let hash_time = measure(config.warmup, config.samples, || {
        hash_intersection(&left_hash, &right_hash)
    });
    reports.push(make_report(
        Operation::Intersection,
        bitmap_time,
        hash_time,
        left_ids.len() + right_ids.len(),
        intersection.len(),
        Some(intersection.memory_bytes()),
        input_memory,
        true,
    ));

    let union = left.union(&right);
    let expected_union = reference::union_ids(&left_ids, &right_ids);
    assert_eq!(union.to_ids(), expected_union);
    let encoded = union.encode();
    assert_eq!(Bitmap::decode(&encoded).unwrap(), union);
    let bitmap_time = measure(config.warmup, config.samples, || left.union(&right));
    let hash_time = measure(config.warmup, config.samples, || {
        hash_union(&left_hash, &right_hash)
    });
    reports.push(make_report(
        Operation::Union,
        bitmap_time,
        hash_time,
        left_ids.len() + right_ids.len(),
        union.len(),
        Some(union.memory_bytes()),
        input_memory,
        true,
    ));

    let difference = left.difference(&right);
    let expected_difference = reference::difference_ids(&left_ids, &right_ids);
    assert_eq!(difference.to_ids(), expected_difference);
    let encoded = difference.encode();
    assert_eq!(Bitmap::decode(&encoded).unwrap(), difference);
    let bitmap_time = measure(config.warmup, config.samples, || left.difference(&right));
    let hash_time = measure(config.warmup, config.samples, || {
        hash_difference(&left_hash, &right_hash)
    });
    reports.push(make_report(
        Operation::Difference,
        bitmap_time,
        hash_time,
        left_ids.len() + right_ids.len(),
        difference.len(),
        Some(difference.memory_bytes()),
        input_memory,
        true,
    ));

    let bitmap_flags = left.contains_many_sorted(query_ids);
    let hash_flags: Vec<bool> = query_ids.iter().map(|id| left_hash.contains(id)).collect();
    assert_eq!(bitmap_flags.len(), hash_flags.len());
    assert!(bitmap_flags.iter().zip(&hash_flags).all(|(a, b)| a == b));
    let bitmap_time = measure(config.warmup, config.samples, || {
        left.contains_many_sorted(query_ids)
    });
    let hash_time = measure(config.warmup, config.samples, || {
        query_ids
            .iter()
            .map(|id| left_hash.contains(id))
            .collect::<Vec<bool>>()
    });
    reports.push(OperationReport {
        operation: Operation::ContainsBatch.name().to_owned(),
        bitmap_median_ns: bitmap_time.as_nanos(),
        hash_median_ns: hash_time.as_nanos(),
        speedup: speedup(bitmap_time, hash_time),
        processed_elements: query_ids.len() as u64,
        bitmap_elements_per_second: query_ids.len() as f64 / bitmap_time.as_secs_f64(),
        hash_elements_per_second: query_ids.len() as f64 / hash_time.as_secs_f64(),
        exact_match: true,
        result_len: bitmap_flags.iter().filter(|flag| **flag).count() as u64,
        result_memory_bytes: Some(bitmap_flags.capacity() * std::mem::size_of::<bool>()),
        memory_ratio: None,
    });

    BenchReport {
        domain: 1u64 << config.domain_bits,
        left_ids: left_ids.len(),
        right_ids: right_ids.len(),
        left_memory_bytes: left_memory,
        right_memory_bytes: right_memory,
        input_memory_bytes: input_memory,
        operations: reports,
    }
}

#[allow(clippy::too_many_arguments)]
fn make_report(
    operation: Operation,
    bitmap_time: Duration,
    hash_time: Duration,
    processed_elements: usize,
    result_len: u64,
    result_memory: Option<usize>,
    input_memory: usize,
    exact_match: bool,
) -> OperationReport {
    let ratio = result_memory.map(|memory| memory as f64 / input_memory as f64);
    OperationReport {
        operation: operation.name().to_owned(),
        bitmap_median_ns: bitmap_time.as_nanos(),
        hash_median_ns: hash_time.as_nanos(),
        speedup: speedup(bitmap_time, hash_time),
        processed_elements: processed_elements as u64,
        bitmap_elements_per_second: processed_elements as f64 / bitmap_time.as_secs_f64(),
        hash_elements_per_second: processed_elements as f64 / hash_time.as_secs_f64(),
        exact_match,
        result_len,
        result_memory_bytes: result_memory,
        memory_ratio: ratio,
    }
}
