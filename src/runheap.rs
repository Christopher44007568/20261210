use crate::item::{MergeItem, MergedItem};
use crate::source::{BlockIterator, BlockSource};
use std::cmp::Reverse;
use std::collections::BinaryHeap;

type KeyOf<S> = <<S as BlockSource>::Item as MergeItem>::Key;

struct RunState<I: MergeItem> {
    cursor: Option<BlockIterator<I>>,
    sequence: u64,
}

/// A run-batched k-way merger.
///
/// The heap still selects the smallest source head, but after popping the
/// winner the merger consumes every consecutive winner record whose full
/// `(key, source)` coordinate is not after the next heap head. A winner run may
/// cross block boundaries. Thus heap refresh cost is proportional to the number
/// of interleaving runs rather than the number of records.
pub struct RunHeapMerger<S: BlockSource> {
    sources: Vec<S>,
    states: Vec<RunState<S::Item>>,
    heap: BinaryHeap<Reverse<(KeyOf<S>, usize)>>,
    chunk_size: usize,
}

impl<S: BlockSource> RunHeapMerger<S> {
    pub fn new(sources: Vec<S>, chunk_size: usize) -> Self {
        let source_count = sources.len();
        let mut merger = Self {
            sources,
            states: (0..source_count)
                .map(|_| RunState {
                    cursor: None,
                    sequence: 0,
                })
                .collect(),
            heap: BinaryHeap::with_capacity(source_count),
            chunk_size,
        };
        for source in 0..source_count {
            merger.load_cursor(source);
            merger.push_head(source);
        }
        merger
    }

    fn load_cursor(&mut self, source: usize) -> bool {
        while let Some(block) = self.sources[source].next_block() {
            if block.is_empty() {
                continue;
            }
            self.states[source].cursor = Some(block.into_iter().peekable());
            return true;
        }
        self.states[source].cursor = None;
        false
    }

    fn push_head(&mut self, source: usize) {
        if let Some(cursor) = self.states[source].cursor.as_mut() {
            if let Some(key) = cursor.peek().map(|item| item.merge_key().clone()) {
                self.heap.push(Reverse((key, source)));
            }
        }
    }

    pub fn next_batch(&mut self, target_items: usize) -> Vec<MergedItem<S::Item>> {
        let mut output = Vec::with_capacity(target_items.min(1 << 20));
        while output.len() < target_items && !self.heap.is_empty() {
            let Some(Reverse((_, winner))) = self.heap.pop() else {
                break;
            };
            let boundary = self
                .heap
                .peek()
                .map(|Reverse((key, source))| (key.clone(), *source));

            loop {
                if output.len() >= target_items {
                    break;
                }

                if self.states[winner].cursor.is_none() && !self.load_cursor(winner) {
                    break;
                }

                let head_is_beyond_boundary = {
                    let cursor = self.states[winner].cursor.as_mut().expect("cursor loaded");
                    let Some(head) = cursor.peek() else {
                        self.states[winner].cursor = None;
                        if !self.load_cursor(winner) {
                            break;
                        }
                        continue;
                    };
                    match &boundary {
                        None => false,
                        Some((boundary_key, boundary_source)) => {
                            (head.merge_key(), winner) > (boundary_key, *boundary_source)
                        }
                    }
                };
                if head_is_beyond_boundary {
                    break;
                }

                let item = self.states[winner]
                    .cursor
                    .as_mut()
                    .expect("cursor loaded")
                    .next()
                    .expect("peeked head exists");
                let sequence = self.states[winner].sequence;
                self.states[winner].sequence += 1;
                output.push(MergedItem::new(winner, sequence, item));

                let exhausted = self.states[winner]
                    .cursor
                    .as_mut()
                    .and_then(|cursor| cursor.peek())
                    .is_none();
                if exhausted {
                    self.states[winner].cursor = None;
                    self.load_cursor(winner);
                }
            }

            self.push_head(winner);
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
        all
    }
}

impl<S: BlockSource> Iterator for RunHeapMerger<S> {
    type Item = Vec<MergedItem<S::Item>>;

    fn next(&mut self) -> Option<Self::Item> {
        let chunk = self.next_batch(self.chunk_size);
        if chunk.is_empty() {
            None
        } else {
            Some(chunk)
        }
    }
}
