use std::alloc::{GlobalAlloc, Layout, System};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Instant;

use delta_block_codec::{decode_i64, encode_chunked_with_stats_mode, EncodeStats, EncodingMode};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Pattern {
    Repeat,
    SmallDeltas,
    Rollback,
    LargeGaps,
    Mixed,
}

impl Pattern {
    fn name(self) -> &'static str {
        match self {
            Self::Repeat => "repeat",
            Self::SmallDeltas => "small_deltas",
            Self::Rollback => "rollback",
            Self::LargeGaps => "large_gaps",
            Self::Mixed => "mixed_random",
        }
    }

    fn parse(value: &str) -> Option<Self> {
        match value {
            "repeat" => Some(Self::Repeat),
            "small" | "small_deltas" => Some(Self::SmallDeltas),
            "rollback" => Some(Self::Rollback),
            "large" | "large_gaps" => Some(Self::LargeGaps),
            "mixed" | "mixed_random" => Some(Self::Mixed),
            "all" => None,
            _ => None,
        }
    }

    fn all() -> [Self; 5] {
        [
            Self::Repeat,
            Self::SmallDeltas,
            Self::Rollback,
            Self::LargeGaps,
            Self::Mixed,
        ]
    }
}

struct CountingAllocator {
    current: AtomicUsize,
    peak: AtomicUsize,
}

unsafe impl GlobalAlloc for CountingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc(layout);
        if !pointer.is_null() {
            let current = self.current.fetch_add(layout.size(), Ordering::Relaxed) + layout.size();
            self.peak.fetch_max(current, Ordering::Relaxed);
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        System.dealloc(pointer, layout);
        self.current.fetch_sub(layout.size(), Ordering::Relaxed);
    }
}

#[global_allocator]
static ALLOCATOR: CountingAllocator = CountingAllocator {
    current: AtomicUsize::new(0),
    peak: AtomicUsize::new(0),
};

struct Config {
    elements: usize,
    iterations: usize,
    warmup: usize,
    block_size: usize,
    patterns: Vec<Pattern>,
    json: Option<PathBuf>,
    required_gbps: f64,
    verify: bool,
    encoding: EncodingMode,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            elements: 8_000_000,
            iterations: 5,
            warmup: 1,
            block_size: delta_block_codec::DEFAULT_BLOCK_ELEMENTS,
            patterns: vec![Pattern::Repeat, Pattern::SmallDeltas, Pattern::Rollback],
            json: None,
            required_gbps: 2.0,
            verify: true,
            encoding: EncodingMode::Fast,
        }
    }
}

fn parse_args() -> Result<Config, String> {
    let mut config = Config::default();
    let mut args = std::env::args().skip(1);

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--elements" => {
                config.elements = args
                    .next()
                    .ok_or_else(|| "--elements requires a value".to_string())?
                    .parse()
                    .map_err(|error: std::num::ParseIntError| error.to_string())?;
            }
            "--iterations" => {
                config.iterations = args
                    .next()
                    .ok_or_else(|| "--iterations requires a value".to_string())?
                    .parse()
                    .map_err(|error: std::num::ParseIntError| error.to_string())?;
            }
            "--warmup" => {
                config.warmup = args
                    .next()
                    .ok_or_else(|| "--warmup requires a value".to_string())?
                    .parse()
                    .map_err(|error: std::num::ParseIntError| error.to_string())?;
            }
            "--block-size" => {
                config.block_size = args
                    .next()
                    .ok_or_else(|| "--block-size requires a value".to_string())?
                    .parse()
                    .map_err(|error: std::num::ParseIntError| error.to_string())?;
            }
            "--required-gbps" => {
                config.required_gbps = args
                    .next()
                    .ok_or_else(|| "--required-gbps requires a value".to_string())?
                    .parse()
                    .map_err(|error: std::num::ParseFloatError| error.to_string())?;
            }
            "--json" => {
                let path = args
                    .next()
                    .ok_or_else(|| "--json requires a path".to_string())?;
                config.json = Some(PathBuf::from(path));
            }
            "--pattern" => {
                let value = args
                    .next()
                    .ok_or_else(|| "--pattern requires a pattern name".to_string())?;
                if value == "all" {
                    config.patterns = Pattern::all().to_vec();
                } else {
                    let pattern = Pattern::parse(&value)
                        .ok_or_else(|| format!("unknown pattern: {value}"))?;
                    config.patterns = vec![pattern];
                }
            }
            "--no-verify" => config.verify = false,
            "--encoding" => {
                let value = args
                    .next()
                    .ok_or_else(|| "--encoding requires fast or varint".to_string())?;
                config.encoding = match value.as_str() {
                    "fast" | "fixed" => EncodingMode::Fast,
                    "varint" | "compact" => EncodingMode::Varint,
                    other => return Err(format!("unknown encoding: {other}")),
                };
            }
            "--help" | "-h" => {
                print_help();
                std::process::exit(0);
            }
            other => return Err(format!("unknown argument: {other}")),
        }
    }

    if config.elements == 0 || config.iterations == 0 || config.block_size == 0 {
        return Err("elements, iterations and block-size must be non-zero".to_string());
    }
    Ok(config)
}

fn print_help() {
    println!(
        "Usage: delta-block-bench [options]\n\
         Options:\n\
         --elements N       Number of i64 elements (default: 8000000)\n\
         --iterations N      Timed iterations (default: 5)\n\
         --warmup N          Warmup iterations (default: 1)\n\
         --block-size N      Elements per frame (default: 1048576)\n\
         --pattern NAME      repeat|small_deltas|rollback|large_gaps|mixed_random|all\n\
         (default: repeat, small_deltas, rollback)\n\
         --required-gbps F   Exit non-zero if median raw throughput is below F\n\
         --encoding MODE     fast (adaptive fixed width) or varint (compact)\n\
         --json PATH         Write machine-readable JSON result\n\
         --no-verify         Skip round-trip verification"
    );
}

fn generate(pattern: Pattern, count: usize) -> Vec<i64> {
    let mut values = Vec::with_capacity(count);
    match pattern {
        Pattern::Repeat => values.resize(count, 0x1234_5678_9abc_def0_i64),
        Pattern::SmallDeltas => {
            let mut current = 0i64;
            values.push(current);
            for index in 1..count {
                let delta = ((index.wrapping_mul(7) % 11) as i64) - 5;
                current = current.saturating_add(delta);
                values.push(current);
            }
        }
        Pattern::Rollback => {
            for index in 0..count {
                values.push(if index % 2 == 0 { 0 } else { 1 });
            }
        }
        Pattern::LargeGaps => {
            for index in 0..count {
                let value = match index % 4 {
                    0 => i64::MIN,
                    1 => i64::MAX,
                    2 => 0,
                    _ => i64::MAX - 1,
                };
                values.push(value);
            }
        }
        Pattern::Mixed => {
            let mut state = 0x9e37_79b9_7f4a_7c15u64;
            for _ in 0..count {
                state ^= state << 13;
                state ^= state >> 7;
                state ^= state << 17;
                values.push(state as i64);
            }
        }
    }
    values
}

#[derive(Debug)]
struct PatternResult {
    pattern: String,
    elements: usize,
    raw_bytes: u64,
    encoded_bytes: usize,
    median_seconds: f64,
    min_seconds: f64,
    median_gbps: f64,
    min_gbps: f64,
    memory_ratio: f64,
    roundtrip_ok: bool,
    stats: EncodeStats,
}

fn median(sorted: &[f64]) -> f64 {
    let middle = sorted.len() / 2;
    if sorted.len() % 2 == 1 {
        sorted[middle]
    } else {
        (sorted[middle - 1] + sorted[middle]) / 2.0
    }
}

fn run_pattern(pattern: Pattern, config: &Config) -> PatternResult {
    let values = generate(pattern, config.elements);
    let encode = || {
        encode_chunked_with_stats_mode::<i64>(&values, config.block_size, config.encoding)
            .map(|encoded| encoded.bytes)
    };

    for _ in 0..config.warmup {
        let encoded = encode().expect("warmup encode");
        if config.verify {
            let decoded = decode_i64(&encoded).expect("warmup decode");
            assert_eq!(decoded, values, "round-trip mismatch in {pattern:?}");
        }
        std::hint::black_box(encoded);
    }

    let baseline_allocated = ALLOCATOR.current.load(Ordering::Relaxed);
    ALLOCATOR.peak.store(baseline_allocated, Ordering::Relaxed);
    let memory_encoded = encode().expect("memory measurement encode");
    let peak_allocated = ALLOCATOR.peak.load(Ordering::Relaxed);
    let extra_peak = peak_allocated.saturating_sub(baseline_allocated);
    let memory_ratio = extra_peak as f64 / memory_encoded.len() as f64;
    let stats = encode_chunked_with_stats_mode::<i64>(&values, config.block_size, config.encoding)
        .expect("stats encode")
        .stats;
    drop(memory_encoded);

    let mut times = Vec::with_capacity(config.iterations);
    for _ in 0..config.iterations {
        let started = Instant::now();
        let encoded = encode().expect("timed encode");
        let elapsed = started.elapsed().as_secs_f64();
        std::hint::black_box(&encoded);
        times.push(elapsed);
        drop(encoded);
    }
    times.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));

    let median_seconds = median(&times);
    let min_seconds = times[0];
    let raw_bytes = (values.len() as u64).saturating_mul(std::mem::size_of::<i64>() as u64);
    let median_gbps = raw_bytes as f64 / median_seconds / 1_000_000_000.0;
    let min_gbps = raw_bytes as f64 / min_seconds / 1_000_000_000.0;
    let encoded_bytes = stats.encoded_bytes as usize;

    let roundtrip_ok = if config.verify {
        let encoded = encode().expect("final encode");
        let decoded = decode_i64(&encoded).expect("final decode");
        decoded == values
    } else {
        true
    };

    PatternResult {
        pattern: pattern.name().to_string(),
        elements: values.len(),
        raw_bytes,
        encoded_bytes,
        median_seconds,
        min_seconds,
        median_gbps,
        min_gbps,
        memory_ratio,
        roundtrip_ok,
        stats,
    }
}

fn write_json(path: &std::path::Path, config: &Config, results: &[PatternResult], pass: bool) {
    let mut json = String::new();
    json.push_str("{\n");
    json.push_str("  \"component\": \"delta-block-codec\",\n");
    json.push_str(&format!(
        "  \"status\": \"{}\",\n",
        if pass { "pass" } else { "fail" }
    ));
    json.push_str(&format!(
        "  \"required_median_gbps\": {},\n",
        config.required_gbps
    ));
    json.push_str(&format!("  \"elements\": {},\n", config.elements));
    json.push_str(&format!("  \"iterations\": {},\n", config.iterations));
    json.push_str(&format!("  \"warmup\": {},\n", config.warmup));
    json.push_str(&format!("  \"block_size\": {},\n", config.block_size));
    json.push_str("  \"patterns\": [\n");
    for (index, result) in results.iter().enumerate() {
        json.push_str("    {\n");
        json.push_str(&format!("      \"pattern\": \"{}\",\n", result.pattern));
        json.push_str(&format!("      \"elements\": {},\n", result.elements));
        json.push_str(&format!("      \"raw_bytes\": {},\n", result.raw_bytes));
        json.push_str(&format!(
            "      \"encoded_bytes\": {},\n",
            result.encoded_bytes
        ));
        json.push_str(&format!(
            "      \"median_seconds\": {:.9},\n",
            result.median_seconds
        ));
        json.push_str(&format!(
            "      \"min_seconds\": {:.9},\n",
            result.min_seconds
        ));
        json.push_str(&format!(
            "      \"median_gbps\": {:.3},\n",
            result.median_gbps
        ));
        json.push_str(&format!("      \"min_gbps\": {:.3},\n", result.min_gbps));
        json.push_str(&format!(
            "      \"memory_ratio_peak_to_encoded\": {:.4},\n",
            result.memory_ratio
        ));
        json.push_str(&format!(
            "      \"roundtrip_ok\": {},\n",
            result.roundtrip_ok
        ));
        json.push_str(&format!(
            "      \"duplicates\": {},\n",
            result.stats.duplicates
        ));
        json.push_str(&format!(
            "      \"decreases\": {},\n",
            result.stats.decreases
        ));
        json.push_str(&format!(
            "      \"max_delta_magnitude\": {},\n",
            result.stats.max_delta_magnitude
        ));
        json.push_str(&format!(
            "      \"passes_speed\": {}\n",
            result.median_gbps >= config.required_gbps
        ));
        json.push_str(if index + 1 == results.len() {
            "    }\n"
        } else {
            "    },\n"
        });
    }
    json.push_str("  ]\n}\n");

    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent).expect("create JSON output directory");
        }
    }
    fs::write(path, json).expect("write JSON result");
}

fn main() {
    let config = match parse_args() {
        Ok(config) => config,
        Err(error) => {
            eprintln!("argument error: {error}");
            print_help();
            std::process::exit(2);
        }
    };

    println!(
        "delta-block-bench: elements={} iterations={} warmup={} block_size={} encoding={:?} required={:.2} GB/s",
        config.elements, config.iterations, config.warmup, config.block_size,
        config.encoding, config.required_gbps
    );
    println!(
        "{:<16} {:>10} {:>12} {:>10} {:>10} {:>12} {:>8}",
        "pattern", "raw_MiB", "enc_MiB", "med_s", "med_GB/s", "min_GB/s", "mem/enc"
    );

    let mut results = Vec::with_capacity(config.patterns.len());
    for pattern in &config.patterns {
        let result = run_pattern(*pattern, &config);
        println!(
            "{:<16} {:>10.2} {:>12.2} {:>10.4} {:>10.3} {:>12.3} {:>8.3}",
            result.pattern,
            result.raw_bytes as f64 / 1_048_576.0,
            result.encoded_bytes as f64 / 1_048_576.0,
            result.median_seconds,
            result.median_gbps,
            result.min_gbps,
            result.memory_ratio,
        );
        if !result.roundtrip_ok {
            eprintln!("round-trip verification failed for {}", result.pattern);
            std::process::exit(1);
        }
        results.push(result);
    }

    let speed_pass = results
        .iter()
        .all(|result| result.median_gbps >= config.required_gbps);
    let memory_pass = results.iter().all(|result| result.memory_ratio <= 1.2);
    let correctness_pass = results.iter().all(|result| result.roundtrip_ok);
    let pass = speed_pass && memory_pass && correctness_pass;

    if let Some(path) = &config.json {
        write_json(path, &config, &results, pass);
        println!("wrote JSON result to {}", path.display());
    }

    if !correctness_pass {
        eprintln!("FAIL: round-trip correctness");
        std::process::exit(1);
    }
    if !memory_pass {
        eprintln!("FAIL: peak logical memory ratio exceeds 1.2");
        std::process::exit(1);
    }
    if !speed_pass {
        eprintln!(
            "FAIL: one or more patterns are below {:.2} GB/s median",
            config.required_gbps
        );
        std::process::exit(1);
    }
    println!("PASS: correctness, memory budget and throughput target");
}
