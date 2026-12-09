use std::alloc::{GlobalAlloc, Layout, System};
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use csr_transpose::generate::GeneratorConfig;
use csr_transpose::memory::peak_rss_bytes;
use csr_transpose::options::TransposeOptions;
use csr_transpose::reference::elementwise_dictionary_transpose;
use csr_transpose::transpose::{logical_structure_bytes, transpose};

#[derive(Default)]
struct TrackingAllocator {
    live: AtomicU64,
    peak: AtomicU64,
}

unsafe impl GlobalAlloc for TrackingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc(layout);
        if !pointer.is_null() {
            let size = layout.size() as u64;
            let live = self.live.fetch_add(size, Ordering::AcqRel) + size;
            self.peak.fetch_max(live, Ordering::AcqRel);
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        self.live.fetch_sub(layout.size() as u64, Ordering::AcqRel);
        System.dealloc(pointer, layout);
    }
}

#[global_allocator]
static TRACKING_ALLOCATOR: TrackingAllocator = TrackingAllocator {
    live: AtomicU64::new(0),
    peak: AtomicU64::new(0),
};

#[derive(Clone, Debug)]
struct BenchArgs {
    nnz: usize,
    rows: u64,
    cols: u64,
    unique_coords: usize,
    zero_every: u64,
    seed: u64,
    iterations: usize,
    json_out: Option<PathBuf>,
}

impl Default for BenchArgs {
    fn default() -> Self {
        Self {
            nnz: 2_000_000,
            rows: 200_000,
            cols: 200_000,
            unique_coords: 1_840_000,
            zero_every: 251,
            seed: 0x517cc1b727220a95,
            iterations: 5,
            json_out: None,
        }
    }
}

fn parse_u64(value: &str) -> Result<u64, String> {
    value.parse::<u64>().map_err(|error| error.to_string())
}

fn parse_args() -> Result<(String, BenchArgs, Vec<String>), String> {
    let raw: Vec<String> = std::env::args().skip(1).collect();
    let command = raw.first().cloned().unwrap_or_else(|| "gate".to_string());
    let mut args = BenchArgs::default();
    let mut mode = String::new();
    let mut index = if matches!(command.as_str(), "worker-speed" | "worker-memory" | "gate") {
        1
    } else {
        0
    };

    if command == "worker-speed" {
        while index < raw.len() {
            match raw[index].as_str() {
                "--mode" => {
                    index += 1;
                    mode = raw.get(index).cloned().ok_or("missing --mode")?;
                }
                _ => break,
            }
            index += 1;
        }
    }

    while index < raw.len() {
        let flag = &raw[index];
        let value = raw
            .get(index + 1)
            .ok_or_else(|| format!("missing value for {flag}"))?;
        match flag.as_str() {
            "--nnz" => args.nnz = parse_u64(value)?.max(1) as usize,
            "--rows" => args.rows = parse_u64(value)?.max(1),
            "--cols" => args.cols = parse_u64(value)?.max(1),
            "--unique-coords" => args.unique_coords = parse_u64(value)? as usize,
            "--zero-every" => args.zero_every = parse_u64(value)?,
            "--seed" => args.seed = parse_u64(value)?,
            "--iters" => args.iterations = parse_u64(value)?.max(1) as usize,
            "--json-out" => args.json_out = Some(PathBuf::from(value)),
            "--mode" => {
                index += 1;
                mode = value.clone();
            }
            other => return Err(format!("unknown argument: {other}")),
        }
        index += 2;
    }

    Ok((command, args, vec![mode]))
}

fn config_from_args(args: &BenchArgs) -> GeneratorConfig {
    GeneratorConfig {
        nnz: args.nnz,
        rows: args.rows,
        cols: args.cols,
        unique_coords: args.unique_coords,
        zero_every: args.zero_every,
        seed: args.seed,
    }
}

fn median(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    sorted[sorted.len() / 2]
}

fn json_escape(value: &str) -> String {
    value.replace('\\', "\\\\").replace('"', "\\\"")
}

fn write_json(path: Option<&PathBuf>, text: &str) -> Result<(), String> {
    if let Some(path) = path {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|error| error.to_string())?;
        }
        fs::write(path, text).map_err(|error| error.to_string())?;
    }
    Ok(())
}

fn worker_speed(args: &BenchArgs, mode: &str) -> Result<(), String> {
    if mode != "optimized" && mode != "dictionary" {
        return Err(format!("unknown worker mode: {mode}"));
    }
    let config = config_from_args(args);
    let matrix = config.build().map_err(|error| error.to_string())?;
    let options = TransposeOptions::canonical();

    let warmup = if mode == "optimized" {
        transpose(&matrix).map_err(|error| error.to_string())?
    } else {
        elementwise_dictionary_transpose(&matrix, options)
    };
    drop(warmup);

    let mut times = Vec::with_capacity(args.iterations);
    let mut final_output = None;
    for iteration in 0..args.iterations {
        let started = Instant::now();
        let output = if mode == "optimized" {
            transpose(&matrix).map_err(|error| error.to_string())?
        } else {
            elementwise_dictionary_transpose(&matrix, options)
        };
        times.push(started.elapsed().as_secs_f64() * 1000.0);
        if iteration + 1 == args.iterations {
            final_output = Some(output);
        } else {
            drop(output);
        }
    }

    let output = final_output.ok_or("missing final output")?;
    let input_bytes = logical_structure_bytes(&matrix);
    let output_bytes = logical_structure_bytes(&output);
    let peak_rss = peak_rss_bytes();
    let best = times.iter().copied().fold(f64::INFINITY, f64::min);
    let median_ms = median(&times);
    let times_json = times
        .iter()
        .map(|value| format!("{value:.6}"))
        .collect::<Vec<_>>()
        .join(",");

    let json = format!(
        "{{\"kind\":\"speed\",\"mode\":\"{}\",\"nnz\":{},\"rows\":{},\"cols\":{},\"iterations\":{},\"times_ms\":[{}],\"best_ms\":{:.6},\"median_ms\":{:.6},\"input_bytes\":{},\"output_bytes\":{},\"peak_rss_bytes\":{}}}",
        json_escape(mode),
        matrix.nnz(),
        matrix.rows,
        matrix.cols,
        args.iterations,
        times_json,
        best,
        median_ms,
        input_bytes,
        output_bytes,
        peak_rss.map(|value| value.to_string()).unwrap_or_else(|| "null".into())
    );
    write_json(args.json_out.as_ref(), &json)?;
    println!("{json}");
    Ok(())
}

fn worker_memory(args: &BenchArgs) -> Result<(), String> {
    let config = config_from_args(args);
    let matrix = config.build().map_err(|error| error.to_string())?;
    let warmup = transpose(&matrix).map_err(|error| error.to_string())?;
    drop(warmup);

    TRACKING_ALLOCATOR.peak.store(
        TRACKING_ALLOCATOR.live.load(Ordering::Acquire),
        Ordering::Release,
    );
    let output = transpose(&matrix).map_err(|error| error.to_string())?;
    let peak_heap = TRACKING_ALLOCATOR.peak.load(Ordering::Acquire);
    let peak_rss = peak_rss_bytes();
    let input_bytes = logical_structure_bytes(&matrix);
    let output_bytes = logical_structure_bytes(&output);
    let structure_total = input_bytes + output_bytes;
    let heap_ratio = peak_heap as f64 / structure_total as f64;
    let rss_ratio = peak_rss.map(|rss| rss as f64 / structure_total as f64);

    let json = format!(
        "{{\"kind\":\"memory\",\"nnz\":{},\"rows\":{},\"cols\":{},\"input_bytes\":{},\"output_bytes\":{},\"structure_total\":{},\"peak_heap_bytes\":{},\"heap_ratio\":{:.6},\"peak_rss_bytes\":{},\"rss_ratio\":{}}}",
        matrix.nnz(),
        matrix.rows,
        matrix.cols,
        input_bytes,
        output_bytes,
        structure_total,
        peak_heap,
        heap_ratio,
        peak_rss.map(|value| value.to_string()).unwrap_or_else(|| "null".into()),
        rss_ratio.map(|value| format!("{value:.6}")).unwrap_or_else(|| "null".into())
    );
    write_json(args.json_out.as_ref(), &json)?;
    println!("{json}");
    Ok(())
}

fn extract_number(json: &str, key: &str) -> Option<f64> {
    let needle = format!("\"{key}\":");
    let start = json.find(&needle)? + needle.len();
    let rest = json[start..].trim_start();
    let end = rest.find([',', '}', ']']).unwrap_or(rest.len());
    rest[..end].trim().parse::<f64>().ok()
}

fn config_flags(args: &BenchArgs, iterations: usize) -> Vec<String> {
    vec![
        "--nnz".into(),
        args.nnz.to_string(),
        "--rows".into(),
        args.rows.to_string(),
        "--cols".into(),
        args.cols.to_string(),
        "--unique-coords".into(),
        args.unique_coords.to_string(),
        "--zero-every".into(),
        args.zero_every.to_string(),
        "--seed".into(),
        args.seed.to_string(),
        "--iters".into(),
        iterations.to_string(),
    ]
}

fn run_worker_capture(
    exe: &std::path::Path,
    command: &str,
    extra: &[&str],
    args: &BenchArgs,
    iterations: usize,
) -> Result<String, String> {
    let child = Command::new(exe)
        .arg(command)
        .args(extra)
        .args(config_flags(args, iterations))
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|error| format!("failed to spawn {command}: {error}"))?;
    let output = child
        .wait_with_output()
        .map_err(|error| format!("failed to wait for {command}: {error}"))?;
    if !output.status.success() {
        return Err(format!(
            "{command} exited {:?}\nstdout: {}\nstderr: {}",
            output.status.code(),
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        ));
    }
    Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
}

fn gate(args: &BenchArgs) -> Result<(), String> {
    let exe = std::env::current_exe().map_err(|error| error.to_string())?;
    let optimized_json = run_worker_capture(
        &exe,
        "worker-speed",
        &["--mode", "optimized"],
        args,
        args.iterations,
    )?;
    let dictionary_json = run_worker_capture(
        &exe,
        "worker-speed",
        &["--mode", "dictionary"],
        args,
        args.iterations.clamp(1, 3),
    )?;
    let memory_json = run_worker_capture(&exe, "worker-memory", &[], args, 1)?;

    let opt_median =
        extract_number(&optimized_json, "median_ms").ok_or("missing optimized median")?;
    let dict_median =
        extract_number(&dictionary_json, "median_ms").ok_or("missing dictionary median")?;
    let opt_best = extract_number(&optimized_json, "best_ms").unwrap_or(opt_median);
    let dict_best = extract_number(&dictionary_json, "best_ms").unwrap_or(dict_median);
    let speedup_median = dict_median / opt_median;
    let speedup_best = dict_best / opt_best;
    let heap_ratio = extract_number(&memory_json, "heap_ratio").ok_or("missing heap ratio")?;
    let rss_ratio = extract_number(&memory_json, "rss_ratio").unwrap_or(f64::NAN);
    let structure_total = extract_number(&memory_json, "structure_total").unwrap_or(0.0);

    const SPEED_GATE: f64 = 6.0;
    const MEMORY_GATE: f64 = 1.3;
    let speed_passed = speedup_median >= SPEED_GATE;
    let memory_passed = heap_ratio <= MEMORY_GATE;
    let passed = speed_passed && memory_passed;
    let timestamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0);

    let report = format!(
        "{{\"schema\":\"csr-transpose-benchmark/v1\",\"generated_at_unix\":{timestamp},\"gates\":{{\"speedup_median_min\":6.0,\"heap_memory_ratio_max\":1.3}},\"config\":{{\"nnz\":{nnz},\"rows\":{rows},\"cols\":{cols},\"unique_coords\":{unique},\"zero_every\":{zero},\"seed\":{seed}}},\"optimized\":{optimized},\"dictionary\":{dictionary},\"memory\":{memory},\"summary\":{{\"speedup_median\":{speedup_median:.6},\"speedup_best\":{speedup_best:.6},\"heap_memory_ratio\":{heap_ratio:.6},\"rss_memory_ratio\":{rss_ratio:.6},\"structure_total_bytes\":{structure_total:.0},\"speed_passed\":{speed_passed},\"memory_passed\":{memory_passed},\"passed\":{passed}}}}}\n",
        nnz = args.nnz,
        rows = args.rows,
        cols = args.cols,
        unique = args.unique_coords,
        zero = args.zero_every,
        seed = args.seed,
        optimized = optimized_json,
        dictionary = dictionary_json,
        memory = memory_json,
    );

    fs::create_dir_all("artifacts").map_err(|error| error.to_string())?;
    fs::write("artifacts/benchmark-report.json", &report).map_err(|error| error.to_string())?;
    if let Some(path) = &args.json_out {
        write_json(Some(path), &report)?;
    }
    println!("{report}");
    println!(
        "gate: speedup_median={speedup_median:.2}x (>=6), heap_ratio={heap_ratio:.3} (<=1.3), passed={passed}"
    );
    if !passed {
        return Err("performance or memory gate failed".into());
    }
    Ok(())
}

fn usage() -> ! {
    eprintln!(
        "usage:\n  csr-bench gate [--nnz N] [--rows R] [--cols C] [--unique-coords U] [--iters I]\n  csr-bench worker-speed --mode optimized|dictionary [flags]\n  csr-bench worker-memory [flags]"
    );
    std::process::exit(2);
}

fn main() {
    let result = parse_args().and_then(|(command, args, extra)| match command.as_str() {
        "worker-speed" => worker_speed(&args, extra.first().map(String::as_str).unwrap_or("")),
        "worker-memory" => worker_memory(&args),
        "gate" => gate(&args),
        _ => Err(format!("unknown command: {command}")),
    });
    if let Err(error) = result {
        eprintln!("csr-bench: {error}");
        usage();
    }
}
