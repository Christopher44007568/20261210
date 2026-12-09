use std::process::ExitCode;

use bitbatch::benchmark::{run, BenchConfig, MEMORY_GATE, SPEED_GATE};
use bitbatch::Bitmap;

fn run_edge_smoke() {
    let empty = Bitmap::empty();
    assert!(empty.is_empty());
    assert_eq!(Bitmap::decode(&empty.encode()).unwrap(), empty);

    let left = Bitmap::from_ids([0, 1, 4095, 4096, 65_535, 65_536, u64::MAX - 1, u64::MAX]);
    let right = Bitmap::from_ids([1, 4096, 65_535, 65_537, u32::MAX as u64, u64::MAX]);
    let intersection = left.intersection(&right);
    assert_eq!(intersection.to_ids(), vec![1, 4096, 65_535, u64::MAX]);
    let roundtrip = Bitmap::decode(&left.encode()).unwrap();
    assert_eq!(roundtrip, left);
    assert!(Bitmap::decode(&[1, 2, 3]).is_err());
}

fn resident_kib() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        if let Some(value) = line.strip_prefix("VmRSS:") {
            let number = value.split_whitespace().next()?;
            return number.parse().ok();
        }
    }
    None
}

fn main() -> ExitCode {
    let quick = std::env::args().any(|argument| argument == "--quick");
    let config = if quick {
        BenchConfig::quick()
    } else {
        BenchConfig::default()
    };

    println!("========================================================================");
    println!("bitbatch acceptance — Rust hybrid block bitmap set component");
    println!("========================================================================");

    run_edge_smoke();
    println!("[PASS] edge_empty_extreme_and_serialization_smoke");

    let report = run(&config);
    report.print_human();

    let semantic_ok = report
        .operations
        .iter()
        .all(|operation| operation.exact_match);
    println!(
        "[{}] reference_equivalence_and_result_roundtrip",
        if semantic_ok { "PASS" } else { "FAIL" }
    );

    let speed_ok = report.passes_speed_gate(SPEED_GATE);
    println!(
        "[{}] throughput_gate_{:.0}x_min_observed_{:.2}x",
        if speed_ok { "PASS" } else { "FAIL" },
        SPEED_GATE,
        report.min_speedup()
    );

    let memory_ok = report.passes_memory_gate(MEMORY_GATE);
    println!(
        "[{}] memory_budget_result_le_{:.2}x_input_observed_{:.3}x",
        if memory_ok { "PASS" } else { "FAIL" },
        MEMORY_GATE,
        report.max_memory_ratio()
    );

    if let Some(rss_kib) = resident_kib() {
        let input_kib = report.input_memory_bytes as f64 / 1024.0;
        println!(
            "[INFO] process VmRSS={rss_kib} KiB; structural input bitmap storage={input_kib:.1} KiB"
        );
    }

    let json = serde_like_report(&report, speed_ok, memory_ok);
    let report_path = std::path::Path::new("artifacts/acceptance-report.json");
    if let Some(parent) = report_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    if let Err(error) = std::fs::write(report_path, json) {
        eprintln!("failed to write {}: {error}", report_path.display());
    } else {
        println!("report: {}", report_path.display());
    }

    if semantic_ok && speed_ok && memory_ok {
        println!("------------------------------------------------------------------------");
        println!("OVERALL: ALL GATES PASSED");
        ExitCode::SUCCESS
    } else {
        eprintln!("------------------------------------------------------------------------");
        eprintln!("OVERALL: ACCEPTANCE FAILED");
        ExitCode::FAILURE
    }
}

fn serde_like_report(
    report: &bitbatch::benchmark::BenchReport,
    speed_ok: bool,
    memory_ok: bool,
) -> String {
    format!(
        r#"{{"overall_passed":{},"speed_gate":{SPEED_GATE},"memory_gate":{MEMORY_GATE},"speed_passed":{},"memory_passed":{},"report":{}}}"#,
        speed_ok && memory_ok,
        speed_ok,
        memory_ok,
        report.to_json()
    )
}
