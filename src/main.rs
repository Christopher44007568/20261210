use rank_correlation::{F64RankSummary, OrderedF64};
use std::fs::File;
use std::io::{BufRead, BufReader, Write};
use std::process::ExitCode;

#[derive(Debug)]
enum Coord {
    Present(OrderedF64),
    Missing,
    Invalid,
}

#[derive(Debug)]
struct PairLine {
    x: Coord,
    y: Coord,
}

#[derive(Debug)]
struct CliError {
    message: String,
}

impl CliError {
    fn parse(source: &str, line: u64, message: impl Into<String>) -> Self {
        Self {
            message: format!("{source}:{line}: {}", message.into()),
        }
    }
}

impl std::fmt::Display for CliError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for CliError {}

fn print_help() {
    print!(
        "rankcorr — mergeable exact Spearman rank correlation\n\n\
         Usage:\n  \
           rankcorr [stats] [OPTIONS] [FILE...]\n\n\
         Reads CSV/TSV lines `x,y`, whitespace-separated pairs, JSON arrays\n\
         `[x,y]`, or JSON objects `{{\"x\": ..., \"y\": ...}}`. Each FILE is\n\
         treated as one shard and merged in the order given; with no FILE,\n\
         standard input is used.\n\n\
         Missing tokens: empty, null, none, na, n/a, missing. NaN is invalid.\n\n\
         Options:\n  \
           -h, --help                     Show this help\n  \
           -V, --version                  Show version\n"
    );
}

fn parse_coordinate(token: &str) -> Result<Coord, String> {
    let trimmed = token.trim().trim_matches('"').trim();
    let lower = trimmed.to_ascii_lowercase();
    if trimmed.is_empty()
        || matches!(
            lower.as_str(),
            "null" | "none" | "na" | "n/a" | "missing" | "nil"
        )
    {
        return Ok(Coord::Missing);
    }

    let value: f64 = trimmed
        .parse()
        .map_err(|error| format!("invalid numeric value {trimmed:?}: {error}"))?;
    if value.is_nan() {
        return Ok(Coord::Invalid);
    }
    OrderedF64::new(value)
        .map(Coord::Present)
        .ok_or_else(|| format!("invalid ordered numeric value: {trimmed:?}"))
}

fn is_header(line: &str) -> bool {
    let parts: Vec<&str> = line
        .split([',', '\t'])
        .map(str::trim)
        .map(|part| part.trim_matches('"'))
        .collect();
    parts.len() == 2 && parts[0].eq_ignore_ascii_case("x") && parts[1].eq_ignore_ascii_case("y")
}

fn json_field_value<'a>(line: &'a str, name: &str) -> Option<&'a str> {
    let key = format!("\"{name}\"");
    let key_start = line.find(&key)?;
    let after_key = &line[key_start + key.len()..];
    let colon = after_key.find(':')?;
    let after_colon = &after_key[colon + 1..];
    let end = after_colon.find([',', '}', '\n'])?;
    Some(after_colon[..end].trim())
}

fn parse_json_object(line: &str) -> Result<PairLine, String> {
    let x_token = json_field_value(line, "x").ok_or_else(|| "JSON object lacks x".to_owned())?;
    let y_token = json_field_value(line, "y").ok_or_else(|| "JSON object lacks y".to_owned())?;
    Ok(PairLine {
        x: parse_coordinate(x_token)?,
        y: parse_coordinate(y_token)?,
    })
}

fn parse_pair(line: &str) -> Result<PairLine, String> {
    let trimmed = line.trim();
    if trimmed.starts_with('{') {
        return parse_json_object(trimmed);
    }

    let body = trimmed
        .strip_prefix('[')
        .and_then(|value| value.strip_suffix(']'))
        .unwrap_or(trimmed);

    let fields: Vec<&str> = if body.contains(',') {
        body.split(',').collect()
    } else if body.contains('\t') {
        body.split('\t').collect()
    } else {
        body.split_whitespace().collect()
    };

    if fields.len() != 2 {
        return Err(format!(
            "expected exactly two coordinates, found {}",
            fields.len()
        ));
    }

    Ok(PairLine {
        x: parse_coordinate(fields[0])?,
        y: parse_coordinate(fields[1])?,
    })
}

fn apply_pair(summary: &mut F64RankSummary, pair: PairLine) {
    match (pair.x, pair.y) {
        (Coord::Present(x), Coord::Present(y)) => summary.update(x, y),
        (Coord::Invalid, _) | (_, Coord::Invalid) => summary.record_invalid(),
        _ => summary.record_missing(),
    }
}

fn process_reader<R: BufRead>(
    reader: R,
    shard: &mut F64RankSummary,
    source: &str,
) -> Result<u64, CliError> {
    let mut line_number = 0_u64;
    for (physical_index, line) in reader.lines().enumerate() {
        let line = line.map_err(|error| CliError {
            message: format!("{source}: read failed: {error}"),
        })?;
        let physical_lines = physical_index as u64 + 1;
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        line_number += 1;
        if line_number == 1 && is_header(trimmed) {
            continue;
        }

        let pair = parse_pair(trimmed)
            .map_err(|message| CliError::parse(source, physical_lines, message))?;
        apply_pair(shard, pair);
    }

    Ok(shard.valid_count())
}

fn run(args: &[String]) -> Result<(), CliError> {
    let mut files = Vec::new();
    let mut index = 0;

    while index < args.len() {
        let arg = &args[index];
        match arg.as_str() {
            "-h" | "--help" => {
                print_help();
                return Ok(());
            }
            "-V" | "--version" => {
                println!("rankcorr {}", env!("CARGO_PKG_VERSION"));
                return Ok(());
            }
            value if value.starts_with('-') => {
                return Err(CliError {
                    message: format!("unknown option: {value}"),
                });
            }
            path => files.push(path.to_owned()),
        }
        index += 1;
    }

    let mut merged = F64RankSummary::new();

    if files.is_empty() {
        let stdin = std::io::stdin();
        let mut shard = F64RankSummary::new();
        process_reader(BufReader::new(stdin.lock()), &mut shard, "<stdin>")?;
        merged.merge(shard);
    } else {
        for path in &files {
            let file = File::open(path).map_err(|error| CliError {
                message: format!("cannot open {path}: {error}"),
            })?;
            let mut shard = F64RankSummary::new();
            let valid = process_reader(BufReader::new(file), &mut shard, path)?;
            eprintln!(
                "shard {path}: valid={} missing={} invalid={} distinct_pairs={}",
                valid,
                shard.missing_count(),
                shard.invalid_count(),
                shard.distinct_pairs()
            );
            merged.merge(shard);
        }
    }

    let result = merged.result();
    let stdout = std::io::stdout();
    let mut handle = stdout.lock();
    handle
        .write_all(result.to_json().as_bytes())
        .map_err(|error| CliError {
            message: error.to_string(),
        })?;
    writeln!(handle).map_err(|error| CliError {
        message: error.to_string(),
    })?;
    Ok(())
}

fn main() -> ExitCode {
    let mut args: Vec<String> = std::env::args().collect();
    if args
        .get(1)
        .is_some_and(|command| command == "stats" || command == "merge")
    {
        args.remove(1);
    }
    match run(&args[1..]) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            let _ = writeln!(std::io::stderr(), "rankcorr: {error}");
            ExitCode::FAILURE
        }
    }
}
