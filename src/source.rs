use crate::item::MergeItem;
use std::vec::IntoIter;

/// A source that produces ordered blocks on demand.
///
/// Every returned block must be non-decreasing. Blocks are consecutive chunks
/// of one ordered source, so the first key of a later block is at least the
/// last key of the preceding block.
///
/// Returning `None` permanently closes the source. A later call is never made
/// by a merger after `None`. Returning `Some(Vec::new())` is an empty block;
/// it does not close the source.
pub trait BlockSource {
    type Item: MergeItem;

    fn next_block(&mut self) -> Option<Vec<Self::Item>>;
}

impl<S: BlockSource + ?Sized> BlockSource for &mut S {
    type Item = S::Item;

    fn next_block(&mut self) -> Option<Vec<Self::Item>> {
        (**self).next_block()
    }
}

/// A source backed by owned blocks. `next_block` transfers each block out of the
/// backing vector instead of cloning it.
#[derive(Clone, Debug)]
pub struct VecBlockSource<I> {
    blocks: Vec<Vec<I>>,
    cursor: usize,
}

impl<I> VecBlockSource<I> {
    pub fn new(blocks: Vec<Vec<I>>) -> Self {
        Self { blocks, cursor: 0 }
    }

    pub fn block_count(&self) -> usize {
        self.blocks.len()
    }

    pub fn next_block_index(&self) -> usize {
        self.cursor
    }
}

impl<I: MergeItem> BlockSource for VecBlockSource<I> {
    type Item = I;

    fn next_block(&mut self) -> Option<Vec<I>> {
        if self.cursor >= self.blocks.len() {
            return None;
        }
        let block = std::mem::take(&mut self.blocks[self.cursor]);
        self.cursor += 1;
        Some(block)
    }
}

/// Adapter for a closure that yields blocks.
pub struct FnBlockSource<F, I>
where
    F: FnMut() -> Option<Vec<I>>,
    I: MergeItem,
{
    produce: F,
    _marker: std::marker::PhantomData<I>,
}

impl<F, I> FnBlockSource<F, I>
where
    F: FnMut() -> Option<Vec<I>>,
    I: MergeItem,
{
    pub fn new(produce: F) -> Self {
        Self {
            produce,
            _marker: std::marker::PhantomData,
        }
    }
}

impl<F, I> BlockSource for FnBlockSource<F, I>
where
    F: FnMut() -> Option<Vec<I>>,
    I: MergeItem,
{
    type Item = I;

    fn next_block(&mut self) -> Option<Vec<I>> {
        (self.produce)()
    }
}

/// Convenience source for a single already-available block sequence.
pub fn one_block<I: MergeItem>(block: Vec<I>) -> VecBlockSource<I> {
    VecBlockSource::new(vec![block])
}

/// A peekable vector iterator used by the textbook heap implementation.
pub(crate) type BlockIterator<I> = std::iter::Peekable<IntoIter<I>>;
