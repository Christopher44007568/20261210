use crate::item::{MergeItem, MergedItem};
use crate::source::{BlockIterator, BlockSource};
use std::cmp::Reverse;
use std::collections::BinaryHeap;

type KeyOf<S> = <<S as BlockSource>::Item as MergeItem>::Key;

/// Textbook k-way merge: one heap entry per source head and one heap refresh
/// for every emitted record. This is the performance baseline required by the
/// task.
pub struct HeapChunkMerger<S: BlockSource> {
    sources: Vec<S>,
    cursors: Vec<Option<BlockIterator<S::Item>>>,
    heap: BinaryHeap<Reverse<(KeyOf<S>, usize)>>,
    sequences: Vec<u64>,
    chunk_size: usize,
}

impl<S: BlockSource> HeapChunkMerger<S> {
    pub fn new(sources: Vec<S>, chunk_size: usize) -> Self {
        let source_count = sources.len();
        let mut merger = Self {
            sources,
            cursors: (0..source_count).map(|_| None).collect(),
            heap: BinaryHeap::with_capacity(source_count),
            sequences: vec![0; source_count],
            chunk_size,
        };
        for source in 0..source_count {
            merger.refill(source);
        }
        merger
    }

    fn refill(&mut self, source: usize) {
        while let Some(block) = self.sources[source].next_block() {
            if block.is_empty() {
                continue;
            }
            let mut cursor = block.into_iter().peekable();
            let key = cursor
                .peek()
                .expect("non-empty block has a head")
                .merge_key()
                .clone();
            self.cursors[source] = Some(cursor);
            self.heap.push(Reverse((key, source)));
            return;
        }
        self.cursors[source] = None;
    }

    pub fn next_chunk(&mut self, max_items: usize) -> Vec<MergedItem<S::Item>> {
        let mut output = Vec::with_capacity(max_items.min(1 << 20));
        while output.len() < max_items {
            let Some(Reverse((_key, source))) = self.heap.pop() else {
                break;
            };

            let cursor = self.cursors[source]
                .as_mut()
                .expect("a heap entry always has a live cursor");
            let item = cursor.next().expect("heap key came from this cursor head");
            let sequence = self.sequences[source];
            self.sequences[source] += 1;
            output.push(MergedItem::new(source, sequence, item));

            match cursor.peek() {
                Some(next) => {
                    let next_key = next.merge_key().clone();
                    self.heap.push(Reverse((next_key, source)));
                }
                None => {
                    self.cursors[source] = None;
                    self.refill(source);
                }
            }
        }
        output
    }

    pub fn collect_all(mut self) -> Vec<MergedItem<S::Item>> {
        let mut all = Vec::new();
        loop {
            let chunk = self.next_chunk(1 << 20);
            if chunk.is_empty() {
                break;
            }
            all.extend(chunk);
        }
        all
    }
}

impl<S: BlockSource> Iterator for HeapChunkMerger<S> {
    type Item = Vec<MergedItem<S::Item>>;

    fn next(&mut self) -> Option<Self::Item> {
        let chunk = self.next_chunk(self.chunk_size);
        if chunk.is_empty() {
            None
        } else {
            Some(chunk)
        }
    }
}
