//! Command-line interface for the rate-interval estimator.

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::Path;

use crate::error::{Error, Result};
use crate::estimator::{Config, Estimator, IngestResult};
use crate::json::{parse_csv, parse_jsonl_line};
use crate::report::report_json;

const VERSION: &str = env!("CARGO_PKG_VERSION");

struct Options {
    inputs: Vec<String>,
    format: String,
    confidence: f64,
    prior_alpha: f64,
    prior_beta: f64,
    dedup_slots: usize,
    snapshot_out: Option<String>,
    report_out: Option<String>,
    snapshots: Vec<String>,
    strict: bool,
}

impl Default for Options {
    fn default() -> Self {
        let defaults = Config::default();
        Self {
            inputs: Vec::new(),
            format: "auto".into(),
            confidence: defaults.confidence,
            prior_alpha: defaults.prior_alpha,
            prior_beta: defaults.prior_beta,
            dedup_slots: defaults.dedup_slots,
            snapshot_out: None,
            report_out: None,
            snapshots: Vec::new(),
            strict: false,
        }
    }
}

fn print_help() {
    println!(
        "rate-interval {VERSION} — streaming weighted Beta success-rate interval estimator\n\
         \n\
         USAGE:\n\
           rate-interval estimate [options] --input <file> [--input <file> ...]\n\
           rate-interval restore  --snapshot <state.bin> [--input <file> ...] [options]\n\
           rate-interval merge    --snapshot <a.bin> --snapshot <b.bin> [...]\n\
         \n\
         INPUT (JSONL by default, .csv/.tsv by extension or --format):\n\
           each record: {{\"event_id\": <id|\"id\">, \"success\": 0|1|bool|\"yes\",\n\
                         \"weight\": <number|\"decimal\">}}  (weight defaults to 1)\n\
         \n\
         OPTIONS:\n\
           --confidence <f>        central credible level, default 0.95\n\
           --prior-alpha <f>       Beta prior alpha, default 1.0 (uniform)\n\
           --prior-beta <f>        Beta prior beta, default 1.0\n\
           --dedup-slots <n>       fixed dedup table slots (rounded to pow2),\n\
                                   default 2097152; memory is fixed after construction\n\
           --format <auto|jsonl|csv>\n\
           --snapshot-out <path>   write checksummed binary state after processing\n\
           --report-out <path>     write JSON report to file instead of stdout\n\
           --strict                fail on the first unparseable row\n\
           -h, --help              show this help\n"
    );
}

fn parse_usize(value: &str, flag: &str) -> Result<usize> {
    value
        .parse::<usize>()
        .map_err(|_| Error::InvalidArgument(format!("{flag} expects an integer, got {value:?}")))
}

fn parse_f64(value: &str, flag: &str) -> Result<f64> {
    value
        .parse::<f64>()
        .map_err(|_| Error::InvalidArgument(format!("{flag} expects a number, got {value:?}")))
}

/// Parse arguments into options. The first positional argument is the
/// subcommand (`estimate`/`restore`/`merge`); omitted means `estimate`.
fn parse_args(argv: &[String]) -> Result<(String, Options)> {
    let mut opts = Options::default();
    let mut subcommand = "estimate".to_string();
    let mut index = 0;

    if let Some(first) = argv.first() {
        if first == "-h" || first == "--help" || first == "help" {
            print_help();
            std::process::exit(0);
        }
        if first == "--version" || first == "-V" {
            println!("rate-interval {VERSION}");
            std::process::exit(0);
        }
        if !first.starts_with('-') {
            subcommand = first.clone();
            index = 1;
        }
    }

    while index < argv.len() {
        let arg = &argv[index];
        let (flag, inline_value) = match arg.split_once('=') {
            Some((name, value)) => (name.to_string(), Some(value.to_string())),
            None => (arg.clone(), None),
        };
        let take_value = |index: &mut usize, inline: Option<String>| -> Result<String> {
            if let Some(value) = inline {
                return Ok(value);
            }
            *index += 1;
            argv.get(*index)
                .cloned()
                .ok_or_else(|| Error::InvalidArgument(format!("{flag} requires a value")))
        };

        match flag.as_str() {
            "--input" => opts.inputs.push(take_value(&mut index, inline_value)?),
            "--format" => opts.format = take_value(&mut index, inline_value)?,
            "--confidence" => {
                opts.confidence = parse_f64(&take_value(&mut index, inline_value)?, "--confidence")?
            }
            "--prior-alpha" => {
                opts.prior_alpha =
                    parse_f64(&take_value(&mut index, inline_value)?, "--prior-alpha")?
            }
            "--prior-beta" => {
                opts.prior_beta = parse_f64(&take_value(&mut index, inline_value)?, "--prior-beta")?
            }
            "--dedup-slots" => {
                opts.dedup_slots =
                    parse_usize(&take_value(&mut index, inline_value)?, "--dedup-slots")?
            }
            "--snapshot-out" => opts.snapshot_out = Some(take_value(&mut index, inline_value)?),
            "--report-out" => opts.report_out = Some(take_value(&mut index, inline_value)?),
            "--snapshot" => opts.snapshots.push(take_value(&mut index, inline_value)?),
            "--strict" => opts.strict = true,
            "-h" | "--help" => {
                print_help();
                std::process::exit(0);
            }
            other => {
                return Err(Error::InvalidArgument(format!("unknown argument {other}")));
            }
        }
        index += 1;
    }
    Ok((subcommand, opts))
}

fn format_for_path(path: &str, explicit: &str) -> &'static str {
    match explicit {
        "jsonl" | "json" => "jsonl",
        "csv" => "csv",
        "tsv" => "tsv",
        _ => {
            let lower = path.to_ascii_lowercase();
            if lower.ends_with(".csv") {
                "csv"
            } else if lower.ends_with(".tsv") || lower.ends_with(".tsv.txt") {
                "tsv"
            } else {
                "jsonl"
            }
        }
    }
}

/// Process one input file into the estimator. Returns the number of parse
/// warnings encountered.
fn process_input(path: &str, format: &str, est: &mut Estimator, strict: bool) -> Result<u64> {
    let file = File::open(path)?;
    let detected = format_for_path(path, format);

    if detected == "csv" || detected == "tsv" {
        let mut reader = BufReader::new(file);
        let mut text = String::new();
        reader.read_to_string(&mut text)?;
        let delimiter = if detected == "tsv" { b'\t' } else { b',' };
        let records = parse_csv(&text, delimiter)?;
        for record in &records {
            if est.ingest_key(record.key, record.success, record.weight) == IngestResult::TableFull
            {
                return Err(Error::DedupTableFull {
                    capacity_slots: est.dedup_capacity(),
                    occupied: est.unique_events() as usize,
                });
            }
        }
        return Ok(0);
    }

    let reader = BufReader::new(file);
    let mut warnings = 0u64;
    for (line_number, line) in reader.lines().enumerate() {
        let line = line?;
        match parse_jsonl_line(&line) {
            Ok(None) => {}
            Ok(Some(record)) => {
                if est.ingest_key(record.key, record.success, record.weight)
                    == IngestResult::TableFull
                {
                    return Err(Error::DedupTableFull {
                        capacity_slots: est.dedup_capacity(),
                        occupied: est.unique_events() as usize,
                    });
                }
            }
            Err(error) => {
                warnings += 1;
                eprintln!(
                    "warning: {path}:{}: {error}; row isolated and not counted",
                    line_number + 1
                );
                est.note_bad_row();
                if strict {
                    return Err(error);
                }
            }
        }
    }
    Ok(warnings)
}

fn write_outputs(est: &Estimator, opts: &Options) -> Result<()> {
    if let Some(snapshot_path) = &opts.snapshot_out {
        let bytes = est.snapshot_bytes();
        let mut file = File::create(Path::new(snapshot_path))?;
        file.write_all(&bytes)?;
    }
    let json = report_json(&est.report());
    match &opts.report_out {
        Some(path) => {
            let mut file = File::create(Path::new(path))?;
            file.write_all(json.as_bytes())?;
            file.write_all(b"\n")?;
        }
        None => {
            println!("{json}");
        }
    }
    Ok(())
}

fn run_estimate(opts: Options) -> Result<()> {
    if opts.inputs.is_empty() {
        return Err(Error::InvalidArgument(
            "estimate requires at least one --input file (use /dev/null for an empty slice)".into(),
        ));
    }
    let cfg = Config {
        confidence: opts.confidence,
        prior_alpha: opts.prior_alpha,
        prior_beta: opts.prior_beta,
        dedup_slots: opts.dedup_slots,
    };
    let mut est = Estimator::new(cfg)?;
    for path in &opts.inputs {
        process_input(path, &opts.format, &mut est, opts.strict)?;
    }
    write_outputs(&est, &opts)
}

fn run_restore(opts: Options) -> Result<()> {
    let snapshot_path = opts
        .snapshots
        .first()
        .ok_or_else(|| Error::InvalidArgument("restore requires --snapshot <path>".into()))?;
    let bytes = std::fs::read(Path::new(snapshot_path))?;
    let mut est = Estimator::from_snapshot_bytes(&bytes)?;
    for path in &opts.inputs {
        process_input(path, &opts.format, &mut est, opts.strict)?;
    }
    write_outputs(&est, &opts)
}

fn run_merge(opts: Options) -> Result<()> {
    if opts.snapshots.is_empty() {
        return Err(Error::InvalidArgument(
            "merge requires at least one --snapshot <path>".into(),
        ));
    }
    let first_bytes = std::fs::read(Path::new(&opts.snapshots[0]))?;
    let mut merged = Estimator::from_snapshot_bytes(&first_bytes)?;
    for path in &opts.snapshots[1..] {
        let bytes = std::fs::read(Path::new(path))?;
        let other = Estimator::from_snapshot_bytes(&bytes)?;
        merged.merge_from(&other)?;
    }
    write_outputs(&merged, &opts)
}

/// Entry point returning a process exit code.
#[must_use]
pub fn run(argv: &[String]) -> i32 {
    let (subcommand, opts) = match parse_args(argv) {
        Ok(parsed) => parsed,
        Err(error) => {
            eprintln!("rate-interval: {error}");
            eprintln!("Run `rate-interval --help` for usage.");
            return 2;
        }
    };

    let outcome = match subcommand.as_str() {
        "estimate" => run_estimate(opts),
        "restore" => run_restore(opts),
        "merge" => run_merge(opts),
        other => Err(Error::InvalidArgument(format!(
            "unknown subcommand {other:?} (expected estimate|restore|merge)"
        ))),
    };

    match outcome {
        Ok(()) => 0,
        Err(error @ (Error::DedupTableFull { .. } | Error::CorruptSnapshot(_))) => {
            eprintln!("rate-interval: {error}");
            3
        }
        Err(error) => {
            eprintln!("rate-interval: {error}");
            2
        }
    }
}
