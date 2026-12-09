use std::path::Path;
use std::process::ExitCode;

use rectsum2d::benchmark::{
    run, BenchConfig, BUILD_SPEEDUP_GATE, MEMORY_GATE, QUERY_QPS_GATE,
};
use rectsum2d::core::{PrefixTable, Rect};
use rectsum2d::reference::naive_rect_sum;

fn check(condition: bool, label: &str, failures: &mut Vec<String>) {
    println!("[{}] {label}", if condition { "PASS" } else { "FAIL" });
    if !condition {
        failures.push(label.to_owned());
    }
}

fn edge_smoke() -> bool {
    let mut failures = Vec::new();

    // Exact i128 widening for sums that cross both i64 boundaries.
    let overflow_data = vec![i64::MAX, i64::MAX, i64::MIN, i64::MIN];
    let overflow = PrefixTable::build_i64(&overflow_data, 2, 2).unwrap();
    check(
        overflow.accumulator_width() == 16,
        "overflow_matrix_selects_i128_prefix",
        &mut failures,
    );
    let full = Rect::new(0, 0, 2, 2);
    let expected_full: i128 = 2 * i64::MAX as i128 + 2 * i64::MIN as i128;
    check(
        overflow.query_one_i128(full).unwrap() == expected_full,
        "overflow_full_region_matches_exact_reference",
        &mut failures,
    );
    check(
        overflow
            .query_batch_i64(&[Rect::new(0, 0, 1, 2)], &mut [0_i64])
            .is_err(),
        "i64_query_rejects_out_of_range_result",
        &mut failures,
    );
    let positive_overflow = Rect::new(0, 0, 1, 2);
    check(
        overflow.query_one_i128(positive_overflow).unwrap()
            == 2 * i64::MAX as i128,
        "positive_overflow_rectangle_exact",
        &mut failures,
    );
    let negative_overflow = Rect::new(1, 0, 2, 2);
    check(
        overflow.query_one_i128(negative_overflow).unwrap()
            == 2 * i64::MIN as i128,
        "negative_overflow_rectangle_exact",
        &mut failures,
    );

    // Empty and equal-boundary rectangles are zero, including swapped pairs.
    let small_data = vec![1_i64, 2, 3, 4, 5, 6];
    let small = PrefixTable::build_i64(&small_data, 2, 3).unwrap();
    for rect in [
        Rect::new(1, 1, 1, 2),
        Rect::new(0, 2, 0, 2),
        Rect::new(2, 0, 2, 3),
        Rect::new(1, 0, 1, 0),
    ] {
        check(
            small.query_one_i128(rect).unwrap() == 0,
            &format!("empty_rectangle_{rect:?}"),
            &mut failures,
        );
    }

    // Coordinate exchange must canonicalize to the same closed-cell set under
    // the documented half-open boundary convention.
    let a = Rect::new(0, 0, 2, 3);
    let swapped = Rect::new(2, 3, 0, 0);
    check(
        small.query_one_i128(a).unwrap() == 21
            && small.query_one_i128(swapped).unwrap() == 21,
        "coordinate_exchange_preserves_sum",
        &mut failures,
    );

    // Inclusive cell indices map to the correct half-open boundary, including
    // the last matrix row/column.
    let inclusive_full = Rect::new(0, 0, 1, 2).inclusive_cells().unwrap();
    check(
        small.query_one_i128(inclusive_full).unwrap() == 21,
        "inclusive_full_boundary_maps_to_half_open",
        &mut failures,
    );
    let last_cell = Rect::new(1, 2, 1, 2).inclusive_cells().unwrap();
    check(
        small.query_one_i128(last_cell).unwrap() == 6,
        "inclusive_last_cell_boundary",
        &mut failures,
    );

    // Odd dimensions and odd tail blocks exercise padded strides and epilogues.
    for (rows, cols) in [(1_u32, 1_u32), (1, 33), (33, 1), (33, 17), (1001, 1003)] {
        let mut data = Vec::with_capacity(rows as usize * cols as usize);
        let mut seed = 0x1234_5678_u64 ^ (u64::from(rows) << 16) ^ u64::from(cols);
        for _ in 0..rows as usize * cols as usize {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            data.push((seed as i64 & 0xffff) - 32_768);
        }
        let table = PrefixTable::build_i64(&data, rows, cols).unwrap();
        let rects = vec![
            Rect::new(0, 0, rows as i32, cols as i32),
            Rect::new(0, 0, 1, 1),
            Rect::new(rows as i32 - 1, cols as i32 - 1, rows as i32, cols as i32),
            Rect::new(
                rows as i32 / 2,
                cols as i32 / 2,
                (rows as i32 / 2 + 7).min(rows as i32),
                (cols as i32 / 2 + 11).min(cols as i32),
            ),
        ];
        let mut results = vec![0_i128; rects.len()];
        table.query_batch_i128(&rects, &mut results).unwrap();
        for (rect, actual) in rects.iter().zip(results) {
            let expected = naive_rect_sum(&data, cols, *rect);
            check(
                actual == expected,
                &format!("odd_tail_reference_{rows}x{cols}_{rect:?}"),
                &mut failures,
            );
        }
    }

    failures.is_empty()
}

fn option_value(arguments: &[String], name: &str) -> Option<String> {
    let mut index = 0;
    while index < arguments.len() {
        if arguments[index] == name {
            return arguments.get(index + 1).cloned();
        }
        if let Some(value) = arguments[index].strip_prefix(&format!("{name}=")) {
            return Some(value.to_owned());
        }
        index += 1;
    }
    None
}

fn main() -> ExitCode {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let quick = arguments.iter().any(|argument| argument == "--quick");
    let config = if quick {
        BenchConfig::quick()
    } else {
        BenchConfig::default()
    };

    println!("========================================================================");
    println!("rectsum2d acceptance — exact 2D prefix and batch rectangle queries");
    println!("========================================================================");

    let semantic_edges = edge_smoke();
    println!(
        "[{}] edge_overflow_swap_boundary_odd_tail_smoke",
        if semantic_edges { "PASS" } else { "FAIL" }
    );

    let report = run(&config);
    report.print_human();

    let semantic_random = report.differential_matches;
    let speed_ok = report.speed_gate_passed();
    let build_ok = report.build_gate_passed();
    let memory_ok = report.memory_gate_passed();
    let overall = semantic_edges && semantic_random && speed_ok && build_ok && memory_ok;

    println!(
        "[{}] high_precision_differential_reference",
        if semantic_random { "PASS" } else { "FAIL" }
    );
    println!(
        "[{}] query_throughput_gate_{:.0}_qps_observed_median_max_{:.2}_M_qps",
        if speed_ok { "PASS" } else { "FAIL" },
        QUERY_QPS_GATE,
        report.fastest_median_qps() / 1_000_000.0
    );
    if let Some(compare) = &report.compare {
        println!(
            "[{}] build_vs_per_query_accumulation_gate_{:.0}x_end_to_end_{:.2}x_build_only_{:.2}x",
            if build_ok { "PASS" } else { "FAIL" },
            BUILD_SPEEDUP_GATE,
            compare.end_to_end_speedup,
            compare.build_speedup
        );
    } else {
        println!("[FAIL] build comparison missing");
    }
    println!(
        "[{}] peak_memory_gate_{:.2}_x_all_input_and_result_observed_{:.3}_x",
        if memory_ok { "PASS" } else { "FAIL" },
        MEMORY_GATE,
        report.memory_ratio_all_io
    );
    println!(
        "[INFO] supplementary RSS/matrix+result ratio={:.3}; component prefix overhead={:.3}",
        report.memory_ratio_matrix_result, report.component_overhead_ratio
    );

    let report_path = option_value(&arguments, "--report")
        .unwrap_or_else(|| "artifacts/acceptance-report.json".to_owned());
    if let Some(parent) = Path::new(&report_path).parent() {
        if !parent.as_os_str().is_empty() {
            let _ = std::fs::create_dir_all(parent);
        }
    }
    let json = format!(
        r#"{{"overall_passed":{overall},"query_qps_gate":{QUERY_QPS_GATE},"build_speedup_gate":{BUILD_SPEEDUP_GATE},"memory_gate":{MEMORY_GATE},"semantic_edges_passed":{semantic_edges},"differential_passed":{semantic_random},"query_speed_passed":{speed_ok},"build_speed_passed":{build_ok},"memory_passed":{memory_ok},"report":{report_json}}}"#,
        overall = overall,
        semantic_edges = semantic_edges,
        semantic_random = semantic_random,
        speed_ok = speed_ok,
        build_ok = build_ok,
        memory_ok = memory_ok,
        report_json = report.to_json()
    );
    if let Err(error) = std::fs::write(&report_path, json) {
        eprintln!("failed to write {report_path}: {error}");
        return ExitCode::FAILURE;
    }
    println!("acceptance report: {report_path}");

    if overall {
        println!("------------------------------------------------------------------------");
        println!("OVERALL: ALL ACCEPTANCE GATES PASSED");
        ExitCode::SUCCESS
    } else {
        eprintln!("------------------------------------------------------------------------");
        eprintln!("OVERALL: ACCEPTANCE FAILED");
        ExitCode::FAILURE
    }
}
