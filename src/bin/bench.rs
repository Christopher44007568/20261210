use std::fs;
use std::io::Write;
use std::process::ExitCode;
use std::time::{Duration, Instant};

use base64_batch::{
    decode_into, decode_with_options, encode_into, encode_with_options, encoded_len, Alphabet,
    DecodeOptions, EncodeOptions, PaddingPolicy, TailPolicy, THROUGHPUT_GATE_BYTES_PER_SECOND,
};

#[derive(Debug)]
struct BenchArgs {
    bytes: usize,
    runs: usize,
    warmup: usize,
    variant: Alphabet,
    json: Option<String>,
    assert_gate: bool,
}

fn parse_args() -> Result<BenchArgs, String> {
    let mut args = BenchArgs {
        bytes: 64 * 1024 * 1024,
        runs: 7,
        warmup: 2,
        variant: Alphabet::Standard,
        json: None,
        assert_gate: false,
    };
    let mut iter = std::env::args().skip(1);
    while let Some(arg) = iter.next() {
        match arg.as_str() {
            "--bytes" => {
                args.bytes = iter
                    .next()
                    .ok_or("missing --bytes")?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--runs" => {
                args.runs = iter
                    .next()
                    .ok_or("missing --runs")?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--warmup" => {
                args.warmup = iter
                    .next()
                    .ok_or("missing --warmup")?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--variant" => {
                let value = iter.next().ok_or("missing --variant")?;
                args.variant = match value.as_str() {
                    "standard" => Alphabet::Standard,
                    "url" => Alphabet::UrlSafe,
                    other => return Err(format!("unknown variant {other}")),
                };
            }
            "--json" => args.json = Some(iter.next().ok_or("missing --json path")?),
            "--assert-gate" => args.assert_gate = true,
            "-h" | "--help" => {
                println!("usage: base64-bench [--bytes N] [--runs N] [--warmup N] [--variant standard|url] [--json PATH] [--assert-gate]");
                std::process::exit(0);
            }
            other => return Err(format!("unknown argument {other}")),
        }
    }
    if args.runs == 0 || args.warmup > args.runs {
        return Err("runs must be positive and warmup <= runs".into());
    }
    Ok(args)
}

fn deterministic_bytes(len: usize) -> Vec<u8> {
    let mut data = vec![0u8; len];
    let mut state = 0x9e3779b97f4a7c15u64;
    let mut offset = 0;
    while offset < len {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        let words = state.to_le_bytes();
        let take = (len - offset).min(8);
        data[offset..offset + take].copy_from_slice(&words[..take]);
        offset += take;
    }
    data
}

fn median(durations: &mut [Duration]) -> Duration {
    durations.sort();
    durations[durations.len() / 2]
}

fn throughput(bytes: usize, duration: Duration) -> f64 {
    bytes as f64 / duration.as_secs_f64()
}

fn bench_runs<F, T>(runs: usize, warmup: usize, mut operation: F) -> Vec<Duration>
where
    F: FnMut() -> T,
{
    for _ in 0..warmup {
        let _result = operation();
    }
    let mut durations = Vec::with_capacity(runs);
    for _ in 0..runs {
        let start = Instant::now();
        let result = operation();
        durations.push(start.elapsed());
        drop(result);
    }
    durations
}

fn report_line(name: &str, bytes: usize, durations: &mut [Duration]) -> (Duration, f64) {
    let median_duration = median(durations);
    let rate = throughput(bytes, median_duration);
    let min_rate = throughput(
        bytes,
        durations.iter().copied().min().unwrap_or(Duration::ZERO),
    );
    let max_rate = throughput(
        bytes,
        durations.iter().copied().max().unwrap_or(Duration::ZERO),
    );
    println!(
        "{name:<28} median={:>8.3} ms  rate={:>8.3} GB/s  range={:.3}-{:.3} GB/s",
        median_duration.as_secs_f64() * 1000.0,
        rate / 1_000_000_000.0,
        min_rate / 1_000_000_000.0,
        max_rate / 1_000_000_000.0
    );
    (median_duration, rate)
}

fn main() -> ExitCode {
    let args = match parse_args() {
        Ok(args) => args,
        Err(error) => {
            eprintln!("error: {error}");
            return ExitCode::from(2);
        }
    };

    // Use a length divisible by three so the primary workload is the full
    // 3->4 quantum path; tail correctness is covered by the acceptance suite.
    let raw_len = args.bytes - args.bytes % 3;
    let input = deterministic_bytes(raw_len);
    let encode_options = EncodeOptions {
        alphabet: args.variant,
        padded: true,
    };
    let decode_options = DecodeOptions {
        alphabet: args.variant,
        padding: PaddingPolicy::AllowMissing,
        tail: TailPolicy::Strict,
    };
    let encoded = encode_with_options(&input, encode_options);
    assert_eq!(encoded.len(), encoded_len(raw_len, true));

    let roundtrip =
        decode_with_options(&encoded, decode_options).expect("generated payload is valid");
    assert_eq!(
        roundtrip, input,
        "benchmark workload round-trip changed bytes"
    );

    let mut encode_buffer = vec![0u8; encoded.len()];
    let mut decode_buffer = vec![0u8; base64_batch::decoded_capacity(encoded.len())];

    println!("base64-batch throughput benchmark");
    println!(
        "variant={} raw_input={} bytes ({:.2} MiB) encoded={} bytes ({:.2} MiB) runs={} warmup={}",
        args.variant.name(),
        raw_len,
        raw_len as f64 / 1048576.0,
        encoded.len(),
        encoded.len() as f64 / 1048576.0,
        args.runs,
        args.warmup
    );
    println!(
        "gate: encode/decode >= {:.2} GB/s (decimal input bytes)",
        THROUGHPUT_GATE_BYTES_PER_SECOND as f64 / 1e9
    );

    let mut public_encode_times = bench_runs(args.runs, args.warmup, || {
        let output = encode_with_options(&input, encode_options);
        std::hint::black_box(output)
    });
    let (public_encode_median, public_encode_rate) =
        report_line("encode public Vec", raw_len, &mut public_encode_times);

    let mut into_encode_times = bench_runs(args.runs, args.warmup, || {
        let written = encode_into(&input, encode_options, &mut encode_buffer).unwrap();
        std::hint::black_box(written);
        std::hint::black_box(&encode_buffer);
    });
    let (into_encode_median, into_encode_rate) =
        report_line("encode into buffer", raw_len, &mut into_encode_times);

    let mut public_decode_times = bench_runs(args.runs, args.warmup, || {
        let output = decode_with_options(&encoded, decode_options).unwrap();
        std::hint::black_box(output)
    });
    let (public_decode_median, public_decode_rate) =
        report_line("decode public Vec", encoded.len(), &mut public_decode_times);

    let mut into_decode_times = bench_runs(args.runs, args.warmup, || {
        let written = decode_into(&encoded, decode_options, &mut decode_buffer).unwrap();
        std::hint::black_box(written);
        std::hint::black_box(&decode_buffer);
    });
    let (into_decode_median, into_decode_rate) =
        report_line("decode into buffer", encoded.len(), &mut into_decode_times);

    let encode_gate = into_encode_rate >= THROUGHPUT_GATE_BYTES_PER_SECOND as f64;
    let decode_gate = into_decode_rate >= THROUGHPUT_GATE_BYTES_PER_SECOND as f64;
    println!(
        "gate core: encode={} ({:.3} GB/s), decode={} ({:.3} GB/s)",
        if encode_gate { "PASS" } else { "FAIL" },
        into_encode_rate / 1e9,
        if decode_gate { "PASS" } else { "FAIL" },
        into_decode_rate / 1e9
    );

    if let Some(path) = &args.json {
        let json = format!(
            r#"{{
  "tool": "base64-bench",
  "variant": "{variant}",
  "raw_bytes": {raw},
  "encoded_bytes": {encoded_bytes},
  "runs": {runs},
  "warmup": {warmup},
  "gate_bytes_per_second": {gate},
  "encode": {{
    "public_median_ns": {pe_ns},
    "public_rate_bytes_per_second": {pe_rate},
    "into_median_ns": {ie_ns},
    "into_rate_bytes_per_second": {ie_rate}
  }},
  "decode": {{
    "public_median_ns": {pd_ns},
    "public_rate_bytes_per_second": {pd_rate},
    "into_median_ns": {id_ns},
    "into_rate_bytes_per_second": {id_rate}
  }},
  "gates": {{
    "encode_2_5_gbps": {encode_gate},
    "decode_2_5_gbps": {decode_gate}
  }}
}}
"#,
            variant = args.variant.name(),
            raw = raw_len,
            encoded_bytes = encoded.len(),
            runs = args.runs,
            warmup = args.warmup,
            gate = THROUGHPUT_GATE_BYTES_PER_SECOND,
            pe_ns = public_encode_median.as_nanos(),
            pe_rate = public_encode_rate,
            ie_ns = into_encode_median.as_nanos(),
            ie_rate = into_encode_rate,
            pd_ns = public_decode_median.as_nanos(),
            pd_rate = public_decode_rate,
            id_ns = into_decode_median.as_nanos(),
            id_rate = into_decode_rate,
            encode_gate = encode_gate,
            decode_gate = decode_gate,
        );
        if let Some(parent) = Path::new(path).parent() {
            fs::create_dir_all(parent).ok();
        }
        let mut file = fs::File::create(path).expect("create JSON report");
        file.write_all(json.as_bytes()).expect("write JSON report");
        println!("wrote {path}");
    }

    if args.assert_gate && (!encode_gate || !decode_gate) {
        eprintln!("throughput gate failed");
        ExitCode::from(1)
    } else {
        ExitCode::from(0)
    }
}

use std::path::Path;
