use dotstream::bench::run_benchmark;

#[test]
#[ignore = "release throughput and memory gate; run with --release -- --ignored"]
fn throughput_and_auxiliary_state_gate() {
    let report = run_benchmark(100_000_000, 65_536, 5, 100.0).expect("benchmark");
    assert!(
        report.throughput_passed,
        "best throughput {:.2} MB/s below 100 MB/s: {report:?}",
        report.best_mb_per_second
    );
    assert!(
        report.memory_passed,
        "peak RSS {} exceeds 1.5x input limit {}: {report:?}",
        report.peak_rss_bytes, report.state_limit_bytes
    );
    println!("{}", dotstream::bench::report_json(&report));
}
