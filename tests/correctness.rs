use base64_batch::{
    decode, decode_url, decode_with_options, encode, encode_url, encode_with_options, Alphabet,
    DecodeOptions, EncodeOptions, ErrorKind, PaddingPolicy, TailPolicy,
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

fn options(alphabet: Alphabet, padding: PaddingPolicy, tail: TailPolicy) -> DecodeOptions {
    DecodeOptions {
        alphabet,
        padding,
        tail,
    }
}

#[test]
fn rfc_known_vectors_and_empty_input() {
    assert_eq!(encode(b""), b"");
    assert_eq!(encode(b"f"), b"Zg==");
    assert_eq!(encode(b"fo"), b"Zm8=");
    assert_eq!(encode(b"foo"), b"Zm9v");
    assert_eq!(encode(b"Hello, World!"), b"SGVsbG8sIFdvcmxkIQ==");
    assert_eq!(encode(b"Man"), b"TWFu");
    assert_eq!(encode(b"Ma"), b"TWE=");
    assert_eq!(encode(b"M"), b"TQ==");

    assert_eq!(decode(b"").unwrap(), b"");
    assert_eq!(decode(b"Zg==").unwrap(), b"f");
    assert_eq!(decode(b"Zm8=").unwrap(), b"fo");
    assert_eq!(decode(b"Zm9v").unwrap(), b"foo");
    assert_eq!(decode(b"SGVsbG8sIFdvcmxkIQ==").unwrap(), b"Hello, World!");
}

#[test]
fn standard_and_url_alphabets_are_byte_exact() {
    assert_eq!(encode(&[0xfb, 0xef, 0xbe]), b"++++");
    assert_eq!(encode(&[0xff, 0xff, 0xff]), b"////");
    assert_eq!(encode_url(&[0xfb, 0xef, 0xbe]), b"----");
    assert_eq!(encode_url(&[0xff, 0xff, 0xff]), b"____");

    let url_payload = b"https://example.com/path?q=1&x=2";
    let url_encoded = encode_url(url_payload);
    assert!(!url_encoded.contains(&b'+'));
    assert!(!url_encoded.contains(&b'/'));
    assert_eq!(decode_url(&url_encoded).unwrap(), url_payload);

    let standard_encoded = encode(url_payload);
    assert_eq!(decode(&standard_encoded).unwrap(), url_payload);

    let standard_error = decode_with_options(
        b"----",
        options(
            Alphabet::Standard,
            PaddingPolicy::AllowMissing,
            TailPolicy::Strict,
        ),
    )
    .unwrap_err();
    assert_eq!(standard_error.kind, ErrorKind::InvalidCharacter);
    assert_eq!(standard_error.offset, 0);

    let url_error = decode_with_options(
        b"++++",
        options(
            Alphabet::UrlSafe,
            PaddingPolicy::AllowMissing,
            TailPolicy::Strict,
        ),
    )
    .unwrap_err();
    assert_eq!(url_error.kind, ErrorKind::InvalidCharacter);
    assert_eq!(url_error.offset, 0);
}

#[test]
fn missing_padding_modes_have_deterministic_results() {
    let missing_one = b"Zg";
    let missing_two = b"Zm8";

    assert_eq!(decode(missing_one).unwrap(), b"f");
    assert_eq!(decode(missing_two).unwrap(), b"fo");

    let allow = options(
        Alphabet::Standard,
        PaddingPolicy::AllowMissing,
        TailPolicy::Strict,
    );
    assert_eq!(decode_with_options(missing_one, allow).unwrap(), b"f");
    assert_eq!(decode_with_options(missing_two, allow).unwrap(), b"fo");

    let required = options(
        Alphabet::Standard,
        PaddingPolicy::Required,
        TailPolicy::Strict,
    );
    let error = decode_with_options(missing_one, required).unwrap_err();
    assert_eq!(error.kind, ErrorKind::MissingPadding);
    assert_eq!(error.offset, missing_one.len());
    let error = decode_with_options(missing_two, required).unwrap_err();
    assert_eq!(error.kind, ErrorKind::MissingPadding);
    assert_eq!(error.offset, missing_two.len());

    assert_eq!(decode_with_options(b"Zg==", required).unwrap(), b"f");
    assert_eq!(decode_with_options(b"Zm8=", required).unwrap(), b"fo");
}

#[test]
fn strict_trailing_bits_and_lenient_compatibility() {
    let strict = options(
        Alphabet::Standard,
        PaddingPolicy::Required,
        TailPolicy::Strict,
    );
    let lenient = options(
        Alphabet::Standard,
        PaddingPolicy::Required,
        TailPolicy::Lenient,
    );

    let bad_one_tail = b"Zh==";
    let error = decode_with_options(bad_one_tail, strict).unwrap_err();
    assert_eq!(error.kind, ErrorKind::InvalidTrailingBits);
    assert_eq!(error.offset, 1);
    assert_eq!(decode_with_options(bad_one_tail, lenient).unwrap(), b"f");

    let bad_two_tail = b"Zm9=";
    let error = decode_with_options(bad_two_tail, strict).unwrap_err();
    assert_eq!(error.kind, ErrorKind::InvalidTrailingBits);
    assert_eq!(error.offset, 2);
    assert_eq!(decode_with_options(bad_two_tail, lenient).unwrap(), b"fo");

    let missing_bad_tail = b"Zm9";
    let allow_strict = options(
        Alphabet::Standard,
        PaddingPolicy::AllowMissing,
        TailPolicy::Strict,
    );
    let error = decode_with_options(missing_bad_tail, allow_strict).unwrap_err();
    assert_eq!(error.kind, ErrorKind::InvalidTrailingBits);
    assert_eq!(error.offset, 2);

    let allow_lenient = options(
        Alphabet::Standard,
        PaddingPolicy::AllowMissing,
        TailPolicy::Lenient,
    );
    assert_eq!(
        decode_with_options(missing_bad_tail, allow_lenient).unwrap(),
        b"fo"
    );
}

#[test]
fn malformed_padding_offsets_are_precise() {
    let cases: &[(&[u8], ErrorKind, usize)] = &[
        (b"A===", ErrorKind::InvalidPadding, 1),
        (b"AB=C", ErrorKind::InvalidPadding, 2),
        (b"X=X=", ErrorKind::InvalidPadding, 1),
        (b"AB==D", ErrorKind::InvalidTrailingBits, 1),
        (b"AA==D", ErrorKind::UnexpectedDataAfterPadding, 4),
        (b"ABCD=", ErrorKind::InvalidPadding, 4),
        (b"Zm9v====", ErrorKind::InvalidPadding, 4),
        (b"Z g", ErrorKind::InvalidCharacter, 1),
        (b"Zm9v\n", ErrorKind::InvalidCharacter, 4),
        (b"Z", ErrorKind::TruncatedQuantum, 1),
    ];
    for (input, kind, offset) in cases {
        let error = decode(input).unwrap_err();
        assert_eq!(error.kind, *kind, "input {input:?}");
        assert_eq!(error.offset, *offset, "input {input:?}");
    }
}

#[test]
fn random_roundtrips_all_lengths_and_variants() {
    for len in 0..=512usize {
        let payload = random_bytes(len, 0x517a_7e2f_9b1d_0000 + len as u64);

        for alphabet in [Alphabet::Standard, Alphabet::UrlSafe] {
            let padded = encode_with_options(
                &payload,
                EncodeOptions {
                    alphabet,
                    padded: true,
                },
            );
            let decoded = decode_with_options(
                &padded,
                options(alphabet, PaddingPolicy::Required, TailPolicy::Strict),
            )
            .unwrap_or_else(|error| {
                panic!("padded roundtrip failed len={len} alphabet={alphabet:?}: {error}")
            });
            assert_eq!(decoded, payload);

            let unpadded = encode_with_options(
                &payload,
                EncodeOptions {
                    alphabet,
                    padded: false,
                },
            );
            let decoded = decode_with_options(
                &unpadded,
                options(alphabet, PaddingPolicy::AllowMissing, TailPolicy::Strict),
            )
            .unwrap_or_else(|error| panic!("unpadded roundtrip failed len={len}: {error}"));
            assert_eq!(decoded, payload);
        }
    }
}

#[test]
fn large_random_roundtrip_is_byte_identical() {
    let payload = random_bytes(8 * 1024 * 1024, 0x2026_1210_0120_0001);
    let encoded = encode_url(&payload);
    let decoded = decode_url(&encoded).expect("large URL payload decodes");
    assert_eq!(decoded.len(), payload.len());
    assert_eq!(decoded, payload);

    let encoded = encode(&payload);
    let decoded = decode(&encoded).expect("large standard payload decodes");
    assert_eq!(decoded, payload);
}
