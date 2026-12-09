use std::alloc::{GlobalAlloc, Layout, System};
use std::fs;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use base64_batch::{
    decode_chunked, decode_into, decode_with_options, decoded_capacity, encode_into,
    encode_with_options, encoded_len, Alphabet, ChunkDecoder, DecodeOptions, EncodeOptions,
    ErrorKind, PaddingPolicy, TailPolicy, THROUGHPUT_GATE_BYTES_PER_SECOND,
};

#[derive(Debug)]
struct Check {
    name: &'static str,
    pass: bool,
    detail: String,
}

struct CountingAllocator {
    allocations: AtomicU64,
    deallocations: AtomicU64,
}

unsafe impl GlobalAlloc for CountingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc(layout);
        if !pointer.is_null() {
            self.allocations.fetch_add(1, Ordering::Relaxed);
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        System.dealloc(pointer, layout);
        self.deallocations.fetch_add(1, Ordering::Relaxed);
    }
}

#[global_allocator]
static ALLOCATOR: CountingAllocator = CountingAllocator {
    allocations: AtomicU64::new(0),
    deallocations: AtomicU64::new(0),
};

fn deterministic_bytes(len: usize, seed: u64) -> Vec<u8> {
    let mut state = seed;
    let mut data = vec![0u8; len];
    for byte in &mut data {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        *byte = (state >> 33) as u8;
    }
    data
}

fn xorshift(mut state: u64) -> u64 {
    state ^= state << 13;
    state ^= state >> 7;
    state ^= state << 17;
    state
}

fn record(checks: &mut Vec<Check>, name: &'static str, result: Result<String, String>) -> bool {
    let (pass, detail) = match result {
        Ok(detail) => (true, detail),
        Err(detail) => (false, detail),
    };
    println!("[{}] {name} — {detail}", if pass { "PASS" } else { "FAIL" });
    checks.push(Check { name, pass, detail });
    pass
}

fn edge_semantics() -> Result<String, String> {
    let vectors = [
        (b"" as &[u8], b"" as &[u8]),
        (b"f", b"Zg=="),
        (b"fo", b"Zm8="),
        (b"foo", b"Zm9v"),
        (b"Hello, World!", b"SGVsbG8sIFdvcmxkIQ=="),
    ];
    for (raw, encoded) in vectors {
        let actual = encode_with_options(raw, EncodeOptions::standard());
        if actual != encoded {
            return Err(format!(
                "encode {raw:?}: got {actual:?}, expected {encoded:?}"
            ));
        }
        let decoded = decode_with_options(encoded, DecodeOptions::default())
            .map_err(|error| error.to_string())?;
        if decoded != raw {
            return Err(format!(
                "decode {encoded:?}: got {decoded:?}, expected {raw:?}"
            ));
        }
    }

    if encode_with_options(&[0xfb, 0xef, 0xbe], EncodeOptions::url()) != b"----" {
        return Err("URL encoding of ++++ case failed".into());
    }
    if encode_with_options(&[0xff, 0xff, 0xff], EncodeOptions::url()) != b"____" {
        return Err("URL encoding of ____ case failed".into());
    }

    let allow_missing = DecodeOptions {
        padding: PaddingPolicy::AllowMissing,
        ..DecodeOptions::default()
    };
    if decode_with_options(b"Zg", allow_missing).map_err(|e| e.to_string())? != b"f" {
        return Err("missing one-char padding did not decode".into());
    }
    if decode_with_options(b"Zm8", allow_missing).map_err(|e| e.to_string())? != b"fo" {
        return Err("missing two-char padding did not decode".into());
    }

    let required = DecodeOptions {
        padding: PaddingPolicy::Required,
        ..DecodeOptions::default()
    };
    for input in [b"Zg".as_slice(), b"Zm8"] {
        let error = decode_with_options(input, required).unwrap_err();
        if error.kind != ErrorKind::MissingPadding || error.offset != input.len() {
            return Err(format!("missing padding error wrong: {error}"));
        }
    }

    let strict = DecodeOptions {
        padding: PaddingPolicy::Required,
        tail: TailPolicy::Strict,
        ..DecodeOptions::default()
    };
    let error = decode_with_options(b"Zh==", strict).unwrap_err();
    if error.kind != ErrorKind::InvalidTrailingBits || error.offset != 1 {
        return Err(format!("strict tail error wrong: {error}"));
    }
    let lenient = DecodeOptions {
        tail: TailPolicy::Lenient,
        ..strict
    };
    if decode_with_options(b"Zh==", lenient).map_err(|e| e.to_string())? != b"f" {
        return Err("lenient tail compatibility failed".into());
    }

    let error_cases: &[(&[u8], ErrorKind, usize)] = &[
        (b"A===", ErrorKind::InvalidPadding, 1),
        (b"AB=C", ErrorKind::InvalidPadding, 2),
        (b"AA==D", ErrorKind::UnexpectedDataAfterPadding, 4),
        (b"Z g", ErrorKind::InvalidCharacter, 1),
        (b"Zm9v\n", ErrorKind::InvalidCharacter, 4),
        (b"Z", ErrorKind::TruncatedQuantum, 1),
    ];
    for (input, kind, offset) in error_cases {
        let error = decode_with_options(input, DecodeOptions::default()).unwrap_err();
        if error.kind != *kind || error.offset != *offset {
            return Err(format!(
                "error case {input:?}: expected {kind:?}@{offset}, got {error:?}"
            ));
        }
    }

    Ok("RFC vectors, URL alphabet, padding modes, strict tails and offsets passed".into())
}

fn chunk_invariance() -> Result<String, String> {
    let block_sizes = [
        1usize, 2, 3, 4, 5, 7, 8, 13, 16, 31, 64, 127, 256, 1024, 4096,
    ];
    let mut cases = 0usize;
    let mut block_runs = 0usize;

    for len in 0..=96usize {
        let payload = deterministic_bytes(len, 0x0120_0120 + len as u64);
        for alphabet in [Alphabet::Standard, Alphabet::UrlSafe] {
            for padded in [true, false] {
                let options = DecodeOptions {
                    alphabet,
                    padding: if padded {
                        PaddingPolicy::Required
                    } else {
                        PaddingPolicy::AllowMissing
                    },
                    tail: TailPolicy::Strict,
                };
                let encoded = encode_with_options(&payload, EncodeOptions { alphabet, padded });
                let expected = decode_with_options(&encoded, options);
                cases += 1;
                for block_size in block_sizes {
                    let actual = decode_chunked(&encoded, options, block_size);
                    if actual != expected {
                        return Err(format!(
                            "chunk mismatch len={len} alphabet={alphabet:?} padded={padded} block={block_size}"
                        ));
                    }
                    block_runs += 1;
                }
            }
        }
    }

    let mut state = 0x9999_aaaa_bbbb_ccccu64;
    let payload = deterministic_bytes(512 * 1024, 0x5151_0120);
    let mut encoded = encode_with_options(&payload, EncodeOptions::url());
    let corrupt_at = 200_003usize;
    encoded[corrupt_at] = 0xff;
    let options = DecodeOptions::url_allow_missing();
    let expected = decode_with_options(&encoded, options).unwrap_err();
    if expected.kind != ErrorKind::InvalidCharacter || expected.offset != corrupt_at {
        return Err(format!("large corrupt expected offset wrong: {expected}"));
    }
    for block_size in [1, 2, 3, 17, 64, 128, 4096, 65536] {
        let actual = decode_chunked(&encoded, options, block_size).unwrap_err();
        if actual != expected {
            return Err(format!(
                "large error offset changed at block {block_size}: {actual} vs {expected}"
            ));
        }
        block_runs += 1;
    }

    // Random cut points through a valid 1 MiB URL stream.
    let payload = deterministic_bytes(1024 * 1024, 0x7777_0120);
    let encoded = encode_with_options(&payload, EncodeOptions::url_unpadded());
    let expected = decode_with_options(&encoded, DecodeOptions::url_allow_missing())
        .map_err(|error| error.to_string())?;
    let mut decoder = base64_batch::ChunkDecoder::with_capacity(
        DecodeOptions::url_allow_missing(),
        decoded_capacity(encoded.len()),
    );
    let mut offset = 0;
    while offset < encoded.len() {
        state = xorshift(state);
        let cut = 1 + (state % 97) as usize;
        let end = (offset + cut).min(encoded.len());
        decoder
            .push(&encoded[offset..end])
            .map_err(|e| e.to_string())?;
        offset = end;
    }
    let actual = decoder.finish().map_err(|e| e.to_string())?;
    if actual != expected || actual != payload {
        return Err("random-cut large roundtrip changed bytes".into());
    }

    Ok(format!(
        "{cases} corpora, {block_runs} fixed-block comparisons and random cuts passed"
    ))
}

fn large_roundtrip() -> Result<String, String> {
    let payload = deterministic_bytes(32 * 1024 * 1024, 0x2026_1210);
    for alphabet in [Alphabet::Standard, Alphabet::UrlSafe] {
        let encoded = encode_with_options(
            &payload,
            EncodeOptions {
                alphabet,
                padded: true,
            },
        );
        let options = DecodeOptions {
            alphabet,
            padding: PaddingPolicy::Required,
            tail: TailPolicy::Strict,
        };
        let decoded = decode_with_options(&encoded, options).map_err(|e| e.to_string())?;
        if decoded != payload {
            return Err(format!("32 MiB {alphabet:?} roundtrip differs"));
        }
    }
    Ok("two 32 MiB standard/URL roundtrips are byte-identical".into())
}

fn median_duration(mut durations: Vec<std::time::Duration>) -> std::time::Duration {
    durations.sort();
    durations[durations.len() / 2]
}

fn throughput_gate(bytes: usize, runs: usize) -> Result<(f64, f64, String), String> {
    let raw_len = bytes - bytes % 3;
    let input = deterministic_bytes(raw_len, 0xbeef_0120);
    let encode_options = EncodeOptions::standard();
    let decode_options = DecodeOptions::default();
    let encoded = encode_with_options(&input, encode_options);
    let mut encode_buffer = vec![0u8; encoded.len()];
    let mut decode_buffer = vec![0u8; decoded_capacity(encoded.len())];

    for _ in 0..2 {
        encode_into(&input, encode_options, &mut encode_buffer).unwrap();
        decode_into(&encoded, decode_options, &mut decode_buffer).unwrap();
    }

    let mut encode_times = Vec::with_capacity(runs);
    let mut decode_times = Vec::with_capacity(runs);
    for _ in 0..runs {
        let start = Instant::now();
        let written = encode_into(&input, encode_options, &mut encode_buffer).unwrap();
        std::hint::black_box(written);
        encode_times.push(start.elapsed());

        let start = Instant::now();
        let written = decode_into(&encoded, decode_options, &mut decode_buffer).unwrap();
        std::hint::black_box(written);
        decode_times.push(start.elapsed());
    }

    let encode_median = median_duration(encode_times);
    let decode_median = median_duration(decode_times);
    let encode_rate = raw_len as f64 / encode_median.as_secs_f64();
    let decode_rate = encoded.len() as f64 / decode_median.as_secs_f64();
    let gate = THROUGHPUT_GATE_BYTES_PER_SECOND as f64;
    if encode_rate < gate || decode_rate < gate {
        return Err(format!(
            "gate failed: encode {:.3} GB/s, decode {:.3} GB/s (gate 2.500 GB/s)",
            encode_rate / 1e9,
            decode_rate / 1e9
        ));
    }
    let detail = format!(
        "{} MiB raw; median encode {:.3} GB/s, decode {:.3} GB/s",
        raw_len / 1048576,
        encode_rate / 1e9,
        decode_rate / 1e9
    );
    Ok((encode_rate, decode_rate, detail))
}

fn memory_gate() -> Result<String, String> {
    let input = deterministic_bytes(8 * 1024 * 1024, 0x4d45_4d4f_7279_0120);
    let encode_options = EncodeOptions::standard();
    let encoded_length = encoded_len(input.len(), true);
    let mut encoded = vec![0u8; encoded_length];

    let decode_options = DecodeOptions::default();
    let decode_capacity = decoded_capacity(encoded_length);
    let mut decoded = vec![0u8; decode_capacity];

    ALLOCATOR.allocations.store(0, Ordering::Relaxed);
    ALLOCATOR.deallocations.store(0, Ordering::Relaxed);

    encode_into(&input, encode_options, &mut encoded)
        .ok_or_else(|| "encode output buffer was too small".to_string())?;
    let decoded_length =
        decode_into(&encoded, decode_options, &mut decoded).map_err(|error| error.to_string())?;

    let allocations = ALLOCATOR.allocations.load(Ordering::Relaxed);
    let deallocations = ALLOCATOR.deallocations.load(Ordering::Relaxed);
    if allocations != 0 || deallocations != 0 {
        return Err(format!(
            "codec _into path allocated {allocations} objects and freed {deallocations}; expected zero"
        ));
    }
    if decoded_length != input.len() || decoded[..decoded_length] != input[..] {
        return Err("memory-gate roundtrip bytes differ".into());
    }

    let io_bytes = input.len() + encoded.len();
    let codec_static_bytes =
        std::mem::size_of::<Alphabet>() + 2 * 256 + 2 * 64 + std::mem::size_of::<ChunkDecoder>();
    let budget = (io_bytes as f64 * base64_batch::EXTRA_MEMORY_RATIO_LIMIT) as usize;
    if codec_static_bytes > budget {
        return Err(format!(
            "static codec overhead {codec_static_bytes} B exceeds 2% budget {budget} B for IO {io_bytes} B"
        ));
    }
    Ok(format!(
        "zero transient heap objects; static/state {codec_static_bytes} B <= 2% budget {budget} B (IO {io_bytes} B)"
    ))
}

fn write_report(path: &Path, checks: &[Check], metrics: &[(String, f64)]) -> std::io::Result<()> {
    let timestamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0);
    let overall = checks.iter().all(|check| check.pass);
    let mut json = String::new();
    json.push_str("{\n");
    json.push_str("  \"tool\": \"base64-acceptance\",\n");
    json.push_str(&format!("  \"timestamp_unix\": {timestamp},\n"));
    json.push_str(&format!("  \"overall_pass\": {overall},\n"));
    json.push_str(&format!(
        "  \"throughput_gate_bytes_per_second\": {THROUGHPUT_GATE_BYTES_PER_SECOND},\n"
    ));
    json.push_str("  \"checks\": [\n");
    for (index, check) in checks.iter().enumerate() {
        let comma = if index + 1 == checks.len() { "" } else { "," };
        let detail = check.detail.replace('\\', "\\\\").replace('"', "\\\"");
        json.push_str(&format!(
            "    {{\"name\":\"{}\",\"pass\":{},\"detail\":\"{detail}\"}}{comma}\n",
            check.name, check.pass
        ));
    }
    json.push_str("  ],\n  \"metrics\": {");
    for (index, (name, value)) in metrics.iter().enumerate() {
        let comma = if index + 1 == metrics.len() { "" } else { "," };
        json.push_str(&format!("\"{name}\": {value:.6}{comma}"));
    }
    json.push_str("}\n}\n");
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(path, json)?;
    Ok(())
}

fn main() -> std::process::ExitCode {
    let mut json_path = Path::new("artifacts/acceptance-report.json").to_path_buf();
    let mut bytes = 64 * 1024 * 1024usize;
    let mut runs = 5usize;
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--json" => json_path = Path::new(&args.next().unwrap_or_default()).to_path_buf(),
            "--bytes" => bytes = args.next().unwrap_or_default().parse().unwrap_or(bytes),
            "--runs" => runs = args.next().unwrap_or_default().parse().unwrap_or(runs),
            "-h" | "--help" => {
                println!("usage: base64-acceptance [--json PATH] [--bytes N] [--runs N]");
                return std::process::ExitCode::from(0);
            }
            other => eprintln!("unknown argument {other}"),
        }
    }
    if let Ok(value) = std::env::var("BASE64_ACCEPTANCE_BYTES") {
        if let Ok(parsed) = value.parse() {
            bytes = parsed;
        }
    }

    let mut checks = Vec::new();
    let mut all_pass = true;
    all_pass |= record(&mut checks, "edge_vectors_and_semantics", edge_semantics());
    all_pass |= record(&mut checks, "chunk_size_invariance", chunk_invariance());
    all_pass |= record(
        &mut checks,
        "large_roundtrip_byte_identity",
        large_roundtrip(),
    );

    let mut metrics = Vec::new();
    let throughput_result = throughput_gate(bytes, runs);
    match throughput_result {
        Ok((encode_rate, decode_rate, detail)) => {
            metrics.push(("encode_rate_bytes_per_second".into(), encode_rate));
            metrics.push(("decode_rate_bytes_per_second".into(), decode_rate));
            all_pass |= record(&mut checks, "throughput_2_5_gbps", Ok(detail));
        }
        Err(detail) => {
            all_pass |= record(&mut checks, "throughput_2_5_gbps", Err(detail));
        }
    }

    let memory_result = memory_gate();
    match memory_result {
        Ok(detail) => all_pass |= record(&mut checks, "extra_memory_within_2_percent", Ok(detail)),
        Err(detail) => {
            all_pass |= record(&mut checks, "extra_memory_within_2_percent", Err(detail))
        }
    }

    if let Err(error) = write_report(&json_path, &checks, &metrics) {
        eprintln!("failed to write report {}: {error}", json_path.display());
        return std::process::ExitCode::from(2);
    }
    println!("\nreport: {}", json_path.display());
    if all_pass {
        println!("OVERALL: ALL ACCEPTANCE GATES PASSED");
        std::process::ExitCode::from(0)
    } else {
        eprintln!("OVERALL: ACCEPTANCE FAILED");
        std::process::ExitCode::from(1)
    }
}
