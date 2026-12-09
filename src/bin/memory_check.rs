use ordered_stream_merge::{BlockSource, MergeOptions, MultiWayMerger, Record, RunHeapMerger};
use std::alloc::{GlobalAlloc, Layout, System};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Instant;

#[derive(Default)]
struct TrackingAllocator {
    live: AtomicU64,
    peak: AtomicU64,
}

impl TrackingAllocator {
    fn reset_peak(&self) -> u64 {
        let live = self.live.load(Ordering::Acquire);
        self.peak.store(live, Ordering::Release);
        live
    }
}

unsafe impl GlobalAlloc for TrackingAllocator {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc(layout);
        if !pointer.is_null() {
            let size = layout.size() as u64;
            let live = self.live.fetch_add(size, Ordering::AcqRel) + size;
            self.peak.fetch_max(live, Ordering::AcqRel);
        }
        pointer
    }

    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        self.live.fetch_sub(layout.size() as u64, Ordering::AcqRel);
        System.dealloc(pointer, layout);
    }
}

#[global_allocator]
static ALLOCATOR: TrackingAllocator = TrackingAllocator {
    live: AtomicU64::new(0),
    peak: AtomicU64::new(0),
};

type Item = Record<i64, u64>;

/// Generates one sorted block at a time and retains no complete source.
struct LazyTieSource {
    source: usize,
    blocks_total: usize,
    block_size: usize,
    next_block: usize,
}

impl BlockSource for LazyTieSource {
    type Item = Item;

    fn next_block(&mut self) -> Option<Vec<Item>> {
        if self.next_block >= self.blocks_total {
            return None;
        }
        let block_index = self.next_block;
        self.next_block += 1;
        let mut block = Vec::with_capacity(self.block_size);
        for local_in_block in 0..self.block_size {
            let local = block_index * self.block_size + local_in_block;
            // Non-decreasing across block boundaries, with repeated tie keys.
            let key = (local as i64 / 8) + (self.source as i64 * 10_000_000);
            let value = ((self.source as u64) << 32) | local as u64;
            block.push(Record::new(key, value));
        }
        Some(block)
    }
}

struct Args {
    engine: String,
    sources: usize,
    block_size: usize,
    blocks_per_source: usize,
    chunk: usize,
    json: Option<PathBuf>,
}

fn parse_args() -> Result<Args, String> {
    let raw: Vec<String> = std::env::args().skip(1).collect();
    let mut args = Args {
        engine: "runheap".to_string(),
        sources: 100,
        block_size: 1_024,
        blocks_per_source: 20,
        chunk: 1_024,
        json: None,
    };
    let mut index = 0;
    while index < raw.len() {
        let flag = &raw[index];
        let value = raw
            .get(index + 1)
            .ok_or_else(|| format!("missing value for {flag}"))?;
        match flag.as_str() {
            "--engine" => args.engine = value.clone(),
            "--sources" => {
                args.sources = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--block-size" => {
                args.block_size = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--blocks-per-source" => {
                args.blocks_per_source = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--chunk" => {
                args.chunk = value
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?
            }
            "--json" => args.json = Some(PathBuf::from(value)),
            other => return Err(format!("unknown argument {other}")),
        }
        index += 2;
    }
    args.sources = args.sources.max(1);
    args.block_size = args.block_size.max(1);
    args.blocks_per_source = args.blocks_per_source.max(1);
    args.chunk = args.chunk.max(1);
    Ok(args)
}

fn verify_and_checksum<I: ordered_stream_merge::MergeItem>(
    chunk: &[ordered_stream_merge::MergedItem<I>],
    previous: &mut Option<ordered_stream_merge::MergedItem<I>>,
    checksum: &mut u64,
    count: &mut u64,
) where
    ordered_stream_merge::MergedItem<I>: Clone,
{
    use std::hash::{Hash, Hasher};
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    for record in chunk {
        if let Some(previous) = previous {
            assert!(
                previous.compare_merge_order(record) <= std::cmp::Ordering::Equal,
                "output order violation during memory check"
            );
            *previous = record.clone();
        } else {
            *previous = Some(record.clone());
        }
        record.source.hash(&mut hasher);
        record.sequence.hash(&mut hasher);
        *count += 1;
    }
    *checksum = hasher.finish();
}

fn main() {
    if let Err(error) = run() {
        eprintln!("memory_check: {error}");
        std::process::exit(1);
    }
}

fn run() -> Result<(), String> {
    let args = parse_args()?;
    let expected_count = args.sources * args.block_size * args.blocks_per_source;
    let current_block_bytes = (args.sources * args.block_size * std::mem::size_of::<Item>()) as u64;

    let sources = (0..args.sources)
        .map(|source| LazyTieSource {
            source,
            blocks_total: args.blocks_per_source,
            block_size: args.block_size,
            next_block: 0,
        })
        .collect::<Vec<_>>();

    let baseline_live;
    let mut previous = None;
    let mut checksum = 0_u64;
    let mut count = 0_u64;
    let started = Instant::now();

    match args.engine.as_str() {
        "runheap" => {
            let mut merger = RunHeapMerger::new(sources, args.chunk);
            baseline_live = ALLOCATOR.reset_peak();
            loop {
                let chunk = merger.next_batch(args.chunk);
                if chunk.is_empty() {
                    break;
                }
                verify_and_checksum(&chunk, &mut previous, &mut checksum, &mut count);
            }
        }
        "barrier" => {
            let mut merger = MultiWayMerger::new(
                sources,
                MergeOptions {
                    chunk_size: args.chunk,
                },
            );
            baseline_live = ALLOCATOR.reset_peak();
            loop {
                let chunk = merger.next_chunk(args.chunk);
                if chunk.is_empty() {
                    break;
                }
                verify_and_checksum(&chunk, &mut previous, &mut checksum, &mut count);
            }
        }
        other => return Err(format!("unknown engine {other}")),
    }
    let elapsed_ms = started.elapsed().as_secs_f64() * 1_000.0;

    if count as usize != expected_count {
        return Err(format!(
            "count mismatch: got {count}, expected {expected_count}"
        ));
    }

    let end_live = ALLOCATOR.live.load(Ordering::Acquire);
    let peak_live = ALLOCATOR.peak.load(Ordering::Acquire);
    let extra_peak = peak_live.saturating_sub(baseline_live);
    let ratio = extra_peak as f64 / current_block_bytes as f64;
    let passed = ratio <= 1.2;
    let json = format!(
        "{{\"schema\":\"ordered-stream-merge-memory/v1\",\"engine\":\"{}\",\"sources\":{},\"block_size\":{},\"blocks_per_source\":{},\"chunk\":{},\"records\":{},\"current_block_item_bytes\":{},\"allocator_baseline_live_bytes\":{},\"allocator_live_at_end_bytes\":{},\"allocator_peak_live_bytes\":{},\"extra_peak_bytes\":{},\"memory_ratio\":{:.6},\"memory_gate\":1.2,\"passed\":{},\"elapsed_ms\":{:.3},\"checksum\":{}}}\n",
        args.engine,
        args.sources,
        args.block_size,
        args.blocks_per_source,
        args.chunk,
        count,
        current_block_bytes,
        baseline_live,
        end_live,
        peak_live,
        extra_peak,
        ratio,
        passed,
        elapsed_ms,
        checksum
    );
    print!("{json}");
    if let Some(path) = &args.json {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|error| error.to_string())?;
        }
        fs::write(path, &json).map_err(|error| error.to_string())?;
    }
    if !passed {
        return Err(format!("memory ratio {ratio:.3} exceeds 1.2"));
    }
    Ok(())
}
