use std::env;
use std::ffi::OsStr;
use std::fs;
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use base64_batch::{
    decode_chunked, decode_with_options, encode_with_options, Alphabet, DecodeOptions,
    EncodeOptions, PaddingPolicy, TailPolicy,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Command {
    Encode,
    Decode,
}

#[derive(Debug)]
struct Cli {
    command: Command,
    variant: Alphabet,
    padding: PaddingPolicy,
    tail: TailPolicy,
    padded: bool,
    block_size: usize,
    inputs: Vec<PathBuf>,
    output: Option<PathBuf>,
    output_dir: Option<PathBuf>,
}

const HELP: &str = r#"base64-batch — strict high-throughput Base64 batch codec

USAGE:
  base64-batch encode [OPTIONS] [INPUT_FILES...]
  base64-batch decode [OPTIONS] [INPUT_FILES...]

If no input file is given, bytes are read from standard input.  With one
input and no --output, the result is written to standard output.

OPTIONS:
  --variant <standard|url>       Alphabet (default: standard)
  --padded                      Emit canonical '=' padding while encoding (default)
  --no-padding                  Emit unpadded Base64 while encoding
  --padding-policy <required|allow-missing>
                                Decoder padding policy (default: allow-missing)
  --tail <strict|lenient>       Reject or ignore nonzero unused tail bits
                                (default: strict)
  --block-size <N>              Use the chunked decoder with this block size
                                (default: 0 = one contiguous bulk decode)
  -i, --input <PATH>            Add an input file ('-' means stdin)
  -o, --output <PATH>           Output file for one input ('-' means stdout)
  -d, --output-dir <DIR>        Output directory for multiple input files
  -h, --help                    Show this help

BATCH NAMING:
  encode:  report.bin -> report.bin.b64
  decode:  report.bin.b64 -> report.bin
           report.bin.b64url -> report.bin
           other names -> <name>.decoded
"#;

fn parse_choice<T>(
    value: &str,
    parse: impl Fn(u8) -> Option<T>,
    names: &[&str],
) -> Result<T, String> {
    let index = names
        .iter()
        .position(|name| *name == value)
        .ok_or_else(|| {
            format!(
                "invalid choice '{value}'; expected one of {}",
                names.join(", ")
            )
        })?;
    parse(index as u8).ok_or_else(|| format!("invalid choice '{value}'"))
}

fn parse_args() -> Result<Cli, String> {
    let mut args = env::args().skip(1);
    let first = args.next();
    let command = match first.as_deref() {
        Some("encode") => Command::Encode,
        Some("decode") => Command::Decode,
        Some("-h") | Some("--help") | Some("help") => {
            print!("{HELP}");
            std::process::exit(0);
        }
        Some(other) if other.starts_with('-') => {
            return Err(format!("missing command before option '{other}'"));
        }
        Some(path) => {
            return Err(format!(
                "unknown command '{path}'; expected encode or decode"
            ));
        }
        None => return Err("missing command (encode or decode)".into()),
    };

    let mut cli = Cli {
        command,
        variant: Alphabet::Standard,
        padding: PaddingPolicy::AllowMissing,
        tail: TailPolicy::Strict,
        padded: true,
        block_size: 0,
        inputs: Vec::new(),
        output: None,
        output_dir: None,
    };

    let mut positional_only = false;
    while let Some(arg) = args.next() {
        if positional_only {
            cli.inputs.push(PathBuf::from(arg));
            continue;
        }
        match arg.as_str() {
            "--" => positional_only = true,
            "-h" | "--help" => {
                print!("{HELP}");
                std::process::exit(0);
            }
            "--variant" | "--alphabet" => {
                let value = args.next().ok_or("missing value for --variant")?;
                cli.variant = parse_choice(&value, Alphabet::from_u8, &["standard", "url"])?;
            }
            "--variant=standard" | "--alphabet=standard" => cli.variant = Alphabet::Standard,
            "--variant=url" | "--alphabet=url" => cli.variant = Alphabet::UrlSafe,
            "--padded" => cli.padded = true,
            "--no-padding" | "--unpadded" => cli.padded = false,
            "--padding-policy" | "--padding" => {
                let value = args.next().ok_or("missing value for --padding-policy")?;
                cli.padding = parse_choice(
                    &value,
                    PaddingPolicy::from_u8,
                    &["required", "allow-missing"],
                )?;
            }
            "--padding-policy=required" | "--padding=required" => {
                cli.padding = PaddingPolicy::Required;
            }
            "--padding-policy=allow-missing" | "--padding=allow-missing" => {
                cli.padding = PaddingPolicy::AllowMissing;
            }
            "--tail" => {
                let value = args.next().ok_or("missing value for --tail")?;
                cli.tail = parse_choice(&value, TailPolicy::from_u8, &["strict", "lenient"])?;
            }
            "--tail=strict" => cli.tail = TailPolicy::Strict,
            "--tail=lenient" => cli.tail = TailPolicy::Lenient,
            "--block-size" => {
                let value = args.next().ok_or("missing value for --block-size")?;
                cli.block_size = value
                    .parse()
                    .map_err(|_| "invalid --block-size".to_string())?;
            }
            "--block-size=" => return Err("invalid empty --block-size".into()),
            "-i" | "--input" => {
                let value = args.next().ok_or("missing value for --input")?;
                cli.inputs.push(PathBuf::from(value));
            }
            "-o" | "--output" => {
                let value = args.next().ok_or("missing value for --output")?;
                cli.output = Some(PathBuf::from(value));
            }
            "-d" | "--output-dir" => {
                let value = args.next().ok_or("missing value for --output-dir")?;
                cli.output_dir = Some(PathBuf::from(value));
            }
            other if other.starts_with("--") && other.contains('=') => {
                return Err(format!("unsupported option '{other}'"));
            }
            other if other.starts_with('-') && other.len() > 1 => {
                return Err(format!("unknown option '{other}'"));
            }
            other => cli.inputs.push(PathBuf::from(other)),
        }
    }

    if cli.block_size == 0 && std::env::var("BASE64_BATCH_BLOCK_SIZE").is_ok() {
        if let Ok(value) = std::env::var("BASE64_BATCH_BLOCK_SIZE") {
            cli.block_size = value.parse().unwrap_or(0);
        }
    }
    Ok(cli)
}

fn read_input(path: &Path) -> io::Result<Vec<u8>> {
    if path.as_os_str() == OsStr::new("-") {
        let mut bytes = Vec::new();
        io::stdin().read_to_end(&mut bytes)?;
        Ok(bytes)
    } else {
        fs::read(path)
    }
}

fn write_output(path: Option<&Path>, bytes: &[u8]) -> io::Result<()> {
    let write_stdout = || -> io::Result<()> {
        io::stdout().write_all(bytes)?;
        io::stdout().flush()?;
        Ok(())
    };
    match path {
        None => write_stdout(),
        Some(path) if path.as_os_str() == OsStr::new("-") => write_stdout(),
        Some(path) => {
            if let Some(parent) = path.parent() {
                if !parent.as_os_str().is_empty() {
                    fs::create_dir_all(parent)?;
                }
            }
            fs::write(path, bytes)?;
            Ok(())
        }
    }
}

fn output_path_for(input: &Path, command: Command, output_dir: &Path) -> PathBuf {
    let file_name = input
        .file_name()
        .map(OsStr::to_string_lossy)
        .unwrap_or_else(|| "stdin".into());
    let output_name = match command {
        Command::Encode => format!("{file_name}.b64"),
        Command::Decode => {
            if let Some(stripped) = file_name.strip_suffix(".b64url") {
                stripped.to_string()
            } else if let Some(stripped) = file_name.strip_suffix(".b64") {
                stripped.to_string()
            } else {
                format!("{file_name}.decoded")
            }
        }
    };
    output_dir.join(output_name)
}

fn process_bytes(
    command: Command,
    input: &[u8],
    cli: &Cli,
) -> Result<Vec<u8>, base64_batch::DecodeError> {
    match command {
        Command::Encode => Ok(encode_with_options(
            input,
            EncodeOptions {
                alphabet: cli.variant,
                padded: cli.padded,
            },
        )),
        Command::Decode => {
            let options = DecodeOptions {
                alphabet: cli.variant,
                padding: cli.padding,
                tail: cli.tail,
            };
            if cli.block_size != 0 {
                decode_chunked(input, options, cli.block_size)
            } else {
                decode_with_options(input, options)
            }
        }
    }
}

fn run_single(cli: &Cli, input_path: &Path) -> Result<(), String> {
    let input = read_input(input_path)
        .map_err(|error| format!("cannot read {}: {error}", input_path.display()))?;
    let output = process_bytes(cli.command, &input, cli)
        .map_err(|error| format!("{}: {error}", input_path.display()))?;
    write_output(cli.output.as_deref(), &output)
        .map_err(|error| format!("cannot write output: {error}"))?;
    Ok(())
}

fn run_batch(cli: &Cli, inputs: &[PathBuf]) -> i32 {
    let Some(output_dir) = &cli.output_dir else {
        eprintln!("error: multiple inputs require --output-dir");
        return 2;
    };
    if cli.output.is_some() {
        eprintln!("error: --output cannot be combined with multiple inputs (use --output-dir)");
        return 2;
    }
    if let Err(error) = fs::create_dir_all(output_dir) {
        eprintln!(
            "error: cannot create output directory {}: {error}",
            output_dir.display()
        );
        return 2;
    }

    let mut failures = 0usize;
    for input_path in inputs {
        let input = match read_input(input_path) {
            Ok(bytes) => bytes,
            Err(error) => {
                eprintln!("FAIL {}: read error: {error}", input_path.display());
                failures += 1;
                continue;
            }
        };
        let output = match process_bytes(cli.command, &input, cli) {
            Ok(bytes) => bytes,
            Err(error) => {
                eprintln!("FAIL {}: {error}", input_path.display());
                failures += 1;
                continue;
            }
        };
        let output_path = output_path_for(input_path, cli.command, output_dir);
        if let Err(error) = write_output(Some(&output_path), &output) {
            eprintln!(
                "FAIL {}: write {}: {error}",
                input_path.display(),
                output_path.display()
            );
            failures += 1;
        } else {
            eprintln!("OK {} -> {}", input_path.display(), output_path.display());
        }
    }

    if failures == 0 {
        eprintln!("batch complete: {} file(s)", inputs.len());
        0
    } else {
        eprintln!("batch complete with {failures} failure(s)");
        1
    }
}

fn main() -> ExitCode {
    let cli = match parse_args() {
        Ok(cli) => cli,
        Err(error) => {
            eprintln!("error: {error}");
            eprintln!("Run `base64-batch --help` for usage.");
            return ExitCode::from(2);
        }
    };

    let inputs = if cli.inputs.is_empty() {
        vec![PathBuf::from("-")]
    } else {
        cli.inputs.clone()
    };

    let exit_code = if inputs.len() == 1 {
        match run_single(&cli, &inputs[0]) {
            Ok(()) => 0,
            Err(error) => {
                eprintln!("error: {error}");
                1
            }
        }
    } else {
        run_batch(&cli, &inputs)
    };
    ExitCode::from(exit_code as u8)
}
