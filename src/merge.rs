use crate::item::{MergeItem, MergedItem};
use crate::source::BlockSource;
use std::collections::VecDeque;

type KeyOf<S> = <<S as BlockSource>::Item as MergeItem>::Key;

/// Tuning parameters for the chunked barrier merger.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MergeOptions {
    /// Soft target size used by the [`Iterator`] implementation.
    pub chunk_size: usize,
}

impl Default for MergeOptions {
    fn default() -> Self {
        Self { chunk_size: 65_536 }
    }
}

struct SourceState<I: MergeItem> {
    /// Remaining items of the current block, in source order.
    queue: VecDeque<I>,
    /// Last key of the block currently loaded from the source.
    tail: Option<I::Key>,
    /// Monotonic source-local sequence across all blocks.
    sequence: u64,
    active: bool,
    blocks_loaded: u64,
}

impl<I: MergeItem> SourceState<I> {
    fn inactive() -> Self {
        Self {
            queue: VecDeque::new(),
            tail: None,
            sequence: 0,
            active: false,
            blocks_loaded: 0,
        }
    }
}

/// Stable chunked multi-way merger.
///
/// The merger never loads an entire source. It keeps at most one current block
/// per source and advances a source only when its current block is exhausted
/// or the barrier batch retires it.
///
/// A barrier round selects a provably safe prefix from every current block.
/// Several rounds can be accumulated into one large output window. Records are
/// appended in ascending source order and source-local order; a final stable
/// key sort therefore preserves the required `(key, source, sequence)` order.
pub struct MultiWayMerger<S: BlockSource> {
    sources: Vec<S>,
    states: Vec<SourceState<S::Item>>,
    options: MergeOptions,
    /// Sorted remainder from a hard-limited [`MultiWayMerger::next_chunk`].
    ready: Vec<MergedItem<S::Item>>,
    rounds: u64,
    batches: u64,
}

impl<S: BlockSource> MultiWayMerger<S> {
    pub fn new(sources: Vec<S>, options: MergeOptions) -> Self {
        let source_count = sources.len();
        let mut merger = Self {
            sources,
            states: (0..source_count).map(|_| SourceState::inactive()).collect(),
            options,
            ready: Vec::new(),
            rounds: 0,
            batches: 0,
        };
        for source in 0..source_count {
            merger.load_block(source);
        }
        merger
    }

    pub fn with_default_options(sources: Vec<S>) -> Self {
        Self::new(sources, MergeOptions::default())
    }

    pub fn options(&self) -> MergeOptions {
        self.options
    }

    pub fn source_count(&self) -> usize {
        self.sources.len()
    }

    pub fn rounds_completed(&self) -> u64 {
        self.rounds
    }

    pub fn batches_completed(&self) -> u64 {
        self.batches
    }

    pub fn is_exhausted(&self) -> bool {
        self.ready.is_empty() && !self.states.iter().any(|state| state.active)
    }

    pub fn active_source_count(&self) -> usize {
        self.states.iter().filter(|state| state.active).count()
    }

    /// Pull the next non-empty block for `source`, or permanently close it.
    fn load_block(&mut self, source: usize) {
        let mut next_block = None;
        while let Some(block) = self.sources[source].next_block() {
            if !block.is_empty() {
                next_block = Some(block);
                break;
            }
        }

        let state = &mut self.states[source];
        match next_block {
            Some(block) => {
                let tail = block
                    .last()
                    .expect("non-empty block has a last item")
                    .merge_key()
                    .clone();
                state.queue = VecDeque::from(block);
                state.tail = Some(tail);
                state.active = true;
                state.blocks_loaded += 1;
            }
            None => {
                state.queue.clear();
                state.tail = None;
                state.active = false;
            }
        }
    }

    /// Choose the lexicographically smallest `(block-tail-key, source-id)`
    /// barrier.
    fn barrier(&self) -> Option<(KeyOf<S>, usize)> {
        let mut best: Option<(KeyOf<S>, usize)> = None;
        for (source, state) in self.states.iter().enumerate() {
            if !state.active {
                continue;
            }
            let tail = state
                .tail
                .clone()
                .expect("active source always has a block tail");
            let is_better = best
                .as_ref()
                .is_none_or(|(best_key, best_source)| (&tail, source) < (best_key, *best_source));
            if is_better {
                best = Some((tail, source));
            }
        }
        best
    }

    /// Collect one unsorted safe barrier round into `output`.
    fn collect_round_into(&mut self, output: &mut Vec<MergedItem<S::Item>>) -> bool {
        let Some((barrier_key, barrier_source)) = self.barrier() else {
            return false;
        };

        for source in 0..self.states.len() {
            if !self.states[source].active {
                continue;
            }
            let cut = prefix_cut(
                &self.states[source].queue,
                &barrier_key,
                barrier_source,
                source,
            );
            if cut == 0 {
                continue;
            }

            let state = &mut self.states[source];
            output.reserve(cut);
            for item in state.queue.drain(..cut) {
                let sequence = state.sequence;
                state.sequence += 1;
                output.push(MergedItem::new(source, sequence, item));
            }

            if state.queue.is_empty() {
                self.load_block(source);
            }
        }

        self.rounds += 1;
        true
    }

    /// One barrier round, sorted for callers that want fine-grained chunks.
    pub fn next_round(&mut self) -> Option<Vec<MergedItem<S::Item>>> {
        let mut round = Vec::new();
        if !self.collect_round_into(&mut round) {
            return None;
        }
        sort_stable_by_key(&mut round);
        Some(round)
    }

    /// Produce a sorted batch containing at least `target_items` records when
    /// more stream data remains. A single barrier round may overshoot target.
    pub fn next_batch(&mut self, target_items: usize) -> Vec<MergedItem<S::Item>> {
        let mut batch = Vec::new();
        while self.states.iter().any(|state| state.active) && batch.len() < target_items {
            if !self.collect_round_into(&mut batch) {
                break;
            }
        }
        sort_stable_by_key(&mut batch);
        if !batch.is_empty() {
            self.batches += 1;
        }
        batch
    }

    /// Return at most `max_items` globally ordered records.
    pub fn next_chunk(&mut self, max_items: usize) -> Vec<MergedItem<S::Item>> {
        let mut output = Vec::with_capacity(max_items.min(1 << 20));
        self.append_chunk(&mut output, max_items);
        output
    }

    /// Append at most `max_items` records to `output`.
    pub fn append_chunk(&mut self, output: &mut Vec<MergedItem<S::Item>>, max_items: usize) {
        if max_items == 0 {
            return;
        }

        if !self.ready.is_empty() {
            let take = max_items.min(self.ready.len());
            let remainder = self.ready.split_off(take);
            output.append(&mut self.ready);
            self.ready = remainder;
            if output.len() >= max_items {
                return;
            }
        }

        let needed = max_items - output.len();
        let batch = self.next_batch(needed.max(1));
        if batch.is_empty() {
            return;
        }

        if batch.len() <= needed {
            output.extend(batch);
            return;
        }

        let mut prefix = batch;
        let remainder = prefix.split_off(needed);
        output.append(&mut prefix);
        self.ready = remainder;
    }

    /// Drain the complete stream into a vector. This is primarily useful for
    /// tests and small reference comparisons; production consumers should use
    /// [`MultiWayMerger::next_batch`] or [`MultiWayMerger::next_chunk`].
    pub fn collect_all(mut self) -> Vec<MergedItem<S::Item>> {
        let mut all = Vec::new();
        while !self.is_exhausted() {
            let chunk = self.next_chunk(1 << 20);
            if chunk.is_empty() {
                break;
            }
            all.extend(chunk);
        }
        all
    }
}

impl<S: BlockSource> Iterator for MultiWayMerger<S> {
    type Item = Vec<MergedItem<S::Item>>;

    fn next(&mut self) -> Option<Self::Item> {
        if self.is_exhausted() {
            return None;
        }
        let chunk = self.next_chunk(self.options.chunk_size);
        if chunk.is_empty() {
            None
        } else {
            Some(chunk)
        }
    }
}

fn sort_stable_by_key<I: MergeItem>(records: &mut [MergedItem<I>]) {
    records.sort_by(|left, right| left.item.merge_key().cmp(right.item.merge_key()));
}

/// Number of leading sorted queue items whose full merge coordinate is below
/// the barrier coordinate.
fn prefix_cut<I: MergeItem>(
    queue: &VecDeque<I>,
    barrier_key: &I::Key,
    barrier_source: usize,
    source: usize,
) -> usize {
    if source == barrier_source {
        return queue.len();
    }

    let include_equal_key = source < barrier_source;
    let mut low = 0;
    let mut high = queue.len();
    while low < high {
        let middle = (low + high) / 2;
        let key = queue[middle].merge_key();
        let included = if include_equal_key {
            key <= barrier_key
        } else {
            key < barrier_key
        };
        if included {
            low = middle + 1;
        } else {
            high = middle;
        }
    }
    low
}
