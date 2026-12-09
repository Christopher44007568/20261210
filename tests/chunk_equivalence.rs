use base64_batch::{
    decode_chunked, decode_with_options, decoded_capacity, encode_with_options, Alphabet,
    ChunkDecoder, DecodeOptions, EncodeOptions, ErrorKind, PaddingPolicy, TailPolicy,
};

fn xorshift64(state: &mut u64) -> u64 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    *state = x;
    x
}

fn random_bytes(len: usize, seed: u64) -> Vec<u8> {
    let mut state = seed;
    let mut result = Vec::with_capacity(len);
    while result.len() < len {
        result.extend_from_slice(&xorshift64(&mut state).to_le_bytes());
    }
    result.truncate(len);
    result
}

fn compare_results(
    one_shot: Result<Vec<u8>, base64_batch::DecodeError>,
    chunked: Result<Vec<u8>, base64_batch::DecodeError>,
    input: &[u8],
    block_size: usize,
) {
    match (one_shot, chunked) {
        (Ok(expected), Ok(actual)) => assert_eq!(actual, expected, "block={block_size} input={input:?}"),
        (Err(expected), Err(actual)) => {
            assert_eq!(actual, expected, "error mismatch block={block_size} input={input:?}")
        }
        (Ok(expected), Err(error)) => {
            panic!("chunked failed block={block_size} input={input:?}: {error}; expected {expected:?}")
        }
        (Err(expected), Ok(actual)) => panic!(
            "chunked succeeded block={block_size} input={input:?}; expected {expected:?}, got {actual:?}"
        ),
    }
}

fn corpus() -> Vec<(Vec<u8>, DecodeOptions)> {
    let mut corpus = Vec::new();
    let fixed: &[(&[u8], DecodeOptions)] = &[
        (b"", DecodeOptions::default()),
        (b"Zg==", DecodeOptions::default()),
        (b"Zg", DecodeOptions::default()),
        (b"Zm8=", DecodeOptions::default()),
        (b"Zm8", DecodeOptions::default()),
        (b"Zm9v", DecodeOptions::default()),
        (b"Zh==", DecodeOptions::default()),
        (b"Zm9=", DecodeOptions::default()),
        (b"A===", DecodeOptions::default()),
        (b"AB=C", DecodeOptions::default()),
        (b"AB==D", DecodeOptions::default()),
        (b"ABCD=", DecodeOptions::default()),
        (b"Zm9v====", DecodeOptions::default()),
        (b"Z g", DecodeOptions::default()),
        (b"Zm9v\n", DecodeOptions::default()),
        (
            b"----",
            DecodeOptions {
                alphabet: Alphabet::UrlSafe,
                ..DecodeOptions::default()
            },
        ),
        (
            b"____",
            DecodeOptions {
                alphabet: Alphabet::UrlSafe,
                ..DecodeOptions::default()
            },
        ),
        (
            b"-_-_",
            DecodeOptions {
                alphabet: Alphabet::UrlSafe,
                padding: PaddingPolicy::AllowMissing,
                tail: TailPolicy::Strict,
            },
        ),
    ];
    for (input, options) in fixed {
        corpus.push((input.to_vec(), *options));
    }

    for len in 0..=160usize {
        let payload = random_bytes(len, 0x7711_0120 + len as u64);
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
                let mut mutated = encoded.clone();
                mutate_tail(&mut mutated, len);
                let lenient = DecodeOptions {
                    tail: TailPolicy::Lenient,
                    ..options
                };
                corpus.push((encoded, options));
                corpus.push((mutated, lenient));
            }
        }
    }
    corpus
}

fn mutate_tail(encoded: &mut [u8], seed_len: usize) {
    if encoded.is_empty() {
        return;
    }
    let tail_offset = if seed_len % 3 == 0 {
        0
    } else {
        1 + seed_len % 2
    };
    let index = encoded.len().saturating_sub(tail_offset + 1);
    encoded[index] = match encoded[index] {
        b'A' => b'B',
        b'B' => b'C',
        _ => b'A',
    }
}

#[test]
fn every_fixed_block_size_matches_whole_input() {
    for (input, options) in corpus() {
        let one_shot = decode_with_options(&input, options);
        for block_size in 1..=64usize {
            let chunked = decode_chunked(&input, options, block_size);
            compare_results(one_shot.clone(), chunked, &input, block_size);
        }
    }
}

#[test]
fn random_cut_sequences_match_whole_input() {
    let mut state = 0x1234_5678_9abc_def0u64;
    for case in 0..120u64 {
        let len = 1 + (xorshift64(&mut state) % 4096) as usize;
        let payload = random_bytes(len, 0xabc0_0120 + case);
        let encoded = base64_batch::encode_url(&payload);
        let options = DecodeOptions::url_allow_missing();
        let expected = decode_with_options(&encoded, options).unwrap();

        let mut decoder = ChunkDecoder::with_capacity(options, decoded_capacity(encoded.len()));
        let mut offset = 0usize;
        while offset < encoded.len() {
            let cut = 1 + (xorshift64(&mut state) % 37) as usize;
            let end = (offset + cut).min(encoded.len());
            decoder.push(&encoded[offset..end]).unwrap();
            offset = end;
        }
        let actual = decoder.finish().unwrap();
        assert_eq!(actual, expected);
    }
}

#[test]
fn error_offsets_are_invariant_for_large_mutated_stream() {
    let payload = random_bytes(256 * 1024, 0x0120_0120_0120_0120);
    let mut encoded = base64_batch::encode(&payload);
    let error_offset = 123_456usize;
    encoded[error_offset] = 0x00;

    let expected = decode_with_options(&encoded, DecodeOptions::default()).unwrap_err();
    assert_eq!(expected.kind, ErrorKind::InvalidCharacter);
    assert_eq!(expected.offset, error_offset);

    for block_size in [1, 2, 3, 7, 16, 31, 64, 127, 256, 4096, 65536] {
        let actual = decode_chunked(&encoded, DecodeOptions::default(), block_size).unwrap_err();
        assert_eq!(actual, expected, "block_size={block_size}");
    }
}

#[test]
fn zero_block_size_is_rejected() {
    assert_eq!(
        decode_chunked(b"Zm9v", DecodeOptions::default(), 0)
            .unwrap_err()
            .kind,
        ErrorKind::InvalidArgument
    );
}
