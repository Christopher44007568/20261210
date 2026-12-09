use crate::item::{MergeItem, MergedItem};
use crate::runheap::RunHeapMerger;
use crate::source::BlockSource;
use std::cmp::Reverse;
use std::collections::{BinaryHeap, VecDeque};
use std::sync::mpsc::{sync_channel, Receiver};
use std::thread::{available_parallelism, JoinHandle};

type KeyOf<S> = <<S as BlockSource>::Item as MergeItem>::Key;

/// Options for the optional parallel grouped merger.
#[derive(Clone, Copy, Debug)]
pub struct ParallelMergeOptions {
    pub threads: usize,
    pub group_chunk: usize,
    pub channel_capacity: usize,
}

impl Default for ParallelMergeOptions {
    fn default() -> Self {
        let threads = available_parallelism()
            .map(|count| count.get())
            .unwrap_or(1)
            .clamp(1, 8);
        Self {
            threads,
            group_chunk: 8_192,
            channel_capacity: 2,
        }
    }
}

#[derive(Ord, PartialOrd, Eq, PartialEq)]
struct HeadKey<K> {
    key: K,
    source: usize,
    sequence: u64,
    group: usize,
}

struct GroupReader<I: MergeItem> {
    receiver: Receiver<Vec<MergedItem<I>>>,
    queue: VecDeque<MergedItem<I>>,
    source_offset: usize,
    closed: bool,
}

impl<I: MergeItem> GroupReader<I> {
    fn new(receiver: Receiver<Vec<MergedItem<I>>>, source_offset: usize) -> Self {
        Self {
            receiver,
            queue: VecDeque::new(),
            source_offset,
            closed: false,
        }
    }

    fn fill(&mut self) {
        if self.closed || !self.queue.is_empty() {
            return;
        }
        match self.receiver.recv() {
            Ok(chunk) => {
                for mut record in chunk {
                    record.source += self.source_offset;
                    self.queue.push_back(record);
                }
            }
            Err(_) => self.closed = true,
        }
    }

    fn pop_front(&mut self) -> MergedItem<I> {
        if self.queue.is_empty() {
            self.fill();
        }
        self.queue.pop_front().expect("group stream has a record")
    }
}

/// Parallel version of the chunked merger.
///
/// Source IDs are split into contiguous groups. Each worker merges its group
/// with the single-threaded run-batched heap and sends bounded sorted chunks
/// through a synchronous channel. The central merger uses a small heap over
/// group heads and applies the same global `(key, source, sequence)` order.
pub struct ParallelMultiWayMerger<S: BlockSource>
where
    S: Send + 'static,
    S::Item: Send,
{
    readers: Vec<GroupReader<S::Item>>,
    heap: BinaryHeap<Reverse<HeadKey<KeyOf<S>>>>,
    handles: Vec<JoinHandle<()>>,
}

impl<S: BlockSource> ParallelMultiWayMerger<S>
where
    S: Send + 'static,
    S::Item: Send,
{
    pub fn new(sources: Vec<S>, options: ParallelMergeOptions) -> Self {
        let source_count = sources.len();
        let group_count = options.threads.max(1).min(source_count.max(1));
        let group_len = source_count.div_ceil(group_count.max(1));
        let mut source_iter = sources.into_iter();
        let mut readers = Vec::with_capacity(group_count);
        let mut handles = Vec::with_capacity(group_count);

        for group_index in 0..group_count {
            let mut group_sources = Vec::with_capacity(group_len);
            for _ in 0..group_len {
                if let Some(source) = source_iter.next() {
                    group_sources.push(source);
                } else {
                    break;
                }
            }
            if group_sources.is_empty() {
                break;
            }

            let (sender, receiver) =
                sync_channel::<Vec<MergedItem<S::Item>>>(options.channel_capacity.max(1));
            let chunk_size = options.group_chunk.max(1);
            let handle = std::thread::Builder::new()
                .name(format!("merge-group-{group_index}"))
                .spawn(move || {
                    let mut merger = RunHeapMerger::new(group_sources, chunk_size);
                    loop {
                        let chunk = merger.next_batch(chunk_size);
                        if chunk.is_empty() {
                            break;
                        }
                        if sender.send(chunk).is_err() {
                            break;
                        }
                    }
                })
                .expect("spawn merge worker");
            readers.push(GroupReader::new(receiver, group_index * group_len));
            handles.push(handle);
        }

        let mut merger = Self {
            readers,
            heap: BinaryHeap::with_capacity(group_count),
            handles,
        };
        for group in 0..merger.readers.len() {
            merger.readers[group].fill();
            merger.push_head(group);
        }
        merger
    }

    fn push_head(&mut self, group: usize) {
        if self.readers[group].queue.is_empty() {
            self.readers[group].fill();
        }
        if let Some(record) = self.readers[group].queue.front() {
            self.heap.push(Reverse(HeadKey {
                key: record.item.merge_key().clone(),
                source: record.source,
                sequence: record.sequence,
                group,
            }));
        }
    }

    pub fn next_batch(&mut self, target_items: usize) -> Vec<MergedItem<S::Item>> {
        let mut output = Vec::with_capacity(target_items.min(1 << 20));
        while output.len() < target_items {
            let Some(Reverse(head)) = self.heap.pop() else {
                break;
            };
            let group = head.group;
            let record = self.readers[group].pop_front();
            output.push(record);
            self.push_head(group);
        }
        output
    }

    pub fn collect_all(mut self) -> Vec<MergedItem<S::Item>> {
        let mut all = Vec::new();
        loop {
            let chunk = self.next_batch(1 << 20);
            if chunk.is_empty() {
                break;
            }
            all.extend(chunk);
        }
        for handle in self.handles.drain(..) {
            let _ = handle.join();
        }
        all
    }
}

impl<S: BlockSource> Drop for ParallelMultiWayMerger<S>
where
    S: Send + 'static,
    S::Item: Send,
{
    fn drop(&mut self) {
        // Drop receivers first so a worker blocked in a bounded-channel send
        // observes disconnect before we join its thread.
        self.readers.clear();
        for handle in self.handles.drain(..) {
            let _ = handle.join();
        }
    }
}
