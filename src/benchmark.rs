use std::time::Instant;

use crate::core::PrefixTable;
use crate::core::Rect;
use crate::reference::naive_rect_sum;

pub const QUERY_QPS_GATE: f64 = 50_000_000.0;
pub const BUILD_SPEEDUP_GATE: f64 = 20.0;
pub const MEMORY_GATE: f64 = 1.2;

#[derive(Clone, Debug)]
pub struct Rng {
    state: u64,
}

impl Rng {
    pub fn new(seed: u64) -> Self {
        Self {
            state: seed | 1,
        }
    }

    pub fn next_u64(&mut self) -> u64 {
        let mut x = self.state;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.state = x;
        x
    }

    pub fn next_u32(&mut self) -> u32 {
        (self.next_u64() >> 32) as u32
    }

    pub fn bounded(&mut self, limit: u32) -> u32 {
        if limit <= 1 {
            return 0;
        }
        (self.next_u64() % u64::from(limit)) as u32
    }

    pub fn signed_small(&mut self) -> i64 {
        i64::from(self.next_u32() & 0xffff) - 32_768
    }
}

#[derive(Clone, Debug)]
pub struct BenchConfig {
    pub quick: bool,
    pub cache_dimension: u32,
    pub large_dimension: u32,
    pub cache_queries: usize,
    pub large_queries: usize,
    pub wide_queries: usize,
    pub memory_queries: usize,
    pub compare_queries: usize,
    pub repetitions: usize,
}

impl Default for BenchConfig {
    fn default() -> Self {
        Self {
            quick: false,
            cache_dimension: 1024,
            large_dimension: 4096,
            cache_queries: 5_000_000,
            large_queries: 1_000_000,
            wide_queries: 1_000_000,
            memory_queries: 20_000_000,
            compare_queries: 16_384,
            repetitions: 7,
        }
    }
}

impl BenchConfig {
    pub fn quick() -> Self {
        Self {
            quick: true,
            cache_dimension: 512,
            large_dimension: 1024,
            cache_queries: 200_000,
            large_queries: 100_000,
            wide_queries: 100_000,
            memory_queries: 2_000_000,
            compare_queries: 1_024,
            repetitions: 3,
        }
    }
}

#[derive(Clone, Debug)]
pub struct QueryMeasurement {
    pub name: String,
    pub queries: usize,
    pub median_ns: u64,
    pub min_ns: u64,
    pub median_qps: f64,
    pub max_qps: f64,
}

#[derive(Clone, Debug)]
pub struct BuildMeasurement {
    pub name: String,
    pub cells: usize,
    pub median_ns: u64,
    pub cells_per_second: f64,
}

#[derive(Clone, Debug)]
pub struct CompareMeasurement {
    pub rectangles: usize,
    pub visited_cells: u64,
    pub naive_ns: u64,
    pub prefix_build_ns: u64,
    pub comparison_build_ns: u64,
    pub prefix_query_ns: u64,
    pub build_speedup: f64,
    pub end_to_end_speedup: f64,
}

#[derive(Clone, Debug)]
pub struct BenchReport {
    pub query_measurements: Vec<QueryMeasurement>,
    pub build_measurements: Vec<BuildMeasurement>,
    pub compare: Option<CompareMeasurement>,
    pub peak_rss_bytes: u64,
    pub matrix_bytes: usize,
    pub rectangle_bytes: usize,
    pub result_bytes: usize,
    pub prefix_bytes: usize,
    pub all_input_and_result_bytes: usize,
    pub matrix_and_result_bytes: usize,
    pub memory_ratio_all_io: f64,
    pub memory_ratio_matrix_result: f64,
    pub component_overhead_ratio: f64,
    pub differential_matches: bool,
}

pub fn resident_high_water_bytes() -> Option<u64> {
    let status = std::fs::read_to_string("/proc/self/status").ok()?;
    for line in status.lines() {
        if let Some(value) = line.strip_prefix("VmHWM:") {
            let kib = value.trim().split_whitespace().next()?.parse::<u64>().ok()?;
            return Some(kib * 1024);
        }
    }
    None
}

fn random_rect(rng: &mut Rng, rows: u32, cols: u32) -> Rect {
    let y0 = rng.bounded(rows + 1) as i32;
    let y1 = rng.bounded(rows + 1) as i32;
    let x0 = rng.bounded(cols + 1) as i32;
    let x1 = rng.bounded(cols + 1) as i32;
    Rect::new(y0, x0, y1, x1).canonical_half_open()
}

fn large_area_rect(rng: &mut Rng, rows: u32, cols: u32) -> Rect {
    let y0 = rng.bounded(rows) as i32;
    let x0 = rng.bounded(cols) as i32;
    let max_height = (rows / 2).max(1);
    let max_width = (cols / 2).max(1);
    let height = 1 + rng.bounded(max_height);
    let width = 1 + rng.bounded(max_width);
    let y1 = (y0 + height as i32).min(rows as i32);
    let x1 = (x0 + width as i32).min(cols as i32);
    Rect::new(y0, x0, y1, x1)
}

fn make_matrix(rng: &mut Rng, rows: u32, cols: u32) -> Vec<i64> {
    let len = rows as usize * cols as usize;
    (0..len).map(|_| rng.signed_small()).collect()
}

fn measure_i64_query(
    name: &str,
    table: &PrefixTable,
    rects: &[Rect],
    repetitions: usize,
) -> QueryMeasurement {
    let mut output = vec![0_i64; rects.len()];
    let mut samples = Vec::with_capacity(repetitions);
    for _ in 0..repetitions {
        let start = Instant::now();
        table.query_batch_i64(rects, &mut output).expect("query must succeed");
        samples.push(start.elapsed().as_nanos() as u64);
    }
    std::hint::black_box(&mut output);
    samples.sort_unstable();
    let median_ns = samples[samples.len() / 2];
    let min_ns = samples[0];
    let count = rects.len() as f64;
    QueryMeasurement {
        name: name.to_owned(),
        queries: rects.len(),
        median_ns,
        min_ns,
        median_qps: count / (median_ns as f64 / 1_000_000_000.0),
        max_qps: count / (min_ns as f64 / 1_000_000_000.0),
    }
}

fn measure_i128_query(
    name: &str,
    table: &PrefixTable,
    rects: &[Rect],
    repetitions: usize,
) -> QueryMeasurement {
    let mut output = vec![0_i128; rects.len()];
    let mut samples = Vec::with_capacity(repetitions);
    for _ in 0..repetitions {
        let start = Instant::now();
        table.query_batch_i128(rects, &mut output).expect("query must succeed");
        samples.push(start.elapsed().as_nanos() as u64);
    }
    std::hint::black_box(&mut output);
    samples.sort_unstable();
    let median_ns = samples[samples.len() / 2];
    let min_ns = samples[0];
    let count = rects.len() as f64;
    QueryMeasurement {
        name: name.to_owned(),
        queries: rects.len(),
        median_ns,
        min_ns,
        median_qps: count / (median_ns as f64 / 1_000_000_000.0),
        max_qps: count / (min_ns as f64 / 1_000_000_000.0),
    }
}

fn measure_i64_query_parallel(
    name: &str,
    table: &PrefixTable,
    rects: &[Rect],
    repetitions: usize,
) -> QueryMeasurement {
    let mut output = vec![0_i64; rects.len()];
    let mut samples = Vec::with_capacity(repetitions);
    for _ in 0..repetitions {
        let start = Instant::now();
        table
            .query_batch_i64_parallel(rects, &mut output)
            .expect("parallel query must succeed");
        samples.push(start.elapsed().as_nanos() as u64);
    }
    std::hint::black_box(&mut output);
    samples.sort_unstable();
    let median_ns = samples[samples.len() / 2];
    let min_ns = samples[0];
    let count = rects.len() as f64;
    QueryMeasurement {
        name: name.to_owned(),
        queries: rects.len(),
        median_ns,
        min_ns,
        median_qps: count / (median_ns as f64 / 1_000_000_000.0),
        max_qps: count / (min_ns as f64 / 1_000_000_000.0),
    }
}

fn measure_build(data: &[i64], rows: u32, cols: u32, repetitions: usize) -> BuildMeasurement {
    let mut samples = Vec::with_capacity(repetitions);
    for _ in 0..repetitions {
        let start = Instant::now();
        let table = PrefixTable::build_i64(data, rows, cols).expect("build must succeed");
        samples.push(start.elapsed().as_nanos() as u64);
        let prefix_bytes = table.prefix_bytes();
        std::hint::black_box(prefix_bytes);
        std::hint::black_box(table);
    }
    samples.sort_unstable();
    let median_ns = samples[samples.len() / 2];
    let cells = rows as usize * cols as usize;
    BuildMeasurement {
        name: format!("prefix_build_i64_{rows}x{cols}"),
        cells,
        median_ns,
        cells_per_second: cells as f64 / (median_ns as f64 / 1_000_000_000.0),
    }
}

fn differential_check() -> bool {
    let mut rng = Rng::new(0x517a_2d4f_9b1c_0e77);
    for dimension in [1u32, 2, 3, 5, 31, 33, 63, 65, 127, 129, 257] {
        let rows = dimension;
        let cols = dimension + if dimension % 2 == 0 { 1 } else { 2 };
        let data = make_matrix(&mut rng, rows, cols);
        let table = PrefixTable::build_i64(&data, rows, cols).unwrap();
        for _ in 0..256 {
            let rect = random_rect(&mut rng, rows, cols);
            let expected = naive_rect_sum(&data, cols, rect);
            let actual = table.query_one_i128(rect).unwrap();
            if expected != actual {
                eprintln!(
                    "differential mismatch {rows}x{cols} {rect:?}: expected {expected}, got {actual}"
                );
                return false;
            }
        }
    }
    true
}

pub fn run(config: &BenchConfig) -> BenchReport {
    let mut rng = Rng::new(0x9e37_79b9_7f4a_7c15);
    let differential_matches = differential_check();

    let cache_rows = config.cache_dimension;
    let cache_cols = config.cache_dimension + 1;
    let cache_data = make_matrix(&mut rng, cache_rows, cache_cols);
    let cache_table = PrefixTable::build_i64(&cache_data, cache_rows, cache_cols).unwrap();
    let cache_rects: Vec<Rect> = (0..config.cache_queries)
        .map(|_| random_rect(&mut rng, cache_rows, cache_cols))
        .collect();
    let cache_measurement = measure_i64_query(
        "cache_resident_random_half_open_i64",
        &cache_table,
        &cache_rects,
        config.repetitions,
    );

    let wide_rects: Vec<Rect> = (0..config.wide_queries)
        .map(|_| random_rect(&mut rng, cache_rows, cache_cols))
        .collect();
    let wide_measurement = measure_i128_query(
        "cache_resident_random_half_open_i128",
        &cache_table,
        &wide_rects,
        config.repetitions,
    );
    drop(wide_rects);
    drop(cache_rects);
    drop(cache_table);
    drop(cache_data);

    let large_rows = config.large_dimension;
    let large_cols = config.large_dimension;
    let large_data = make_matrix(&mut rng, large_rows, large_cols);
    let large_table = PrefixTable::build_i64(&large_data, large_rows, large_cols).unwrap();
    let large_rects: Vec<Rect> = (0..config.large_queries)
        .map(|_| random_rect(&mut rng, large_rows, large_cols))
        .collect();
    let large_measurement = measure_i64_query(
        "large_matrix_random_half_open_i64",
        &large_table,
        &large_rects,
        config.repetitions,
    );
    let large_parallel_measurement = measure_i64_query_parallel(
        "large_matrix_random_half_open_i64_parallel",
        &large_table,
        &large_rects,
        config.repetitions,
    );
    let build_measurement = measure_build(&large_data, large_rows, large_cols, config.repetitions);

    let compare_rects: Vec<Rect> = (0..config.compare_queries)
        .map(|_| large_area_rect(&mut rng, large_rows, large_cols))
        .collect();
    let visited_cells: u64 = compare_rects
        .iter()
        .map(|rect| {
            let rect = rect.canonical_half_open();
            (rect.y1 - rect.y0) as u64 * (rect.x1 - rect.x0) as u64
        })
        .sum();
    let naive_start = Instant::now();
    for rect in &compare_rects {
        let _ = naive_rect_sum(&large_data, large_cols, *rect);
    }
    let naive_ns = naive_start.elapsed().as_nanos() as u64;

    let build_start = Instant::now();
    let compare_table =
        PrefixTable::build_i64(&large_data, large_rows, large_cols).unwrap();
    let comparison_build_ns = build_start.elapsed().as_nanos() as u64;
    let mut compare_output = vec![0_i64; compare_rects.len()];
    let query_start = Instant::now();
    compare_table
        .query_batch_i64(&compare_rects, &mut compare_output)
        .unwrap();
    let prefix_query_ns = query_start.elapsed().as_nanos() as u64;
    std::hint::black_box(&compare_output);

    let compare = CompareMeasurement {
        rectangles: compare_rects.len(),
        visited_cells,
        naive_ns,
        // The gate uses the repeated median build measurement rather than one
        // scheduler-sensitive allocation sample.
        prefix_build_ns: build_measurement.median_ns,
        comparison_build_ns,
        prefix_query_ns,
        build_speedup: naive_ns as f64 / build_measurement.median_ns.max(1) as f64,
        end_to_end_speedup: naive_ns as f64
            / (build_measurement.median_ns + prefix_query_ns).max(1) as f64,
    };
    drop(compare_output);
    drop(compare_table);
    drop(compare_rects);
    drop(large_rects);
    drop(large_table);
    drop(large_data);

    // Dedicated memory batch: keep all caller-visible inputs and results live.
    let memory_rows = config.cache_dimension;
    let memory_cols = config.cache_dimension;
    let memory_data = make_matrix(&mut rng, memory_rows, memory_cols);
    let memory_table = PrefixTable::build_i64(&memory_data, memory_rows, memory_cols).unwrap();
    let memory_rects: Vec<Rect> = (0..config.memory_queries)
        .map(|_| random_rect(&mut rng, memory_rows, memory_cols))
        .collect();
    let mut memory_output = vec![0_i64; config.memory_queries];
    memory_table
        .query_batch_i64(&memory_rects, &mut memory_output)
        .unwrap();
    std::hint::black_box(&memory_output);

    let matrix_bytes = memory_data.len() * std::mem::size_of::<i64>();
    let rectangle_bytes = memory_rects.len() * std::mem::size_of::<Rect>();
    let result_bytes = memory_output.len() * std::mem::size_of::<i64>();
    let prefix_bytes = memory_table.prefix_bytes();
    let all_input_and_result_bytes = matrix_bytes + rectangle_bytes + result_bytes;
    let matrix_and_result_bytes = matrix_bytes + result_bytes;
    let peak_rss_bytes = resident_high_water_bytes().unwrap_or(0);

    BenchReport {
        query_measurements: vec![
            cache_measurement,
            wide_measurement,
            large_measurement,
            large_parallel_measurement,
        ],
        build_measurements: vec![build_measurement],
        compare: Some(compare),
        peak_rss_bytes,
        matrix_bytes,
        rectangle_bytes,
        result_bytes,
        prefix_bytes,
        all_input_and_result_bytes,
        matrix_and_result_bytes,
        memory_ratio_all_io: peak_rss_bytes as f64 / all_input_and_result_bytes as f64,
        memory_ratio_matrix_result: peak_rss_bytes as f64 / matrix_and_result_bytes as f64,
        component_overhead_ratio: prefix_bytes as f64 / matrix_and_result_bytes as f64,
        differential_matches,
    }
}

fn json_escape(value: &str) -> String {
    value.replace('\\', "\\\\").replace('"', "\\\"")
}

impl BenchReport {
    pub fn fastest_median_qps(&self) -> f64 {
        self.query_measurements
            .iter()
            .map(|measurement| measurement.median_qps)
            .fold(0.0, f64::max)
    }

    pub fn speed_gate_passed(&self) -> bool {
        self.query_measurements
            .iter()
            .any(|measurement| measurement.median_qps >= QUERY_QPS_GATE)
    }

    pub fn build_gate_passed(&self) -> bool {
        self.compare
            .as_ref()
            .is_some_and(|compare| compare.end_to_end_speedup >= BUILD_SPEEDUP_GATE)
    }

    pub fn memory_gate_passed(&self) -> bool {
        self.memory_ratio_all_io <= MEMORY_GATE
    }

    pub fn to_json(&self) -> String {
        let queries = self
            .query_measurements
            .iter()
            .map(|measurement| {
                format!(
                    r#"{{"name":"{}","queries":{},"median_ns":{},"min_ns":{},"median_qps":{:.3},"max_qps":{:.3}}}"#,
                    json_escape(&measurement.name),
                    measurement.queries,
                    measurement.median_ns,
                    measurement.min_ns,
                    measurement.median_qps,
                    measurement.max_qps
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        let builds = self
            .build_measurements
            .iter()
            .map(|measurement| {
                format!(
                    r#"{{"name":"{}","cells":{},"median_ns":{},"cells_per_second":{:.3}}}"#,
                    json_escape(&measurement.name),
                    measurement.cells,
                    measurement.median_ns,
                    measurement.cells_per_second
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        let compare = self
            .compare
            .as_ref()
            .map(|compare| {
                format!(
                    r#"{{"rectangles":{},"visited_cells":{},"naive_ns":{},"prefix_build_ns":{},"comparison_build_ns":{},"prefix_query_ns":{},"build_speedup":{:.6},"end_to_end_speedup":{:.6}}}"#,
                    compare.rectangles,
                    compare.visited_cells,
                    compare.naive_ns,
                    compare.prefix_build_ns,
                    compare.comparison_build_ns,
                    compare.prefix_query_ns,
                    compare.build_speedup,
                    compare.end_to_end_speedup
                )
            })
            .unwrap_or_else(|| "null".to_owned());
        format!(
            r#"{{"query_qps_gate":{QUERY_QPS_GATE},"build_speedup_gate":{BUILD_SPEEDUP_GATE},"memory_gate":{MEMORY_GATE},"differential_matches":{},"peak_rss_bytes":{},"matrix_bytes":{},"rectangle_bytes":{},"result_bytes":{},"prefix_bytes":{},"all_input_and_result_bytes":{},"matrix_and_result_bytes":{},"memory_ratio_all_io":{:.6},"memory_ratio_matrix_result":{:.6},"component_overhead_ratio":{:.6},"query_measurements":[{queries}],"build_measurements":[{builds}],"compare":{compare}}}"#,
            self.differential_matches,
            self.peak_rss_bytes,
            self.matrix_bytes,
            self.rectangle_bytes,
            self.result_bytes,
            self.prefix_bytes,
            self.all_input_and_result_bytes,
            self.matrix_and_result_bytes,
            self.memory_ratio_all_io,
            self.memory_ratio_matrix_result,
            self.component_overhead_ratio,
            queries = queries,
            builds = builds,
            compare = compare
        )
    }

    pub fn print_human(&self) {
        println!("Query throughput (median of timed batches):");
        for measurement in &self.query_measurements {
            println!(
                "  {:<42} Q={:>8} median={:>9} ns  {:.2} M queries/s  peak {:.2} M/s",
                measurement.name,
                measurement.queries,
                measurement.median_ns,
                measurement.median_qps / 1_000_000.0,
                measurement.max_qps / 1_000_000.0
            );
        }
        println!("Build throughput:");
        for measurement in &self.build_measurements {
            println!(
                "  {:<42} cells={:>9} median={:>9} ns  {:.2} M cells/s",
                measurement.name,
                measurement.cells,
                measurement.median_ns,
                measurement.cells_per_second / 1_000_000.0
            );
        }
        if let Some(compare) = &self.compare {
            println!(
                "Naive accumulation comparison: rectangles={} visited_cells={} naive={:.3} ms stable_prefix_build={:.3} ms one_shot_build={:.3} ms query={:.3} us",
                compare.rectangles,
                compare.visited_cells,
                compare.naive_ns as f64 / 1_000_000.0,
                compare.prefix_build_ns as f64 / 1_000_000.0,
                compare.comparison_build_ns as f64 / 1_000_000.0,
                compare.prefix_query_ns as f64 / 1_000.0
            );
            println!(
                "  stable median build speedup={:.2}x; build+query end-to-end speedup={:.2}x; one-shot comparison build={:.3} ms",
                compare.build_speedup,
                compare.end_to_end_speedup,
                compare.comparison_build_ns as f64 / 1_000_000.0
            );
        }
        println!(
            "Memory: peak RSS={:.1} MiB; all matrix+rect+result={:.1} MiB ratio={:.3}; matrix+result only={:.1} MiB ratio={:.3}; prefix/result+matrix overhead={:.3}",
            self.peak_rss_bytes as f64 / 1048576.0,
            self.all_input_and_result_bytes as f64 / 1048576.0,
            self.memory_ratio_all_io,
            self.matrix_and_result_bytes as f64 / 1048576.0,
            self.memory_ratio_matrix_result,
            self.component_overhead_ratio
        );
    }
}
