use ordered_stream_merge::{
    HeapChunkMerger, MergeOptions, MultiWayMerger, ParallelMergeOptions, ParallelMultiWayMerger,
    Record, RunHeapMerger, VecBlockSource,
};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

#[derive(Default)]
struct TrackingAllocator {
    live: AtomicU64,
    peak: AtomicU64,
}

unsafe impl std::alloc::GlobalAlloc for TrackingAllocator {
    unsafe fn alloc(&self, layout: std::alloc::Layout) -> *mut u8 {
        let pointer = std::alloc::System.alloc(layout);
        if !pointer.is_null() {
            let size = layout.size() as u64;
            let live = self.live.fetch_add(size, Ordering::AcqRel) + size;
            self.peak.fetch_max(live, Ordering::AcqRel);
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: std::alloc::Layout) {
        self.live.fetch_sub(layout.size() as u64, Ordering::AcqRel);
        std::alloc::System.dealloc(pointer, layout);
    }
}

#[global_allocator]
static TRACKING_ALLOCATOR: TrackingAllocator = TrackingAllocator {
    live: AtomicU64::new(0),
    peak: AtomicU64::new(0),
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Workload {
    Random,
    Tie,
    Shared,
    Ranges,
}

impl Workload {
    fn parse(value: &str) -> Result<Self, String> {
        match value {
            "random" => Ok(Self::Random),
            "tie" => Ok(Self::Tie),
            "shared" => Ok(Self::Shared),
            "ranges" => Ok(Self::Ranges),
            other => Err(format!("unknown workload {other}")),
        }
    }
    fn name(self) -> &'static str {
        match self {
            Self::Random => "random",
            Self::Tie => "high_tie",
            Self::Shared => "shared_sequence",
            Self::Ranges => "source_ranges",
        }
    }
}

#[derive(Clone, Debug)]
struct Config {
    sources: usize,
    items_per_source: usize,
    block_size: usize,
    chunk_size: usize,
    rounds: usize,
    seed: u64,
    workload: Workload,
    engine: String,
    threads: usize,
    json: Option<PathBuf>,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            sources: 100,
            items_per_source: 20_000,
            block_size: 1_024,
            chunk_size: 65_536,
            rounds: 5,
            seed: 20261210,
            workload: Workload::Random,
            engine: "round".to_string(),
            threads: 8,
            json: None,
        }
    }
}

fn splitmix64(state: &mut u64) -> u64 {
    *state = state.wrapping_add(0x9e37_79b9_7f4a_7c15);
    let mut z = *state;
    z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    z ^ (z >> 31)
}

type Item = Record<i64, u64>;
type WorkloadData = Vec<Vec<Vec<Item>>>;

fn build_workload(config: &Config, seed_offset: u64) -> WorkloadData {
    let mut data = Vec::with_capacity(config.sources);
    let mut master_rng = config
        .seed
        .wrapping_add(seed_offset)
        .wrapping_mul(0x9e37_79b9_7f4a_7c15)
        ^ 0x243f_6a88_85a3_08d3;
    for source in 0..config.sources {
        let source_seed =
            splitmix64(&mut master_rng) ^ (source as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15);
        let mut rng = source_seed;
        let mut records = Vec::with_capacity(config.items_per_source);
        for local in 0..config.items_per_source {
            let key = match config.workload {
                Workload::Random => (splitmix64(&mut rng) % 1_000_000_000) as i64,
                Workload::Tie => (splitmix64(&mut rng) % 64) as i64,
                Workload::Shared => local as i64,
                Workload::Ranges => {
                    (source as i64 * 2_000_000) + (splitmix64(&mut rng) % 2_000_000) as i64
                }
            };
            let value = ((source as u64) << 32) | local as u64;
            records.push(Record::new(key, value));
        }
        records.sort_unstable_by(|left, right| {
            left.key.cmp(&right.key).then(left.value.cmp(&right.value))
        });

        let mut blocks = Vec::new();
        let mut start = 0;
        while start < records.len() {
            let end = (start + config.block_size).min(records.len());
            blocks.push(records[start..end].to_vec());
            start = end;
        }
        data.push(blocks);
    }
    data
}

fn checksum_chunk(
    chunk: &[ordered_stream_merge::MergedItem<Item>],
    checksum: &mut u64,
    count: &mut u64,
) {
    for record in chunk {
        *checksum = checksum
            .wrapping_add(record.item.key as u64)
            .wrapping_add(record.item.value)
            .wrapping_add(record.source as u64)
            .wrapping_add(record.sequence);
        *count += 1;
    }
}

fn run_round(data: WorkloadData, chunk_size: usize) -> (u64, u64) {
    let sources = data.into_iter().map(VecBlockSource::new).collect();
    let mut merger = MultiWayMerger::new(sources, MergeOptions { chunk_size });
    let mut checksum = 0_u64;
    let mut count = 0_u64;
    while let Some(chunk) = merger.next_round() {
        checksum_chunk(&chunk, &mut checksum, &mut count);
    }
    (checksum, count)
}

fn run_batch(data: WorkloadData, chunk_size: usize) -> (u64, u64) {
    let sources = data.into_iter().map(VecBlockSource::new).collect();
    let mut merger = MultiWayMerger::new(sources, MergeOptions { chunk_size });
    let mut checksum = 0_u64;
    let mut count = 0_u64;
    loop {
        let chunk = merger.next_batch(chunk_size);
        if chunk.is_empty() {
            break;
        }
        checksum_chunk(&chunk, &mut checksum, &mut count);
    }
    (checksum, count)
}

fn run_runheap(data: WorkloadData, chunk_size: usize) -> (u64, u64) {
    let sources = data.into_iter().map(VecBlockSource::new).collect();
    let mut merger = RunHeapMerger::new(sources, chunk_size);
    let mut checksum = 0_u64;
    let mut count = 0_u64;
    loop {
        let chunk = merger.next_batch(chunk_size);
        if chunk.is_empty() {
            break;
        }
        checksum_chunk(&chunk, &mut checksum, &mut count);
    }
    (checksum, count)
}

fn run_parallel(data: WorkloadData, chunk_size: usize, threads: usize) -> (u64, u64) {
    let sources = data.into_iter().map(VecBlockSource::new).collect();
    let mut merger = ParallelMultiWayMerger::new(
        sources,
        ParallelMergeOptions {
            threads,
            group_chunk: chunk_size,
            channel_capacity: 2,
        },
    );
    let mut checksum = 0_u64;
    let mut count = 0_u64;
    loop {
        let chunk = merger.next_batch(chunk_size);
        if chunk.is_empty() {
            break;
        }
        checksum_chunk(&chunk, &mut checksum, &mut count);
    }
    (checksum, count)
}

fn run_heap(data: WorkloadData, chunk_size: usize) -> (u64, u64) {
    let sources = data.into_iter().map(VecBlockSource::new).collect();
    let mut merger = HeapChunkMerger::new(sources, chunk_size);
    let mut checksum = 0_u64;
    let mut count = 0_u64;
    loop {
        let chunk = merger.next_chunk(chunk_size);
        if chunk.is_empty() {
            break;
        }
        checksum_chunk(&chunk, &mut checksum, &mut count);
    }
    (checksum, count)
}

fn median(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(|left, right| left.partial_cmp(right).unwrap_or(std::cmp::Ordering::Equal));
    sorted[sorted.len() / 2]
}

fn parse_args() -> Result<Config, String> {
    let mut config = Config::default();
    let raw: Vec<String> = std::env::args().skip(1).collect();
    let mut index = 0;
    while index < raw.len() {
        let flag = raw[index].as_str();
        let value = raw
            .get(index + 1)
            .ok_or_else(|| format!("missing value for {flag}"))?;
        match flag {
            "--sources" => {
                config.sources = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--items-per-source" => {
                config.items_per_source = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--block-size" => {
                config.block_size = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--chunk-size" => {
                config.chunk_size = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--rounds" => {
                config.rounds = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--seed" => {
                config.seed = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--workload" => config.workload = Workload::parse(value)?,
            "--engine" => config.engine = value.clone(),
            "--threads" => {
                config.threads = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--json" => config.json = Some(PathBuf::from(value)),
            other => return Err(format!("unknown argument: {other}")),
        }
        index += 2;
    }
    config.sources = config.sources.max(1);
    config.items_per_source = config.items_per_source.max(1);
    config.block_size = config.block_size.max(1);
    config.chunk_size = config.chunk_size.max(1);
    config.rounds = config.rounds.max(1);
    config.threads = config.threads.max(1);
    Ok(config)
}

fn benchmark_mode<F>(
    config: &Config,
    mode: &str,
    optimized_runner: F,
) -> Result<serde_lite::Value, String>
where
    F: Fn(WorkloadData, usize) -> (u64, u64),
{
    // Warm-up and differential check on identical deterministic data.
    let warm_optimized = optimized_runner(build_workload(config, 0), config.chunk_size);
    let warm_baseline = run_heap(build_workload(config, 0), config.chunk_size);
    if warm_optimized != warm_baseline {
        return Err(format!(
            "checksum mismatch: optimized={warm_optimized:?}, heap={warm_baseline:?}"
        ));
    }

    let mut times_ms = Vec::with_capacity(config.rounds);
    let mut checksum = 0_u64;
    let mut count = 0_u64;
    for round in 0..config.rounds {
        let data = build_workload(config, round as u64 + 1);
        let started = Instant::now();
        let result = optimized_runner(data, config.chunk_size);
        let elapsed = started.elapsed();
        times_ms.push(elapsed.as_secs_f64() * 1_000.0);
        checksum = result.0;
        count = result.1;
    }
    let median_ms = median(&times_ms);
    let total_items = (config.sources * config.items_per_source) as u64;
    if count != total_items {
        return Err(format!(
            "count mismatch: got {count}, expected {total_items}"
        ));
    }
    Ok(serde_lite::Value::Object(vec![
        ("mode", serde_lite::Value::String(mode.to_string())),
        (
            "times_ms",
            serde_lite::Value::Array(
                times_ms
                    .into_iter()
                    .map(serde_lite::Value::Number)
                    .collect(),
            ),
        ),
        ("median_ms", serde_lite::Value::Number(median_ms)),
        (
            "throughput_items_per_s",
            serde_lite::Value::Number(total_items as f64 / (median_ms / 1_000.0)),
        ),
        ("checksum", serde_lite::Value::Number(checksum as f64)),
        ("count", serde_lite::Value::Number(count as f64)),
        (
            "peak_heap_bytes",
            serde_lite::Value::Number(TRACKING_ALLOCATOR.peak.load(Ordering::Acquire) as f64),
        ),
    ]))
}

mod serde_lite {
    pub enum Value {
        String(String),
        Number(f64),
        Array(Vec<Value>),
        Object(Vec<(&'static str, Value)>),
    }

    impl Value {
        pub fn to_json(&self) -> String {
            match self {
                Self::String(value) => {
                    format!("\"{}\"", value.replace('\\', "\\\\").replace('"', "\\\""))
                }
                Self::Number(value) => {
                    if value.is_finite() {
                        format!("{value:.6}")
                    } else {
                        "null".to_string()
                    }
                }
                Self::Array(values) => {
                    format!(
                        "[{}]",
                        values
                            .iter()
                            .map(Self::to_json)
                            .collect::<Vec<_>>()
                            .join(",")
                    )
                }
                Self::Object(fields) => {
                    let body = fields
                        .iter()
                        .map(|(key, value)| format!("\"{key}\":{}", value.to_json()))
                        .collect::<Vec<_>>()
                        .join(",");
                    format!("{{{body}}}")
                }
            }
        }
    }
}

fn main() {
    if let Err(error) = run() {
        eprintln!("bench_merge: {error}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), String> {
    let config = parse_args()?;
    let baseline = benchmark_mode(&config, "heap_item_by_item", run_heap)?;
    let engine_name = config.engine.clone();
    let optimized = if engine_name == "parallel" {
        let threads = config.threads;
        benchmark_mode(&config, "optimized_parallel", move |data, chunk_size| {
            run_parallel(data, chunk_size, threads)
        })?
    } else {
        let optimized_runner: fn(WorkloadData, usize) -> (u64, u64) = match engine_name.as_str() {
            "round" => run_round,
            "batch" => run_batch,
            "runheap" => run_runheap,
            "heap" => run_heap,
            other => return Err(format!("unknown engine {other}")),
        };
        benchmark_mode(
            &config,
            &format!("optimized_{engine_name}"),
            optimized_runner,
        )?
    };

    let baseline_ms = match &baseline {
        serde_lite::Value::Object(fields) => fields
            .iter()
            .find(|(key, _)| *key == "median_ms")
            .and_then(|(_, value)| match value {
                serde_lite::Value::Number(number) => Some(*number),
                _ => None,
            })
            .ok_or("missing baseline median")?,
        _ => return Err("bad baseline report".into()),
    };
    let optimized_ms = match &optimized {
        serde_lite::Value::Object(fields) => fields
            .iter()
            .find(|(key, _)| *key == "median_ms")
            .and_then(|(_, value)| match value {
                serde_lite::Value::Number(number) => Some(*number),
                _ => None,
            })
            .ok_or("missing optimized median")?,
        _ => return Err("bad optimized report".into()),
    };
    let speedup = baseline_ms / optimized_ms;
    let current_block_bytes =
        config.sources * config.block_size.max(1) * std::mem::size_of::<Item>();
    let peak_heap = TRACKING_ALLOCATOR.peak.load(Ordering::Acquire);

    let report = serde_lite::Value::Object(vec![
        (
            "schema",
            serde_lite::Value::String("ordered-stream-merge-benchmark/v1".into()),
        ),
        (
            "generated_at_unix",
            serde_lite::Value::Number(
                SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .map(|d| d.as_secs_f64())
                    .unwrap_or(0.0),
            ),
        ),
        (
            "config",
            serde_lite::Value::Object(vec![
                ("sources", serde_lite::Value::Number(config.sources as f64)),
                (
                    "items_per_source",
                    serde_lite::Value::Number(config.items_per_source as f64),
                ),
                (
                    "total_items",
                    serde_lite::Value::Number((config.sources * config.items_per_source) as f64),
                ),
                (
                    "block_size",
                    serde_lite::Value::Number(config.block_size as f64),
                ),
                (
                    "chunk_size",
                    serde_lite::Value::Number(config.chunk_size as f64),
                ),
                ("rounds", serde_lite::Value::Number(config.rounds as f64)),
                ("seed", serde_lite::Value::Number(config.seed as f64)),
                (
                    "workload",
                    serde_lite::Value::String(config.workload.name().into()),
                ),
                ("engine", serde_lite::Value::String(config.engine.clone())),
                ("threads", serde_lite::Value::Number(config.threads as f64)),
            ]),
        ),
        ("baseline", baseline),
        ("optimized", optimized),
        (
            "comparison",
            serde_lite::Value::Object(vec![
                ("speedup_median", serde_lite::Value::Number(speedup)),
                ("speedup_gate", serde_lite::Value::Number(4.0)),
                (
                    "speed_passed",
                    serde_lite::Value::Number(if speedup >= 4.0 { 1.0 } else { 0.0 }),
                ),
                (
                    "current_block_bytes_estimate",
                    serde_lite::Value::Number(current_block_bytes as f64),
                ),
                (
                    "tracking_peak_heap_bytes",
                    serde_lite::Value::Number(peak_heap as f64),
                ),
            ]),
        ),
    ]);
    let json = report.to_json();
    println!("{json}");
    if let Some(path) = &config.json {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        fs::write(path, format!("{json}\n")).map_err(|e| e.to_string())?;
    }
    Ok(())
}
