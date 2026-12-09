use contingency_merge_test::io::{self, HeaderMode, InputFormat, LoadOptions};
use contingency_merge_test::report::render_report;
use contingency_merge_test::stats::evaluate;
use contingency_merge_test::table::{CategoryOrder, ContingencyTable};
use std::io::{stdin, BufReader, Read};
use std::path::PathBuf;
use std::process::ExitCode;

struct CliArgs {
    paths: Vec<PathBuf>,
    alpha: f64,
    order: CategoryOrder,
    format: InputFormat,
    header: HeaderMode,
    declare_rows: Vec<String>,
    declare_columns: Vec<String>,
    output: Option<PathBuf>,
    help: bool,
}

impl Default for CliArgs {
    fn default() -> Self {
        Self {
            paths: Vec::new(),
            alpha: 0.05,
            order: CategoryOrder::Lexicographic,
            format: InputFormat::Auto,
            header: HeaderMode::Auto,
            declare_rows: Vec::new(),
            declare_columns: Vec::new(),
            output: None,
            help: false,
        }
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("error: {message}");
            ExitCode::from(2)
        }
    }
}

fn run() -> std::result::Result<(), String> {
    let args = parse_args(std::env::args().skip(1))?;
    if args.help {
        print_help();
        return Ok(());
    }

    let mut table = ContingencyTable::new();
    for label in &args.declare_rows {
        table.declare_row(label);
    }
    for label in &args.declare_columns {
        table.declare_column(label);
    }

    let options = LoadOptions {
        format: args.format,
        header: args.header,
    };

    if args.paths.is_empty() {
        let stdin = stdin();
        let mut reader = BufReader::new(stdin.lock());
        io::load_reader(&mut reader, &mut table, &options).map_err(|error| error.to_string())?;
    } else {
        for path in &args.paths {
            if path.as_os_str() == "-" {
                let mut buffer = Vec::new();
                stdin()
                    .lock()
                    .read_to_end(&mut buffer)
                    .map_err(|error| error.to_string())?;
                let mut reader = BufReader::new(std::io::Cursor::new(buffer));
                io::load_reader(&mut reader, &mut table, &options)
                    .map_err(|error| format!("{}: {error}", path.display()))?;
            } else {
                io::load_file(path, &mut table, &options)
                    .map_err(|error| format!("{}: {error}", path.display()))?;
            }
        }
    }

    let outcome = evaluate(&table, args.alpha).map_err(|error| error.to_string())?;
    let report = render_report(&table, &outcome, args.order);

    match args.output {
        Some(path) => {
            std::fs::write(&path, report)
                .map_err(|error| format!("write {}: {error}", path.display()))?;
        }
        None => print!("{report}"),
    }
    Ok(())
}

fn parse_args(arguments: impl Iterator<Item = String>) -> std::result::Result<CliArgs, String> {
    let mut args = CliArgs::default();
    let mut iterator = arguments.peekable();

    while let Some(argument) = iterator.next() {
        match argument.as_str() {
            "-h" | "--help" => args.help = true,
            "--alpha" => {
                let value = next_value(&argument, &mut iterator)?;
                args.alpha = value
                    .parse()
                    .map_err(|_| format!("invalid --alpha {value:?}"))?;
            }
            "--order" => {
                let value = next_value(&argument, &mut iterator)?;
                args.order = match value.as_str() {
                    "lexicographic" | "lex" => CategoryOrder::Lexicographic,
                    "numeric" => CategoryOrder::Numeric,
                    "natural" => CategoryOrder::Natural,
                    other => return Err(format!("unknown --order {other:?}")),
                };
            }
            "--format" => {
                let value = next_value(&argument, &mut iterator)?;
                args.format = InputFormat::parse(&value).map_err(|error| error.to_string())?;
            }
            "--header" => {
                let value = next_value(&argument, &mut iterator)?;
                args.header = HeaderMode::parse(&value).map_err(|error| error.to_string())?;
            }
            "--declare-row" => {
                let value = next_value(&argument, &mut iterator)?;
                args.declare_rows.push(value);
            }
            "--declare-column" => {
                let value = next_value(&argument, &mut iterator)?;
                args.declare_columns.push(value);
            }
            "--output" => {
                let value = next_value(&argument, &mut iterator)?;
                args.output = Some(PathBuf::from(value));
            }
            other if other.starts_with("--alpha=") => {
                args.alpha = other["--alpha=".len()..]
                    .parse()
                    .map_err(|_| format!("invalid --alpha {other:?}"))?;
            }
            other if other.starts_with("--order=") => {
                args.order = match &other["--order=".len()..] {
                    "lexicographic" | "lex" => CategoryOrder::Lexicographic,
                    "numeric" => CategoryOrder::Numeric,
                    "natural" => CategoryOrder::Natural,
                    value => return Err(format!("unknown --order {value:?}")),
                };
            }
            other if other.starts_with("--format=") => {
                let value = &other["--format=".len()..];
                args.format = InputFormat::parse(value).map_err(|error| error.to_string())?;
            }
            other if other.starts_with("--header=") => {
                let value = &other["--header=".len()..];
                args.header = HeaderMode::parse(value).map_err(|error| error.to_string())?;
            }
            other if other.starts_with("--declare-row=") => {
                args.declare_rows
                    .push(other["--declare-row=".len()..].to_owned());
            }
            other if other.starts_with("--declare-column=") => {
                args.declare_columns
                    .push(other["--declare-column=".len()..].to_owned());
            }
            other if other.starts_with("--output=") => {
                args.output = Some(PathBuf::from(&other["--output=".len()..]));
            }
            other if other.starts_with('-') && other.len() > 1 => {
                return Err(format!("unknown option {other:?}"));
            }
            path => args.paths.push(PathBuf::from(path)),
        }
    }
    Ok(args)
}

fn next_value(
    option: &str,
    iterator: &mut std::iter::Peekable<impl Iterator<Item = String>>,
) -> std::result::Result<String, String> {
    iterator
        .next()
        .ok_or_else(|| format!("option {option} requires a value"))
}

fn print_help() {
    println!(
        r#"contingency-test — merge sparse contingency shards and run a Pearson chi-square test

Usage:
  contingency-test [OPTIONS] [SHARD_FILE ...]

Each file is one shard. With no files, CSV/TSV/JSONL records are read from
standard input. Files are merged by (row category, column category); shard
order does not affect counts or the canonical JSON report.

Input forms:
  Long CSV/TSV:  row,column[,count]
  Wide CSV:      row,column_1_count,column_2_count,... (first row is header)
  JSONL:         {{"row":"g1","column":"c1","count":3}} or ["g1","c1",3]
  Table JSON:    {{"rows":[...],"columns":[...],"cells":[...]}}

Options:
  --alpha <0..1>          Significance level (default: 0.05)
  --order <lexicographic|numeric|natural>
                           Canonical category order (default: lexicographic)
  --format <auto|long|wide|jsonl|table-json>
                           Input format (default: auto)
  --header <auto|always|never>
                           Header handling for long CSV/TSV (default: auto)
  --declare-row <LABEL>    Preserve an empty row category (repeatable)
  --declare-column <LABEL> Preserve an empty column category (repeatable)
  --output <PATH>          Write JSON report to PATH instead of stdout
  -h, --help               Show this help

Examples:
  contingency-test shard-1.csv shard-2.csv shard-3.csv
  printf 'g1,c1\n g1,c2\n g2,c1\n' | contingency-test
  contingency-test --format wide table-a.csv table-b.csv
"#
    );
}
