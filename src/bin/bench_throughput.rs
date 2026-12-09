use contingency_merge_test::table::ContingencyTable;
use std::fs;
use std::hint::black_box;
use std::time::Instant;

struct BenchArgs {
    updates: u64,
    distinct_rows: u32,
    distinct_columns: u32,
    rounds: usize,
    seed: u64,
    workload: String,
    json: Option<String>,
}

fn main() {
    let args = parse_args();
    let mut timings = Vec::with_capacity(args.rounds);
    let mut throughputs = Vec::with_capacity(args.rounds);
    let mut final_pairs = 0_usize;
    let mut final_total = 0_u128;

    for round in 0..args.rounds {
        let mut table = ContingencyTable::with_capacity(
            args.distinct_rows as usize,
            args.distinct_columns as usize,
            ((args.distinct_rows as u64 * args.distinct_columns as u64).min(args.updates)) as usize,
        );
        let started = Instant::now();
        for index in 0..args.updates {
            let (row, column) = key_for(index, args.seed.wrapping_add(round as u64), &args);
            table
                .add(&row.to_string(), &column.to_string())
                .expect("count addition");
        }
        let elapsed = started.elapsed().as_secs_f64();
        black_box(&mut table);
        timings.push(elapsed);
        throughputs.push(args.updates as f64 / elapsed);
        final_pairs = table.nonzero_cell_count();
        final_total = table.total();
        eprintln!(
            "round {}/{}: {:.3} ms, {:.0} updates/s, pairs={}",
            round + 1,
            args.rounds,
            elapsed * 1000.0,
            args.updates as f64 / elapsed,
            final_pairs
        );
        drop(table);
    }

    let mut sorted_throughput = throughputs.clone();
    sorted_throughput.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let median_throughput = median(&sorted_throughput);
    let median_seconds = args.updates as f64 / median_throughput;
    let peak_rss_kb = read_peak_rss_kb();
    let passed = median_throughput >= 5_000_000.0;

    let report = format!(
        "{{\n  \"name\": \"contingency_update_throughput\",\n  \
          \"updates\": {},\n  \
          \"distinct_rows\": {},\n  \
          \"distinct_columns\": {},\n  \
          \"rounds\": {},\n  \
          \"seed\": {},\n  \
          \"workload\": \"{}\",\n  \
          \"timings_seconds\": [{}],\n  \
          \"throughput_per_second\": [{}],\n  \
          \"median_seconds\": {:.12},\n  \
          \"median_updates_per_second\": {:.3},\n  \
          \"min_updates_per_second\": {:.3},\n  \
          \"max_updates_per_second\": {:.3},\n  \
          \"observed_nonzero_pairs\": {},\n  \
          \"observed_total\": {},\n  \
          \"peak_rss_kb\": {},\n  \
          \"gate_updates_per_second\": 5000000,\n  \
          \"passed_gate\": {}\n}}\n",
        args.updates,
        args.distinct_rows,
        args.distinct_columns,
        args.rounds,
        args.seed,
        args.workload,
        timings
            .iter()
            .map(|value| format!("{value:.12}"))
            .collect::<Vec<_>>()
            .join(", "),
        throughputs
            .iter()
            .map(|value| format!("{value:.3}"))
            .collect::<Vec<_>>()
            .join(", "),
        median_seconds,
        median_throughput,
        sorted_throughput.first().copied().unwrap_or(0.0),
        sorted_throughput.last().copied().unwrap_or(0.0),
        final_pairs,
        final_total,
        peak_rss_kb.unwrap_or(0),
        passed
    );

    if let Some(path) = &args.json {
        fs::write(path, &report).expect("write benchmark JSON");
        println!("wrote {path}");
    }
    println!("{report}");
    if !passed {
        std::process::exit(1);
    }
}

fn key_for(index: u64, seed: u64, args: &BenchArgs) -> (u32, u32) {
    match args.workload.as_str() {
        "cyclic" => (
            (index % u64::from(args.distinct_rows)) as u32,
            (index % u64::from(args.distinct_columns)) as u32,
        ),
        "skewed" => {
            let hash = splitmix64(seed.wrapping_add(index.wrapping_mul(0x9e37_79b9_7f4a_7c15)));
            let row = (hash % u64::from(args.distinct_rows)) as u32;
            let column_hash = splitmix64(hash ^ seed.wrapping_mul(0xbf58_476d_1ce4_e5b9));
            let column = (column_hash % u64::from(args.distinct_columns)) as u32;
            (row, column)
        }
        _ => {
            let hash = splitmix64(seed.wrapping_add(index));
            let row = (hash % u64::from(args.distinct_rows)) as u32;
            let column = (splitmix64(hash ^ 0x9e37_79b9_7f4a_7c15)
                % u64::from(args.distinct_columns)) as u32;
            (row, column)
        }
    }
}

fn splitmix64(value: u64) -> u64 {
    let mut state = value.wrapping_add(0x9e37_79b9_7f4a_7c15);
    state = (state ^ (state >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    state = (state ^ (state >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    state ^ (state >> 31)
}

fn median(sorted: &[f64]) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    let middle = sorted.len() / 2;
    if sorted.len() % 2 == 1 {
        sorted[middle]
    } else {
        (sorted[middle - 1] + sorted[middle]) / 2.0
    }
}

fn read_peak_rss_kb() -> Option<u64> {
    let status = fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        if let Some(value) = line.strip_prefix("VmHWM:") {
            return value.trim().strip_suffix(" kB")?.trim().parse::<u64>().ok();
        }
    }
    None
}

fn parse_args() -> BenchArgs {
    let mut args = BenchArgs {
        updates: 10_000_000,
        distinct_rows: 512,
        distinct_columns: 512,
        rounds: 3,
        seed: 20261210,
        workload: "mixed".to_owned(),
        json: None,
    };
    let mut iterator = std::env::args().skip(1);
    while let Some(argument) = iterator.next() {
        let mut value = || iterator.next().expect("benchmark option requires a value");
        match argument.as_str() {
            "--updates" => args.updates = value().parse().expect("invalid --updates"),
            "--distinct-rows" => {
                args.distinct_rows = value().parse().expect("invalid --distinct-rows")
            }
            "--distinct-columns" => {
                args.distinct_columns = value().parse().expect("invalid --distinct-columns")
            }
            "--rounds" => args.rounds = value().parse().expect("invalid --rounds"),
            "--seed" => args.seed = value().parse().expect("invalid --seed"),
            "--workload" => args.workload = value(),
            "--json" => args.json = Some(value()),
            "--help" | "-h" => {
                println!("bench_throughput [--updates N] [--distinct-rows R] [--distinct-columns C] [--rounds K] [--seed S] [--workload mixed|cyclic|skewed] [--json PATH]");
                std::process::exit(0);
            }
            other => panic!("unknown benchmark option {other}"),
        }
    }
    args
}
