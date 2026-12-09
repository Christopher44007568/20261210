use dotstream::bench::{report_json, run_benchmark};
use dotstream::graph::GraphCollector;
use dotstream::json::{error_json, events_json, graph_json};
use dotstream::model::VecSink;
use dotstream::parser::DotParser;
use std::fs::File;
use std::io::{BufReader, Read};
use std::process::ExitCode;

#[derive(Debug)]
struct CliError(String);

impl std::fmt::Display for CliError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for CliError {}

fn usage() -> String {
    r#"dotstream — chunk-safe Graphviz DOT stream parser

USAGE:
  dotstream parse <file> [--chunk-size BYTES] [--events]
  dotstream bench [--bytes BYTES] [--chunk-size BYTES] [--runs N]
                  [--gate MB_PER_SECOND] [--report PATH] [--check]
  dotstream help

The parse command reads the file in fixed chunks and prints canonical JSON.
Use `--events` to print the ordered event trace instead of the aggregated graph.
Benchmark throughput is measured while parsing the generated DOT workload.
"#
    .to_string()
}

fn option_value(args: &[String], name: &str) -> Result<Option<String>, CliError> {
    let mut iter = args.iter();
    while let Some(arg) = iter.next() {
        if arg == name {
            let value = iter
                .next()
                .cloned()
                .ok_or_else(|| CliError(format!("missing value for {name}")))?;
            return Ok(Some(value));
        } else if let Some(value) = arg.strip_prefix(&format!("{name}=")) {
            return Ok(Some(value.to_string()));
        }
    }
    Ok(None)
}

fn parse_usize_option(args: &[String], name: &str, default: usize) -> Result<usize, CliError> {
    match option_value(args, name)? {
        Some(value) => value
            .parse::<usize>()
            .map_err(|_| CliError(format!("invalid integer for {name}: {value}"))),
        None => Ok(default),
    }
}

fn parse_u64_option(args: &[String], name: &str, default: u64) -> Result<u64, CliError> {
    match option_value(args, name)? {
        Some(value) => value
            .parse::<u64>()
            .map_err(|_| CliError(format!("invalid integer for {name}: {value}"))),
        None => Ok(default),
    }
}

fn parse_f64_option(args: &[String], name: &str, default: f64) -> Result<f64, CliError> {
    match option_value(args, name)? {
        Some(value) => value
            .parse::<f64>()
            .map_err(|_| CliError(format!("invalid number for {name}: {value}"))),
        None => Ok(default),
    }
}

fn run_parse(args: &[String]) -> Result<(), CliError> {
    let path = args
        .first()
        .ok_or_else(|| CliError("parse requires <file>".to_string()))?;
    let chunk_size = parse_usize_option(args, "--chunk-size", 65_536)?;
    let events = args.iter().any(|arg| arg == "--events");
    let file =
        File::open(path).map_err(|error| CliError(format!("cannot read {path}: {error}")))?;
    let mut reader = BufReader::new(file);
    let mut buffer = vec![0u8; chunk_size.max(1)];

    if events {
        let mut parser = DotParser::new(VecSink(Vec::new()));
        loop {
            let count = reader
                .read(&mut buffer)
                .map_err(|error| CliError(format!("cannot read {path}: {error}")))?;
            if count == 0 {
                break;
            }
            parser
                .feed(&buffer[..count])
                .map_err(|error| CliError(error_json(&error)))?;
        }
        let sink = parser
            .finish()
            .map_err(|error| CliError(error_json(&error)))?;
        println!("{}", events_json(&sink.0));
    } else {
        let mut parser = DotParser::new(GraphCollector::default());
        loop {
            let count = reader
                .read(&mut buffer)
                .map_err(|error| CliError(format!("cannot read {path}: {error}")))?;
            if count == 0 {
                break;
            }
            parser
                .feed(&buffer[..count])
                .map_err(|error| CliError(error_json(&error)))?;
        }
        let collector = parser
            .finish()
            .map_err(|error| CliError(error_json(&error)))?;
        println!("{}", graph_json(&collector.graph));
    }
    Ok(())
}

fn run_bench(args: &[String]) -> Result<(), CliError> {
    let bytes = parse_u64_option(args, "--bytes", 100_000_000)?;
    let chunk_size = parse_usize_option(args, "--chunk-size", 65_536)?;
    let runs = parse_u64_option(args, "--runs", 3)? as u32;
    let gate = parse_f64_option(args, "--gate", 100.0)?;
    let check = args.iter().any(|arg| arg == "--check");
    let report_path = option_value(args, "--report")?;

    let report = run_benchmark(bytes, chunk_size, runs, gate)
        .map_err(|error| CliError(error_json(&error)))?;
    let json = report_json(&report);
    println!("{json}");

    if let Some(path) = report_path {
        if let Some(parent) = std::path::Path::new(&path).parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent).map_err(|error| {
                    CliError(format!("cannot create report directory: {error}"))
                })?;
            }
        }
        std::fs::write(&path, format!("{json}\n"))
            .map_err(|error| CliError(format!("cannot write {path}: {error}")))?;
    }

    if check && (!report.throughput_passed || !report.memory_passed) {
        eprintln!(
            "benchmark gate failed: throughput_passed={}, memory_passed={}, best={:.2} MB/s, rss_ratio={:.3}",
            report.throughput_passed, report.memory_passed, report.best_mb_per_second, report.memory_ratio
        );
        return Err(CliError("benchmark gate failed".to_string()));
    }
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty()
        || args.first().map(String::as_str) == Some("help")
        || args.iter().any(|a| a == "--help" || a == "-h")
    {
        print!("{}", usage());
        return ExitCode::SUCCESS;
    }

    let command = args[0].clone();
    let rest = &args[1..];
    let result = match command.as_str() {
        "parse" => run_parse(rest),
        "bench" => run_bench(rest),
        other => Err(CliError(format!(
            "unknown command `{other}`\n\n{}",
            usage()
        ))),
    };

    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            if error.0.starts_with('{') {
                eprintln!("{}", error.0);
            } else {
                eprintln!("error: {error}");
            }
            ExitCode::from(2)
        }
    }
}
