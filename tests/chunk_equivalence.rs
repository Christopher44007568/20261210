use dotstream::{parse_bytes, parse_chunks, parse_event_chunks, parse_event_trace, Event};

const COMPLEX: &str = include_str!("fixtures/complex.dot");

fn as_refs(chunks: &[Vec<u8>]) -> Vec<&[u8]> {
    chunks.iter().map(Vec::as_slice).collect()
}

fn fixed_chunks(input: &[u8], size: usize) -> Vec<Vec<u8>> {
    input.chunks(size).map(<[u8]>::to_vec).collect()
}

fn lcg(seed: u64) -> u64 {
    seed.wrapping_mul(6364136223846793005)
        .wrapping_add(1442695040888963407)
}

fn random_chunks(input: &[u8], seed: u64, max_size: usize) -> Vec<Vec<u8>> {
    let mut state = seed;
    let mut chunks = Vec::new();
    let mut start = 0;
    while start < input.len() {
        state = lcg(state);
        let span = 1 + (state as usize % max_size.max(1));
        let end = (start + span).min(input.len());
        chunks.push(input[start..end].to_vec());
        start = end;
    }
    chunks
}

fn assert_event_trace_equal(_input: &str, chunks: &[Vec<u8>], whole: &[Event]) {
    let refs = as_refs(chunks);
    let chunked = parse_event_chunks(&refs).expect("chunked parse");
    assert_eq!(chunked, whole, "chunking changed event trace");
}

#[test]
fn every_binary_split_matches_whole_file() {
    let inputs = [
        COMPLEX,
        r#"digraph G { a -> {B C}; X,Y -> P,Q; a:p:e -> b:q:nw [x=1]; }"#,
        r#"a [label="split\"inside { }", comment="x"]; // tail"#,
        "graph { /* unterminated-ish? */ a -> b; }",
    ];

    for input in inputs {
        let whole = parse_event_trace(input.as_bytes()).expect("whole parse");
        for split in 1..input.len() {
            let chunks = vec![
                input.as_bytes()[..split].to_vec(),
                input.as_bytes()[split..].to_vec(),
            ];
            assert_event_trace_equal(input, &chunks, &whole);
        }
    }
}

#[test]
fn fixed_chunk_sizes_and_graph_model_match() {
    let whole_events = parse_event_trace(COMPLEX.as_bytes()).unwrap();
    let whole_graph = parse_bytes(COMPLEX.as_bytes()).unwrap();

    for size in [1, 2, 3, 4, 7, 8, 13, 16, 31, 64, 127, 256, 1024, 4096] {
        let chunks = fixed_chunks(COMPLEX.as_bytes(), size);
        assert_event_trace_equal(COMPLEX, &chunks, &whole_events);

        let refs = as_refs(&chunks);
        let chunked_graph = parse_chunks(&refs).expect("chunked graph");
        assert_eq!(
            chunked_graph, whole_graph,
            "graph model differs at chunk size {size}"
        );
    }
}

#[test]
fn deterministic_random_chunk_boundaries_match() {
    let mut workload = String::new();
    workload.push_str("digraph Random {\n");
    for index in 0..2500 {
        let port = index % 7;
        workload.push_str(&format!(
            "  node_{index}:p{port}:{compass} [label=\"node {index} {{ }}\", color=\"#{index:06x}\"];\n",
            compass = ["n", "ne", "e", "se", "s", "sw", "w", "nw"][index % 8]
        ));
        if index + 1 < 2500 {
            workload.push_str(&format!(
                "  node_{index} -> node_{} [weight={}];\n",
                index + 1,
                index % 17
            ));
        }
    }
    workload.push_str("  subgraph cluster_random { node_0 -> node_2499; }\n}\n");

    let whole_events = parse_event_trace(workload.as_bytes()).unwrap();
    let whole_graph = parse_bytes(workload.as_bytes()).unwrap();

    for seed in 0..96u64 {
        let chunks = random_chunks(
            workload.as_bytes(),
            0x9e3779b97f4a7c15 ^ seed.wrapping_mul(1_000_003),
            4096,
        );
        assert_event_trace_equal(&workload, &chunks, &whole_events);
        let refs = as_refs(&chunks);
        let chunked_graph = parse_chunks(&refs).unwrap();
        assert_eq!(
            chunked_graph, whole_graph,
            "random seed {seed} changed graph"
        );
    }
}

#[test]
fn byte_by_byte_feed_preserves_endpoint_alignment() {
    let input = r#"digraph G { source:out:e -> target:in:nw [label="x"]; }"#;
    let chunks = fixed_chunks(input.as_bytes(), 1);
    let graph = parse_chunks(&as_refs(&chunks)).unwrap();
    assert_eq!(graph.edges.len(), 1);
    let edge = &graph.edges[0];
    assert_eq!(edge.source.id, "source");
    assert_eq!(
        edge.source.port.as_ref().unwrap().name.as_deref(),
        Some("out")
    );
    assert_eq!(
        edge.source.port.as_ref().unwrap().compass.as_deref(),
        Some("e")
    );
    assert_eq!(edge.target.id, "target");
    assert_eq!(
        edge.target.port.as_ref().unwrap().name.as_deref(),
        Some("in")
    );
    assert_eq!(
        edge.target.port.as_ref().unwrap().compass.as_deref(),
        Some("nw")
    );
}

#[test]
fn byte_by_byte_complex_fixture_matches_whole() {
    let chunks = fixed_chunks(COMPLEX.as_bytes(), 1);
    let refs = as_refs(&chunks);
    let events = parse_event_chunks(&refs).expect("byte-wise events");
    let whole_events = parse_event_trace(COMPLEX.as_bytes()).expect("whole events");
    assert_eq!(events, whole_events);

    let graph = parse_chunks(&refs).expect("byte-wise graph");
    let whole_graph = parse_bytes(COMPLEX.as_bytes()).expect("whole graph");
    assert_eq!(graph, whole_graph);
    assert_eq!(graph.edges.len(), 14);
}
