use rank_correlation::{F64RankSummary, OrderedF64};
use std::fs::File;
use std::io::Write;
use std::time::{Duration, Instant};

const TARGET_UPDATES_PER_SECOND: f64 = 5_000_000.0;

#[derive(Debug, Clone)]
struct BenchConfig {
    updates: u64,
    distinct_x: u64,
    distinct_y: u64,
    rounds: usize,
    seed: u64,
    workload: String,
    json_path: Option<String>,
}

impl Default for BenchConfig {
    fn default() -> Self {
        Self {
            updates: 10_000_000,
            distinct_x: 4_096,
            distinct_y: 4_096,
            rounds: 3,
            seed: 0x0144_2026_1210,
            workload: "mixed".to_owned(),
            json_path: None,
        }
    }
}

#[derive(Debug, Clone)]
struct RoundReport {
    round: usize,
    updates: u64,
    elapsed_seconds: f64,
    updates_per_second: f64,
    valid_count: u64,
    distinct_x: usize,
    distinct_y: usize,
    distinct_pairs: usize,
    rho: f64,
    status: &'static str,
    checksum: u64,
}

fn usage() -> ! {
    eprintln!(
        "Usage: bench_throughput [--updates N] [--distinct-x D] [--distinct-y D] \
         [--rounds R] [--seed S] [--workload mixed|tie|cyclic|unique] [--json PATH]"
    );
    std::process::exit(2);
}

fn parse_u64(value: &str, name: &str) -> u64 {
    value
        .parse::<u64>()
        .unwrap_or_else(|_| panic!("invalid {name}: {value:?}"))
}

fn parse_args() -> BenchConfig {
    let mut config = BenchConfig::default();
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--updates" => {
                config.updates = parse_u64(&args.next().expect("--updates needs value"), "updates");
            }
            "--distinct-x" => {
                config.distinct_x = parse_u64(
                    &args.next().expect("--distinct-x needs value"),
                    "distinct-x",
                );
            }
            "--distinct-y" => {
                config.distinct_y = parse_u64(
                    &args.next().expect("--distinct-y needs value"),
                    "distinct-y",
                );
            }
            "--rounds" => {
                config.rounds =
                    parse_u64(&args.next().expect("--rounds needs value"), "rounds") as usize;
            }
            "--seed" => config.seed = parse_u64(&args.next().expect("--seed needs value"), "seed"),
            "--workload" => config.workload = args.next().expect("--workload needs value"),
            "--json" => config.json_path = Some(args.next().expect("--json needs path")),
            "-h" | "--help" => {
                eprintln!("bench_throughput --updates 10000000 --distinct-x 4096 --distinct-y 4096 --rounds 3 --workload mixed --json artifacts/benchmark-report.json");
                std::process::exit(0);
            }
            other => panic!("unknown argument: {other}"),
        }
    }
    if config.rounds == 0 || config.updates == 0 {
        usage();
    }
    config
}

fn next_random(state: &mut u64) -> u64 {
    let mut value = *state;
    value = value.wrapping_add(0x9e37_79b9_7f4a_7c15);
    value = (value ^ (value >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    value = (value ^ (value >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    let result = value ^ (value >> 31);
    *state = value;
    result
}

fn coordinate(index: u64, state: &mut u64, distinct: u64, workload: &str, axis: u8) -> u64 {
    if distinct == 0 {
        return index;
    }
    match workload {
        "cyclic" => match axis {
            0 => index % distinct,
            _ => (index.wrapping_mul(37).wrapping_add(11)) % distinct,
        },
        "tie" => match axis {
            0 => index % distinct,
            _ => ((index / distinct) + index % distinct) % distinct,
        },
        "unique" => index % distinct.max(1),
        _ => {
            let random = next_random(state);
            if axis == 0 {
                random % distinct
            } else {
                (random >> 32) % distinct
            }
        }
    }
}

fn run_round(config: &BenchConfig, round: usize) -> RoundReport {
    let capacity = config.distinct_x.min(config.distinct_y).min(1_000_000) as usize;
    let mut summary = F64RankSummary::with_capacity(capacity);
    let mut state = config
        .seed
        .wrapping_add(round as u64 * 0x9e37_79b9_7f4a_7c15);

    let start = Instant::now();
    for index in 0..config.updates {
        let x_index = coordinate(index, &mut state, config.distinct_x, &config.workload, 0);
        let y_index = coordinate(index, &mut state, config.distinct_y, &config.workload, 1);
        let x = OrderedF64::new(x_index as f64).expect("integer index is finite");
        let y = OrderedF64::new(y_index as f64).expect("integer index is finite");
        summary.update(x, y);
    }
    let elapsed: Duration = start.elapsed();
    std::hint::black_box(&summary);

    let result = summary.result();
    let elapsed_seconds = elapsed.as_secs_f64();
    let throughput = config.updates as f64 / elapsed_seconds;
    let checksum = result
        .exact_cross_deviation
        .wrapping_add(result.exact_rank2_ss_x)
        .wrapping_add(result.exact_rank2_ss_y) as u64;

    println!(
        "round {round}: {throughput:.3} updates/s ({:.3} ms for {} updates), \
         distinct x/y/pairs={}/{}/{}, rho={:.12}, status={}",
        elapsed.as_secs_f64() * 1_000.0,
        config.updates,
        result.distinct_x,
        result.distinct_y,
        result.distinct_pairs,
        result.rho,
        result.status.as_str()
    );

    RoundReport {
        round,
        updates: config.updates,
        elapsed_seconds,
        updates_per_second: throughput,
        valid_count: result.valid_count,
        distinct_x: result.distinct_x,
        distinct_y: result.distinct_y,
        distinct_pairs: result.distinct_pairs,
        rho: result.rho,
        status: result.status.as_str(),
        checksum,
    }
}

fn median(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    if sorted.len() % 2 == 1 {
        sorted[sorted.len() / 2]
    } else {
        (sorted[sorted.len() / 2 - 1] + sorted[sorted.len() / 2]) / 2.0
    }
}

fn peak_rss_kb() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        if let Some(value) = line.strip_prefix("VmHWM:") {
            return value.split_whitespace().next()?.parse().ok();
        }
    }
    None
}

fn write_json(path: &str, config: &BenchConfig, rounds: &[RoundReport], median_throughput: f64) {
    if let Some(parent) = std::path::Path::new(path).parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let mut file = File::create(path).expect("create benchmark JSON");
    let meets = median_throughput >= TARGET_UPDATES_PER_SECOND;
    let rss = peak_rss_kb()
        .map(|value| value.to_string())
        .unwrap_or_else(|| "null".to_owned());
    let round_json = rounds
        .iter()
        .map(|round| {
            format!(
                "    {{\"round\": {}, \"updates\": {}, \"elapsed_seconds\": {:.9}, \
                 \"updates_per_second\": {:.3}, \"valid_count\": {}, \
                 \"distinct_x\": {}, \"distinct_y\": {}, \"distinct_pairs\": {}, \
                 \"rho\": {:.17}, \"status\": \"{}\", \"checksum\": {}}}",
                round.round,
                round.updates,
                round.elapsed_seconds,
                round.updates_per_second,
                round.valid_count,
                round.distinct_x,
                round.distinct_y,
                round.distinct_pairs,
                round.rho,
                round.status,
                round.checksum
            )
        })
        .collect::<Vec<_>>()
        .join(",\n");

    let json = format!(
        r#"{{
  "schema": "rank-correlation-bench/1",
  "target_updates_per_second": {TARGET},
  "meets_target": {meets},
  "median_updates_per_second": {median:.6},
  "peak_rss_kb": {rss},
  "config": {{
    "updates": {updates},
    "distinct_x": {dx},
    "distinct_y": {dy},
    "rounds": {rounds_count},
    "seed": {seed},
    "workload": "{workload}"
  }},
  "rounds": [
{round_json}
  ]
}}"#,
        TARGET = TARGET_UPDATES_PER_SECOND,
        meets = meets,
        median = median_throughput,
        rss = rss,
        updates = config.updates,
        dx = config.distinct_x,
        dy = config.distinct_y,
        rounds_count = config.rounds,
        seed = config.seed,
        workload = config.workload,
        round_json = round_json,
    );
    file.write_all(json.as_bytes())
        .expect("write benchmark JSON");
    writeln!(file).expect("write newline");
}

fn main() {
    let config = parse_args();
    let rounds: Vec<RoundReport> = (0..config.rounds)
        .map(|round| run_round(&config, round))
        .collect();
    let median_throughput = median(
        &rounds
            .iter()
            .map(|round| round.updates_per_second)
            .collect::<Vec<_>>(),
    );
    println!("median throughput: {median_throughput:.3} updates/s");
    println!(
        "target {TARGET_UPDATES_PER_SECOND:.0} updates/s: {}",
        if median_throughput >= TARGET_UPDATES_PER_SECOND {
            "PASS"
        } else {
            "FAIL"
        }
    );

    if let Some(path) = &config.json_path {
        write_json(path, &config, &rounds, median_throughput);
        println!("wrote {path}");
    }

    if median_throughput < TARGET_UPDATES_PER_SECOND {
        std::process::exit(1);
    }
}
