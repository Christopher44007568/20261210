use ordered_stream_merge::{
    full_reference, BlockSource, HeapChunkMerger, MergeOptions, MergedItem, MultiWayMerger,
    ParallelMergeOptions, ParallelMultiWayMerger, Record, RunHeapMerger, VecBlockSource,
};
use std::fs;
use std::path::PathBuf;

type Item = Record<i64, u64>;
type SourceBlocks = Vec<Vec<Item>>;
type Workload = Vec<SourceBlocks>;

#[derive(Clone)]
struct Check {
    name: String,
    passed: bool,
    detail: String,
}

fn lcg(state: &mut u64) -> u64 {
    *state = state
        .wrapping_mul(6364136223846793005)
        .wrapping_add(1442695040888963407);
    *state
}

fn random_workload(
    seed: u64,
    sources: usize,
    per_source: usize,
    block_size: usize,
    tie_mod: i64,
) -> Workload {
    let mut master = seed;
    let mut result = Vec::with_capacity(sources);
    for source in 0..sources {
        let count = if source % 19 == 0 {
            0
        } else if source % 13 == 0 {
            per_source / 5
        } else {
            per_source
        };
        let mut records = Vec::with_capacity(count);
        let mut rng = master.wrapping_add((source as u64).wrapping_mul(0x9e37_79b9_7f4a_7c15));
        for local in 0..count {
            lcg(&mut rng);
            let key = if tie_mod > 0 {
                (lcg(&mut rng) % tie_mod as u64) as i64
            } else {
                (lcg(&mut rng) % 1_000_000) as i64
            };
            let value = ((source as u64) << 32) | local as u64;
            records.push(Record::new(key, value));
        }
        records.sort_unstable_by(|left, right| {
            left.key.cmp(&right.key).then(left.value.cmp(&right.value))
        });

        let mut blocks = Vec::new();
        let mut start = 0;
        while start < records.len() {
            let size = (block_size + (lcg(&mut master) as usize % 11)).max(1);
            let end = (start + size).min(records.len());
            blocks.push(records[start..end].to_vec());
            start = end;
        }
        if source % 17 == 0 {
            blocks.insert(0, Vec::new());
            blocks.push(Vec::new());
        }
        result.push(blocks);
    }
    result
}

fn barrier_collect(sources: &Workload, chunk: usize) -> Vec<MergedItem<Item>> {
    let sources = sources
        .iter()
        .cloned()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = MultiWayMerger::new(sources, MergeOptions { chunk_size: chunk });
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_chunk(chunk);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    output
}

fn runheap_collect(sources: &Workload, chunk: usize) -> Vec<MergedItem<Item>> {
    let sources = sources
        .iter()
        .cloned()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = RunHeapMerger::new(sources, chunk);
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_batch(chunk);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    output
}

fn heap_collect(sources: &Workload, chunk: usize) -> Vec<MergedItem<Item>> {
    let sources = sources
        .iter()
        .cloned()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = HeapChunkMerger::new(sources, chunk);
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_chunk(chunk);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    output
}

fn parallel_collect(sources: &Workload, chunk: usize) -> Vec<MergedItem<Item>> {
    let sources = sources
        .iter()
        .cloned()
        .map(VecBlockSource::new)
        .collect::<Vec<_>>();
    let mut merger = ParallelMultiWayMerger::new(
        sources,
        ParallelMergeOptions {
            threads: 4,
            group_chunk: 256,
            channel_capacity: 2,
        },
    );
    let mut output = Vec::new();
    loop {
        let chunk = merger.next_batch(chunk);
        if chunk.is_empty() {
            break;
        }
        output.extend(chunk);
    }
    output
}

fn compare_records(
    checks: &mut Vec<Check>,
    name: &str,
    actual: &[MergedItem<Item>],
    expected: &[MergedItem<Item>],
) {
    if actual.len() != expected.len() {
        checks.push(Check {
            name: name.to_string(),
            passed: false,
            detail: format!(
                "length mismatch: actual={}, expected={}",
                actual.len(),
                expected.len()
            ),
        });
        return;
    }
    for (index, (actual, expected)) in actual.iter().zip(expected.iter()).enumerate() {
        if actual != expected {
            checks.push(Check {
                name: name.to_string(),
                passed: false,
                detail: format!(
                    "first mismatch at record {index}: actual={actual:?}, expected={expected:?}"
                ),
            });
            return;
        }
    }
    checks.push(Check {
        name: name.to_string(),
        passed: true,
        detail: format!("{} records exact", actual.len()),
    });
}

struct CountingClosedSource {
    calls: usize,
    first: Option<Vec<Item>>,
}

impl BlockSource for CountingClosedSource {
    type Item = Item;

    fn next_block(&mut self) -> Option<Vec<Item>> {
        self.calls += 1;
        if self.calls == 1 {
            self.first.take()
        } else {
            None
        }
    }
}

fn run() -> Result<(), String> {
    let json_path = std::env::args()
        .skip(1)
        .collect::<Vec<_>>()
        .windows(2)
        .find(|pair| pair[0] == "--json")
        .map(|pair| PathBuf::from(&pair[1]));

    let mut checks = Vec::new();

    let empty: Workload = vec![Vec::new(), vec![Vec::new()], vec![Vec::new(), Vec::new()]];
    let expected_empty = full_reference(&empty);
    compare_records(
        &mut checks,
        "empty-barrier",
        &barrier_collect(&empty, 1),
        &expected_empty,
    );
    compare_records(
        &mut checks,
        "empty-runheap",
        &runheap_collect(&empty, 1),
        &expected_empty,
    );
    compare_records(
        &mut checks,
        "empty-heap",
        &heap_collect(&empty, 1),
        &expected_empty,
    );

    let ties: Workload = vec![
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
    let expected_ties = full_reference(&ties);
    for chunk in [1, 2, 3, 7, 64] {
        compare_records(
            &mut checks,
            &format!("ties-barrier-chunk-{chunk}"),
            &barrier_collect(&ties, chunk),
            &expected_ties,
        );
        compare_records(
            &mut checks,
            &format!("ties-runheap-chunk-{chunk}"),
            &runheap_collect(&ties, chunk),
            &expected_ties,
        );
    }

    let random = random_workload(20261210, 100, 600, 64, 32);
    let expected_random = full_reference(&random);
    for chunk in [1, 9, 64, 257, 4096] {
        compare_records(
            &mut checks,
            &format!("hundred-random-barrier-chunk-{chunk}"),
            &barrier_collect(&random, chunk),
            &expected_random,
        );
        compare_records(
            &mut checks,
            &format!("hundred-random-runheap-chunk-{chunk}"),
            &runheap_collect(&random, chunk),
            &expected_random,
        );
        compare_records(
            &mut checks,
            &format!("hundred-random-heap-chunk-{chunk}"),
            &heap_collect(&random, chunk),
            &expected_random,
        );
    }
    compare_records(
        &mut checks,
        "hundred-random-parallel",
        &parallel_collect(&random, 97),
        &expected_random,
    );

    let mut closed = CountingClosedSource {
        calls: 0,
        first: Some(vec![Record::new(1, 1), Record::new(2, 2)]),
    };
    let mut merger = MultiWayMerger::with_default_options(vec![&mut closed]);
    let chunk = merger.next_chunk(10);
    let exhausted = merger.is_exhausted();
    drop(merger);
    checks.push(Check {
        name: "closed-source-not-reactivated".to_string(),
        passed: chunk.len() == 2 && exhausted && closed.calls == 2,
        detail: format!(
            "records={}, exhausted={exhausted}, source_calls={}",
            chunk.len(),
            closed.calls
        ),
    });

    let passed = checks.iter().all(|check| check.passed);
    let report = serde_lite_report(&checks, passed);
    println!("{report}");
    if let Some(path) = json_path {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|error| error.to_string())?;
        }
        fs::write(&path, format!("{report}\n")).map_err(|error| error.to_string())?;
    }
    if !passed {
        return Err("one or more acceptance checks failed".into());
    }
    Ok(())
}

fn json_escape(value: &str) -> String {
    value.replace('\\', "\\\\").replace('"', "\\\"")
}

fn serde_lite_report(checks: &[Check], passed: bool) -> String {
    let entries = checks
        .iter()
        .map(|check| {
            format!(
                "{{\"name\":\"{}\",\"passed\":{},\"detail\":\"{}\"}}",
                json_escape(&check.name),
                check.passed,
                json_escape(&check.detail)
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    format!(
        "{{\"schema\":\"ordered-stream-merge-acceptance/v1\",\"status\":\"{}\",\"check_count\":{},\"passed_count\":{},\"checks\":[{entries}]}}",
        if passed { "pass" } else { "fail" },
        checks.len(),
        checks.iter().filter(|check| check.passed).count()
    )
}

fn main() {
    if let Err(error) = run() {
        eprintln!("merge_acceptance: {error}");
        std::process::exit(1);
    }
}
