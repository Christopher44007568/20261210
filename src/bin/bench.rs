use std::process::ExitCode;

use bitbatch::benchmark::{run, BenchConfig};

fn parse_usize(value: &str) -> Result<usize, String> {
    value
        .parse()
        .map_err(|error| format!("invalid numeric value {value:?}: {error}"))
}

fn main() -> ExitCode {
    let mut config = BenchConfig::default();
    let mut json_path: Option<String> = None;
    let mut speed_gate: Option<f64> = None;
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let mut index = 0;

    while index < arguments.len() {
        let argument = &arguments[index];
        match argument.as_str() {
            "--quick" => config = BenchConfig::quick(),
            "--domain-bits" => {
                index += 1;
                let value = arguments
                    .get(index)
                    .expect("--domain-bits requires a value");
                config.domain_bits = parse_usize(value).unwrap_or_else(|error| {
                    eprintln!("{error}");
                    std::process::exit(2);
                }) as u32;
            }
            "--samples" => {
                index += 1;
                let value = arguments.get(index).expect("--samples requires a value");
                config.samples = parse_usize(value).unwrap_or_else(|error| {
                    eprintln!("{error}");
                    std::process::exit(2);
                });
            }
            "--warmup" => {
                index += 1;
                let value = arguments.get(index).expect("--warmup requires a value");
                config.warmup = parse_usize(value).unwrap_or_else(|error| {
                    eprintln!("{error}");
                    std::process::exit(2);
                });
            }
            "--json" => {
                index += 1;
                json_path = Some(
                    arguments
                        .get(index)
                        .cloned()
                        .expect("--json requires a path"),
                );
            }
            "--assert-speedup" => {
                index += 1;
                let value = arguments
                    .get(index)
                    .expect("--assert-speedup requires a number");
                speed_gate = Some(value.parse().expect("speed gate must be a number"));
            }
            "--help" | "-h" => {
                println!(
                    "Usage: bitbatch-bench [--quick] [--domain-bits N] [--samples N] \
                     [--warmup N] [--json PATH] [--assert-speedup X]"
                );
                return ExitCode::SUCCESS;
            }
            other => {
                eprintln!("unknown argument: {other}");
                return ExitCode::from(2);
            }
        }
        index += 1;
    }

    let report = run(&config);
    report.print_human();

    if let Some(path) = json_path {
        if let Some(parent) = std::path::Path::new(&path).parent() {
            if !parent.as_os_str().is_empty() {
                let _ = std::fs::create_dir_all(parent);
            }
        }
        if let Err(error) = std::fs::write(&path, report.to_json()) {
            eprintln!("failed to write JSON report {path}: {error}");
            return ExitCode::FAILURE;
        }
        println!("wrote benchmark JSON report to {path}");
    }

    if let Some(threshold) = speed_gate {
        if !report.passes_speed_gate(threshold) {
            eprintln!(
                "speed gate failed: minimum speedup {:.2}x < {threshold:.2}x",
                report.min_speedup()
            );
            return ExitCode::FAILURE;
        }
    }

    ExitCode::SUCCESS
}
