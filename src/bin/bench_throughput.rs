//! Throughput gate for the estimator update hot path.
//!
//! Each round builds a fresh fixed-capacity estimator and feeds `--records`
//! events through the same keyed ingest path used by the CLI (including
//! 128-bit fingerprint derivation for the representative string-id case and
//! open-addressing dedup). Emits one JSON object on stdout.

use std::time::Instant;

use rate_interval::estimator::{Config, Estimator};
use rate_interval::hash::{fingerprint_bytes, splitmix64};

struct BenchArgs {
    records: u64,
    slots: usize,
    rounds: usize,
    unique: u64,
}

fn parse_args() -> BenchArgs {
    let mut args = BenchArgs {
        records: 10_000_000,
        slots: 1 << 22,
        rounds: 5,
        unique: 1_500_000,
    };
    let mut iter = std::env::args().skip(1);
    while let Some(arg) = iter.next() {
        let value = iter.next().unwrap_or_default();
        match arg.as_str() {
            "--records" => args.records = value.parse().unwrap(),
            "--slots" => args.slots = value.parse().unwrap(),
            "--rounds" => args.rounds = value.parse().unwrap(),
            "--unique" => args.unique = value.parse().unwrap(),
            other => {
                eprintln!("unknown bench argument {other}");
                std::process::exit(2);
            }
        }
    }
    args
}

fn run_round(records: u64, slots: usize, unique: u64) -> (f64, u64, u64, usize) {
    let mut est = Estimator::new(Config {
        confidence: 0.95,
        prior_alpha: 1.0,
        prior_beta: 1.0,
        dedup_slots: slots,
    })
    .expect("bench config valid");

    let weights = [1.0_f64, 0.5, 2.5, 1.0e6, 1.0e12];
    let start = Instant::now();
    for index in 0..records {
        let id = index % unique;
        // Representative string-id path: hash the canonical id bytes.
        let key = fingerprint_bytes(&id.to_le_bytes());
        let success = splitmix64(index) & 1 == 0;
        let weight = weights[(index % weights.len() as u64) as usize];
        let result = est.ingest_key(key, success, weight);
        assert_ne!(
            result,
            rate_interval::estimator::IngestResult::TableFull,
            "bench dedup table overflow"
        );
    }
    let elapsed = start.elapsed();
    let elapsed_secs = elapsed.as_secs_f64();
    let rps = records as f64 / elapsed_secs;
    let report = est.report();
    (
        rps,
        est.unique_events(),
        report.state_checksum,
        report.snapshot_bytes,
    )
}

fn median(values: &mut [f64]) -> f64 {
    values.sort_by(|a, b| a.partial_cmp(b).unwrap());
    values[values.len() / 2]
}

fn main() {
    let args = parse_args();
    let mut round_rps = Vec::with_capacity(args.rounds);
    let mut last_checksum = 0u64;
    let mut unique_seen = 0u64;
    let mut state_bytes = 0usize;

    for round in 0..args.rounds {
        let (rps, unique, checksum, bytes) = run_round(args.records, args.slots, args.unique);
        eprintln!("round {round}: {rps:.0} records/s (unique={unique}, checksum={checksum:016x})");
        round_rps.push(rps);
        last_checksum = checksum;
        unique_seen = unique;
        state_bytes = bytes;
    }

    let median_rps = median(&mut round_rps);
    let min_rps = round_rps.iter().cloned().fold(f64::INFINITY, f64::min);
    let gate_threshold = 5_000_000.0;
    let pass = median_rps >= gate_threshold;

    let rounds_json: Vec<String> = round_rps.iter().map(|r| format!("{r:.3}")).collect();
    println!(
        r#"{{"bench":"update-hot-path","records":{},"rounds_rps":[{}],"median_rps":{:.3},"min_rps":{:.3},"gate_threshold_rps":{},"gate_passed":{},"unique_events":{},"state_checksum":"{:016x}","snapshot_bytes":{},"fixed_memory_note":"dedup table and accumulators allocated once; state size independent of record count"}}"#,
        args.records,
        rounds_json.join(","),
        median_rps,
        min_rps,
        gate_threshold as u64,
        pass,
        unique_seen,
        last_checksum,
        state_bytes
    );
    if !pass {
        eprintln!("throughput gate failed: median {median_rps:.0} < 5_000_000");
        std::process::exit(1);
    }
}
