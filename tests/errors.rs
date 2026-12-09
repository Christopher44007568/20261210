use dotstream::{parse_bytes, parse_chunks, DotError, ErrorCode};

fn refs(chunks: &[Vec<u8>]) -> Vec<&[u8]> {
    chunks.iter().map(Vec::as_slice).collect()
}

fn parse_chunked_error(input: &str, split: usize) -> DotError {
    let bytes = input.as_bytes();
    let chunks = vec![bytes[..split].to_vec(), bytes[split..].to_vec()];
    parse_chunks(&refs(&chunks)).expect_err("expected parse error")
}

#[test]
fn error_positions_are_stable_for_every_binary_split() {
    let cases = [
        r#"digraph G { a [label="unterminated]; }"#,
        r#"digraph G { /* unterminated comment }"#,
        r#"digraph G { a -> b;"#,
        r#"digraph G { a -> ; }"#,
        r#"digraph G { a:p:q:r [x=1]; }"#,
        r#"a [label="ok"]; b ->"#,
    ];

    for input in cases {
        let whole = parse_bytes(input.as_bytes()).expect_err("expected error");
        for split in 1..input.len() {
            let chunked = parse_chunked_error(input, split);
            assert_eq!(
                chunked, whole,
                "error changed at split {split} for {input:?}"
            );
        }
    }
}

#[test]
fn reports_precise_absolute_offsets() {
    let input = r#"digraph G { a [label="oops]; }"#;
    let error = parse_bytes(input.as_bytes()).unwrap_err();
    assert_eq!(error.code, ErrorCode::UnterminatedString);
    assert_eq!(error.pos.offset, input.find('"').unwrap() as u64);

    let input = "digraph G { /* broken";
    let error = parse_bytes(input.as_bytes()).unwrap_err();
    assert_eq!(error.code, ErrorCode::UnterminatedComment);
    assert_eq!(error.pos.offset, input.find("/*").unwrap() as u64);

    let input = "digraph G { a -> b;";
    let error = parse_bytes(input.as_bytes()).unwrap_err();
    assert_eq!(error.code, ErrorCode::UnclosedScope);
    assert_eq!(error.pos.offset, 0);

    let input = "digraph G { a -> ; }";
    let error = parse_bytes(input.as_bytes()).unwrap_err();
    assert_eq!(error.code, ErrorCode::ExpectedToken);
    assert_eq!(error.pos.offset, input.find(';').unwrap() as u64);
}

#[test]
fn chunk_size_one_matches_whole_error() {
    let input = r#"digraph G { a [label="bad]; }"#;
    let whole = parse_bytes(input.as_bytes()).unwrap_err();
    let chunks: Vec<Vec<u8>> = input.as_bytes().iter().map(|byte| vec![*byte]).collect();
    let chunked = parse_chunks(&refs(&chunks)).unwrap_err();
    assert_eq!(chunked, whole);
}
