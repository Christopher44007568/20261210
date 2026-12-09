use ordered_stream_merge::{
    full_reference, BlockSource, HeapChunkMerger, MergeOptions, MergedItem, MultiWayMerger,
    ParallelMergeOptions, ParallelMultiWayMerger, Record, RunHeapMerger, VecBlockSource,
};
use std::cell::Cell;
use std::rc::Rc;

type Item = Record<i64, u64>;
type SourceBlocks = Vec<Vec<Item>>;

fn lcg(seed: u64) -> u64 {
    let mut state = seed | 1;
    state = state
        .wrapping_mul(6364136223846793005)
        .wrapping_add(1442695040888963407);
    state
}

fn random_sources(
    seed: u64,
    source_count: usize,
    total_per_source: usize,
    block_size: usize,
    tie_mod: i64,
) -> Vec<SourceBlocks> {
    let mut rng = seed;
    let mut sources = Vec::with_capacity(source_count);
    for source in 0..source_count {
        let count = if source % 17 == 0 {
            0
        } else if source % 11 == 0 {
            total_per_source / 4
        } else {
            total_per_source
        };
        let mut values = Vec::with_capacity(count);
        for local in 0..count {
            rng = lcg(rng.wrapping_add((source as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15)));
            let raw = (rng >> 11) as i64;
            let key = if tie_mod > 0 { raw % tie_mod } else { raw };
            values.push(Record::new(key, ((source as u64) << 32) | local as u64));
        }
        values.sort_by(|left, right| left.key.cmp(&right.key).then(left.value.cmp(&right.value)));

        let mut blocks = Vec::new();
        let mut start = 0;
        while start < values.len() {
            let size = block_size.max(1) + (lcg(rng) as usize % 7);
            let end = (start + size).min(values.len());
            blocks.push(values[start..end].to_vec());
            start = end;
            rng = lcg(rng);
        }
        if source % 13 == 0 {
            blocks.insert(0, Vec::new());
            blocks.push(Vec::new());
        }
        sources.push(blocks);
    }
    sources
}

fn run_barrier(sources: &[SourceBlocks], chunk_size: usize) -> Vec<MergedItem<Item>> {
    let sources = sources
        .iter()
        .cloned()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = MultiWayMerger::new(sources, MergeOptions { chunk_size });
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_chunk(chunk_size);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    output
}

fn run_heap(sources: &[SourceBlocks], chunk_size: usize) -> Vec<MergedItem<Item>> {
    let sources = sources
        .iter()
        .cloned()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = HeapChunkMerger::new(sources, chunk_size);
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_chunk(chunk_size);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    output
}

fn run_runheap(sources: &[SourceBlocks], chunk_size: usize) -> Vec<MergedItem<Item>> {
    let sources = sources
        .iter()
        .cloned()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = RunHeapMerger::new(sources, chunk_size);
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_batch(chunk_size);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    output
}

fn assert_exact_reference(sources: &[SourceBlocks], chunk_size: usize) {
    let reference = full_reference(sources);
    let optimized = run_barrier(sources, chunk_size);
    assert_eq!(
        optimized.len(),
        reference.len(),
        "chunk {chunk_size} length"
    );
    for (index, (actual, expected)) in optimized.iter().zip(reference.iter()).enumerate() {
        assert_eq!(actual, expected, "chunk {chunk_size} at record {index}");
        let ordering = actual.compare_merge_order(expected);
        assert_eq!(ordering, std::cmp::Ordering::Equal);
    }
    let heap = run_heap(sources, chunk_size);
    assert_eq!(
        heap.len(),
        reference.len(),
        "heap chunk {chunk_size} length"
    );
    for (index, (actual, expected)) in heap.iter().zip(reference.iter()).enumerate() {
        assert_eq!(
            actual, expected,
            "heap chunk {chunk_size} at record {index}"
        );
    }
    let runheap = run_runheap(sources, chunk_size);
    assert_eq!(
        runheap.len(),
        reference.len(),
        "runheap chunk {chunk_size} length"
    );
    for (index, (actual, expected)) in runheap.iter().zip(reference.iter()).enumerate() {
        assert_eq!(
            actual, expected,
            "runheap chunk {chunk_size} at record {index}"
        );
    }
}

#[test]
fn empty_sources_and_empty_blocks_produce_empty_output() {
    let sources: Vec<SourceBlocks> = vec![
        Vec::new(),
        vec![Vec::new()],
        vec![Vec::new(), Vec::new()],
        vec![vec![]],
    ];
    assert_exact_reference(&sources, 1);
    assert!(run_barrier(&sources, 16).is_empty());
    assert!(run_heap(&sources, 16).is_empty());
}

#[test]
fn explicit_ties_follow_source_priority_and_source_order() {
    let sources: Vec<SourceBlocks> = vec![
        vec![vec![Record::new(1, 10), Record::new(1, 11)]],
        vec![
            vec![Record::new(1, 20)],
            vec![Record::new(1, 21), Record::new(2, 22)],
        ],
        vec![Vec::new()],
        vec![vec![
            Record::new(1, 30),
            Record::new(1, 31),
            Record::new(2, 32),
        ]],
    ];
    let output = run_barrier(&sources, 2);
    let actual = output
        .iter()
        .map(|item| (item.source, item.item.key, item.item.value, item.sequence))
        .collect::<Vec<_>>();
    let expected = vec![
        (0, 1, 10, 0),
        (0, 1, 11, 1),
        (1, 1, 20, 0),
        (1, 1, 21, 1),
        (3, 1, 30, 0),
        (3, 1, 31, 1),
        (1, 2, 22, 2),
        (3, 2, 32, 2),
    ];
    assert_eq!(actual, expected);
}

#[test]
fn one_hundred_sources_match_full_reference_across_chunk_sizes() {
    let sources = random_sources(20261210, 100, 1_200, 37, 128);
    for chunk_size in [1, 2, 3, 7, 32, 64, 257, 4_096] {
        assert_exact_reference(&sources, chunk_size);
    }
}

#[test]
fn randomized_high_cardinality_streams_are_stable() {
    for seed in 0..24 {
        let sources = random_sources(0x1234_0000 + seed, 37, 900, 64, 0);
        assert_exact_reference(&sources, 13 + seed as usize % 97);
    }
}

#[test]
fn randomized_high_tie_streams_are_stable() {
    for seed in 0..24 {
        let sources = random_sources(0x5678_0000 + seed, 100, 1_500, 128, 16);
        assert_exact_reference(&sources, 5 + seed as usize % 129);
    }
}

#[test]
fn string_keys_use_ordinary_order() {
    let sources: Vec<Vec<Vec<Record<String, u8>>>> = vec![
        vec![vec![
            Record::new("apple".to_string(), 1),
            Record::new("banana".to_string(), 2),
        ]],
        vec![vec![Record::new("apple".to_string(), 3)]],
    ];
    let reference = full_reference(&sources);
    let merger = MultiWayMerger::with_default_options(
        sources.into_iter().map(VecBlockSource::new).collect(),
    );
    let output = merger.collect_all();
    assert_eq!(output, reference);
    assert_eq!(
        output
            .iter()
            .map(|item| item.item.key.as_str())
            .collect::<Vec<_>>(),
        vec!["apple", "apple", "banana"]
    );
}

struct ClosingSource {
    calls: Rc<Cell<usize>>,
    first: Vec<Item>,
    second_closed: bool,
}

impl BlockSource for ClosingSource {
    type Item = Item;

    fn next_block(&mut self) -> Option<Vec<Item>> {
        let call = self.calls.get() + 1;
        self.calls.set(call);
        if call == 1 {
            Some(std::mem::take(&mut self.first))
        } else if call == 2 {
            self.second_closed = true;
            None
        } else {
            panic!("closed source was called again after ending");
        }
    }
}

#[test]
fn closed_source_is_never_reactivated() {
    let calls = Rc::new(Cell::new(0));
    let source = ClosingSource {
        calls: calls.clone(),
        first: vec![Record::new(1, 1), Record::new(2, 2)],
        second_closed: false,
    };
    let mut merger = MultiWayMerger::with_default_options(vec![source]);
    let chunk = merger.next_chunk(10);
    assert_eq!(chunk.len(), 2);
    assert!(merger.is_exhausted());
    assert_eq!(calls.get(), 2);

    // Dropping and reconstructing the iterator path must not call the source
    // again after exhaustion.
    assert!(merger.next_chunk(10).is_empty());
    assert_eq!(calls.get(), 2);
}

#[test]
fn iterator_chunks_have_same_total_order() {
    let sources = random_sources(991, 100, 500, 32, 31);
    let reference = full_reference(&sources);
    let merger = MultiWayMerger::new(
        sources.into_iter().map(VecBlockSource::new).collect(),
        MergeOptions { chunk_size: 100 },
    );
    let mut flattened = Vec::new();
    for chunk in merger {
        assert!(chunk.len() <= 100);
        flattened.extend(chunk);
    }
    assert_eq!(flattened, reference);
}

#[test]
fn parallel_grouped_merger_matches_full_reference() {
    let sources = random_sources(0x7777, 100, 900, 64, 37);
    let reference = full_reference(&sources);
    let sources = sources
        .into_iter()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = ParallelMultiWayMerger::new(
        sources,
        ParallelMergeOptions {
            threads: 4,
            group_chunk: 128,
            channel_capacity: 2,
        },
    );
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_batch(97);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    assert_eq!(output, reference);
}
