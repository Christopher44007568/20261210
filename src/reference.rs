use crate::item::{MergeItem, MergedItem};

/// Full-materialization reference used by differential tests.
///
/// This deliberately loads every source and performs one complete stable-order
/// sort. Production code must not use it for large streams.
pub fn full_reference<I: MergeItem + Clone>(sources: &[Vec<Vec<I>>]) -> Vec<MergedItem<I>> {
    let mut all = Vec::new();
    for (source, blocks) in sources.iter().enumerate() {
        let mut sequence = 0_u64;
        for block in blocks {
            for item in block {
                all.push(MergedItem::new(source, sequence, item.clone()));
                sequence += 1;
            }
        }
    }
    all.sort_unstable_by(MergedItem::compare_merge_order);
    all
}

/// Checksum that is sensitive to key, source priority, sequence and payload.
pub fn checksum<I: MergeItem + std::hash::Hash>(items: &[MergedItem<I>]) -> u64
where
    I::Key: std::hash::Hash,
{
    use std::hash::{Hash, Hasher};
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    for item in items {
        item.source.hash(&mut hasher);
        item.sequence.hash(&mut hasher);
        item.merge_key().hash(&mut hasher);
        item.item.hash(&mut hasher);
    }
    hasher.finish()
}
