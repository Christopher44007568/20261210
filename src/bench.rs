use crate::error::DotError;
use crate::model::CountSink;
use crate::parser::DotParser;
use std::time::Instant;

#[derive(Debug, Clone)]
pub struct RunMeasurement {
    pub bytes: u64,
    pub seconds: f64,
    pub mb_per_second: f64,
    pub nodes: u64,
    pub edges: u64,
    pub events: u64,
    pub parser_state_high_water: usize,
}

#[derive(Debug, Clone)]
pub struct BenchReport {
    pub target_bytes: u64,
    pub chunk_size: usize,
    pub runs: u32,
    pub measurements: Vec<RunMeasurement>,
    pub best_mb_per_second: f64,
    pub median_mb_per_second: f64,
    pub peak_rss_bytes: u64,
    pub parser_state_high_water: usize,
    pub state_limit_bytes: u64,
    pub throughput_gate_mb_s: f64,
    pub throughput_passed: bool,
    pub memory_ratio: f64,
    pub memory_passed: bool,
}

pub fn workload_chunk(chunk_size: usize) -> Vec<u8> {
    let pattern = b"n000000 [label=\"node { ( ) } \\\"escaped\\\"\", color=\"#ff0000\", shape=box];\n\
                    a000000:p1:e -> b000000:2 [label=\"edge // not a comment { }\", weight=3];\n\
                    subgraph cluster_0 { c000000 [style=filled,label=\"sub { }\"]; c000000 -> d000000:west; }\n\
                    /* block comment with { [ ( ) and \"quotes\" */\n";
    let size = chunk_size.max(1);
    let mut chunk = Vec::with_capacity(size);
    while chunk.len() + pattern.len() <= size {
        chunk.extend_from_slice(pattern);
    }
    chunk.resize(size, b' ');
    chunk
}

pub fn read_peak_rss_bytes() -> u64 {
    let Ok(status) = std::fs::read_to_string("/proc/self/status") else {
        return 0;
    };
    for line in status.lines() {
        if let Some(value) = line.strip_prefix("VmHWM:") {
            let Some(number) = value.split_whitespace().next() else {
                continue;
            };
            if let Ok(kib) = number.parse::<u64>() {
                return kib * 1024;
            }
        }
    }
    0
}

fn median(values: &mut [f64]) -> f64 {
    values.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let len = values.len();
    if len == 0 {
        0.0
    } else if len % 2 == 1 {
        values[len / 2]
    } else {
        (values[len / 2 - 1] + values[len / 2]) / 2.0
    }
}

pub fn run_benchmark(
    target_bytes: u64,
    chunk_size: usize,
    runs: u32,
    gate_mb_s: f64,
) -> Result<BenchReport, DotError> {
    let chunk = workload_chunk(chunk_size);
    let mut measurements = Vec::with_capacity(runs as usize);
    let mut state_high_water = 0usize;

    for _ in 0..runs.max(1) {
        let mut parser = DotParser::new(CountSink::default());
        let start = Instant::now();
        while parser.bytes_seen() < target_bytes {
            parser.feed(&chunk)?;
            state_high_water = state_high_water.max(parser.retained_state_bytes());
        }
        let bytes = parser.bytes_seen();
        let sink = parser.finish()?;
        let seconds = start.elapsed().as_secs_f64();
        let mb_per_second = bytes as f64 / seconds / 1_000_000.0;
        measurements.push(RunMeasurement {
            bytes,
            seconds,
            mb_per_second,
            nodes: sink.nodes,
            edges: sink.edges,
            events: sink.events,
            parser_state_high_water: state_high_water,
        });
    }

    let mut speeds: Vec<f64> = measurements.iter().map(|m| m.mb_per_second).collect();
    let best = speeds.iter().copied().fold(0.0_f64, f64::max);
    let median_speed = median(&mut speeds);
    let peak_rss = read_peak_rss_bytes();
    let input_bytes = measurements
        .first()
        .map(|m| m.bytes)
        .unwrap_or(target_bytes);
    let state_limit = input_bytes.saturating_mul(3) / 2;
    let memory_ratio = if input_bytes == 0 {
        0.0
    } else {
        peak_rss as f64 / input_bytes as f64
    };

    Ok(BenchReport {
        target_bytes,
        chunk_size: chunk.len(),
        runs: runs.max(1),
        measurements,
        best_mb_per_second: best,
        median_mb_per_second: median_speed,
        peak_rss_bytes: peak_rss,
        parser_state_high_water: state_high_water,
        state_limit_bytes: state_limit,
        throughput_gate_mb_s: gate_mb_s,
        throughput_passed: best >= gate_mb_s,
        memory_ratio,
        memory_passed: peak_rss == 0 || peak_rss <= state_limit,
    })
}

pub fn report_json(report: &BenchReport) -> String {
    let runs: Vec<String> = report
        .measurements
        .iter()
        .map(|m| {
            format!(
                "{{\"bytes\":{},\"seconds\":{:.6},\"mb_per_second\":{:.3},\"nodes\":{},\"edges\":{},\"events\":{},\"parser_state_high_water\":{}}}",
                m.bytes,
                m.seconds,
                m.mb_per_second,
                m.nodes,
                m.edges,
                m.events,
                m.parser_state_high_water
            )
        })
        .collect();
    format!(
        "{{\"format\":\"dotstream-benchmark\",\"target_bytes\":{},\"chunk_size\":{},\"runs\":{},\"measurements\":[{}],\"best_mb_per_second\":{:.3},\"median_mb_per_second\":{:.3},\"peak_rss_bytes\":{},\"parser_state_high_water\":{},\"state_limit_bytes\":{},\"memory_ratio\":{:.4},\"throughput_gate_mb_s\":{:.1},\"throughput_passed\":{},\"memory_passed\":{}}}",
        report.target_bytes,
        report.chunk_size,
        report.runs,
        runs.join(","),
        report.best_mb_per_second,
        report.median_mb_per_second,
        report.peak_rss_bytes,
        report.parser_state_high_water,
        report.state_limit_bytes,
        report.memory_ratio,
        report.throughput_gate_mb_s,
        report.throughput_passed,
        report.memory_passed
    )
}
