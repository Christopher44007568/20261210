use std::cmp::Ordering;

/// An item that exposes its non-decreasing merge key.
///
/// `Key` is `Clone` because the heap baseline keeps a small owned copy of each
/// current head. The batch merger only borrows keys during sorting.
pub trait MergeItem {
    type Key: Ord + Clone;

    fn merge_key(&self) -> &Self::Key;
}

/// A conventional key/value record.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Record<K, V> {
    pub key: K,
    pub value: V,
}

impl<K, V> Record<K, V> {
    pub fn new(key: K, value: V) -> Self {
        Self { key, value }
    }

    pub fn into_parts(self) -> (K, V) {
        (self.key, self.value)
    }
}

impl<K: Ord + Clone, V> MergeItem for Record<K, V> {
    type Key = K;

    fn merge_key(&self) -> &K {
        &self.key
    }
}

/// An item emitted by a merger, carrying its zero-based source priority and
/// its monotonic position inside that source.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct MergedItem<I> {
    pub source: usize,
    pub sequence: u64,
    pub item: I,
}

impl<I> MergedItem<I> {
    pub fn new(source: usize, sequence: u64, item: I) -> Self {
        Self {
            source,
            sequence,
            item,
        }
    }

    pub fn into_inner(self) -> I {
        self.item
    }

    /// Exact global order: key, then source priority, then source-local order.
    pub fn compare_merge_order(&self, other: &Self) -> Ordering
    where
        I: MergeItem,
    {
        self.item
            .merge_key()
            .cmp(other.item.merge_key())
            .then_with(|| self.source.cmp(&other.source))
            .then_with(|| self.sequence.cmp(&other.sequence))
    }
}

impl<I: MergeItem> MergeItem for MergedItem<I> {
    type Key = I::Key;

    fn merge_key(&self) -> &I::Key {
        self.item.merge_key()
    }
}
