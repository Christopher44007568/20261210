use std::path::Path;
use std::process::ExitCode;

use rectsum2d::benchmark::{run, BenchConfig};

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
    let report = run(&config);
    report.print_human();

    let output_path = option_value(&arguments, "--json")
        .unwrap_or_else(|| "artifacts/benchmark-report.json".to_owned());
    if let Some(parent) = Path::new(&output_path).parent() {
        if !parent.as_os_str().is_empty() {
            let _ = std::fs::create_dir_all(parent);
        }
    }
    match std::fs::write(&output_path, report.to_json()) {
        Ok(()) => println!("benchmark report: {output_path}"),
        Err(error) => {
            eprintln!("failed to write {output_path}: {error}");
            return ExitCode::FAILURE;
        }
    }
    ExitCode::SUCCESS
}
