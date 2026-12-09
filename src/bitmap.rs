use std::fmt;
use std::mem;

use crate::block::{self, make_id, Container, BLOCK_WORDS};
use crate::error::Result;
use crate::ops::{
    difference_containers, intersect_containers, symmetric_difference_containers, union_containers,
};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Chunk {
    pub key: u64,
    pub container: Container,
}

#[derive(Clone, Default)]
pub struct Bitmap {
    pub(crate) chunks: Vec<Chunk>,
    pub(crate) count: u64,
}

pub enum ContainerIter<'a> {
    Array(std::slice::Iter<'a, u16>),
    Bits {
        words: &'a [u64; BLOCK_WORDS],
        word_index: usize,
        pending: u64,
    },
}

impl<'a> Iterator for ContainerIter<'a> {
    type Item = u16;

    fn next(&mut self) -> Option<u16> {
        match self {
            ContainerIter::Array(values) => values.next().copied(),
            ContainerIter::Bits {
                words,
                word_index,
                pending,
            } => loop {
                if *pending != 0 {
                    let trailing = pending.trailing_zeros() as usize;
                    let low = (*word_index * 64 + trailing) as u16;
                    *pending &= *pending - 1;
                    return Some(low);
                }
                *word_index += 1;
                if *word_index >= BLOCK_WORDS {
                    return None;
                }
                *pending = words[*word_index];
            },
        }
    }
}

impl Container {
    pub(crate) fn iter(&self) -> ContainerIter<'_> {
        match self {
            Container::Array(values) => ContainerIter::Array(values.iter()),
            Container::Bits(words) => ContainerIter::Bits {
                words,
                word_index: 0,
                pending: words[0],
            },
        }
    }
}

pub struct BitmapIter<'a> {
    chunks: std::slice::Iter<'a, Chunk>,
    current: Option<ContainerIter<'a>>,
    key: u64,
}

impl<'a> Iterator for BitmapIter<'a> {
    type Item = u64;

    fn next(&mut self) -> Option<u64> {
        loop {
            if let Some(iter) = self.current.as_mut() {
                if let Some(low) = iter.next() {
                    return Some(make_id(self.key, low));
                }
            }
            let chunk = self.chunks.next()?;
            self.key = chunk.key;
            self.current = Some(chunk.container.iter());
        }
    }
}

impl Bitmap {
    pub fn empty() -> Self {
        Self {
            chunks: Vec::new(),
            count: 0,
        }
    }

    pub fn with_capacity(chunk_capacity: usize) -> Self {
        Self {
            chunks: Vec::with_capacity(chunk_capacity),
            count: 0,
        }
    }

    pub fn from_ids<I>(ids: I) -> Self
    where
        I: IntoIterator<Item = u64>,
    {
        let mut values: Vec<u64> = ids.into_iter().collect();
        values.sort_unstable();
        values.dedup();
        Self::from_sorted_unique_slice(&values).expect("sorted and deduplicated ids are valid")
    }

    pub fn from_sorted_unique_ids(ids: &[u64]) -> Result<Self> {
        for pair in ids.windows(2) {
            if pair[0] >= pair[1] {
                return Err(crate::error::Error::InvalidInput(
                    "ids must be strictly increasing".into(),
                ));
            }
        }
        Ok(Self::from_sorted_unique_slice(ids).expect("validated sorted ids"))
    }

    fn from_sorted_unique_slice(ids: &[u64]) -> Result<Self> {
        let mut chunks = Vec::new();
        let mut count = 0u64;
        let mut start = 0;
        while start < ids.len() {
            let key = block::block_key(ids[start]);
            let mut lows = Vec::new();
            while start < ids.len() && block::block_key(ids[start]) == key {
                lows.push(block::low_bits(ids[start]));
                start += 1;
            }
            let container = Container::from_sorted_unique(&lows);
            count += container.len() as u64;
            chunks.push(Chunk { key, container });
        }
        Ok(Self { chunks, count })
    }

    pub fn from_chunks(chunks: Vec<Chunk>) -> Result<Self> {
        let mut chunks = chunks;
        chunks.sort_by_key(|chunk| chunk.key);
        let mut count = 0u64;
        let mut previous_key: Option<u64> = None;
        for chunk in &chunks {
            if previous_key.is_some_and(|key| key >= chunk.key) {
                return Err(crate::error::Error::Format(
                    "duplicate or unsorted chunk keys".into(),
                ));
            }
            chunk.container.validate(chunk.key)?;
            count += chunk.container.len() as u64;
            previous_key = Some(chunk.key);
        }
        Ok(Self { chunks, count })
    }

    pub(crate) fn from_valid_chunks(chunks: Vec<Chunk>) -> Self {
        let count = chunks
            .iter()
            .map(|chunk| chunk.container.len() as u64)
            .sum();
        Self { chunks, count }
    }

    pub fn len(&self) -> u64 {
        self.count
    }

    pub fn is_empty(&self) -> bool {
        self.count == 0
    }

    pub fn chunk_count(&self) -> usize {
        self.chunks.len()
    }

    pub fn chunks(&self) -> &[Chunk] {
        &self.chunks
    }

    pub fn contains(&self, id: u64) -> bool {
        let key = block::block_key(id);
        match self.chunks.binary_search_by_key(&key, |chunk| chunk.key) {
            Ok(index) => self.chunks[index]
                .container
                .contains_low(block::low_bits(id)),
            Err(_) => false,
        }
    }

    pub fn contains_many(&self, ids: &[u64]) -> Vec<bool> {
        ids.iter().map(|id| self.contains(*id)).collect()
    }

    /// Batch membership for IDs sorted in ascending order.
    ///
    /// The sorted contract lets the chunk cursor move forward only; arbitrary
    /// ID order should use [`Bitmap::contains_many`].
    pub fn contains_many_sorted(&self, ids: &[u64]) -> Vec<bool> {
        let mut result = Vec::with_capacity(ids.len());
        let mut chunk_index = 0usize;
        let mut query_index = 0usize;

        while query_index < ids.len() {
            let key = block::block_key(ids[query_index]);
            while chunk_index < self.chunks.len() && self.chunks[chunk_index].key < key {
                chunk_index += 1;
            }
            let Some(chunk) = self.chunks.get(chunk_index) else {
                result.resize(ids.len(), false);
                break;
            };
            if chunk.key != key {
                result.push(false);
                query_index += 1;
                continue;
            }

            while query_index < ids.len() && block::block_key(ids[query_index]) == key {
                result.push(
                    chunk
                        .container
                        .contains_low(block::low_bits(ids[query_index])),
                );
                query_index += 1;
            }
        }
        result
    }

    pub fn iter(&self) -> BitmapIter<'_> {
        BitmapIter {
            chunks: self.chunks.iter(),
            current: None,
            key: 0,
        }
    }

    pub fn to_ids(&self) -> Vec<u64> {
        self.iter().collect()
    }

    pub fn memory_bytes(&self) -> usize {
        let chunk_storage = self.chunks.capacity() * mem::size_of::<Chunk>();
        let container_storage = self
            .chunks
            .iter()
            .map(|chunk| chunk.container.heap_bytes())
            .sum::<usize>();
        chunk_storage + container_storage + mem::size_of::<Self>()
    }

    pub fn intersection(&self, other: &Bitmap) -> Bitmap {
        let mut chunks = Vec::with_capacity(self.chunks.len().min(other.chunks.len()));
        let mut left = 0usize;
        let mut right = 0usize;
        while left < self.chunks.len() && right < other.chunks.len() {
            let left_chunk = &self.chunks[left];
            let right_chunk = &other.chunks[right];
            match left_chunk.key.cmp(&right_chunk.key) {
                std::cmp::Ordering::Less => left += 1,
                std::cmp::Ordering::Greater => right += 1,
                std::cmp::Ordering::Equal => {
                    if let Some(container) =
                        intersect_containers(&left_chunk.container, &right_chunk.container)
                    {
                        chunks.push(Chunk {
                            key: left_chunk.key,
                            container,
                        });
                    }
                    left += 1;
                    right += 1;
                }
            }
        }
        Bitmap::from_valid_chunks(chunks)
    }

    pub fn union(&self, other: &Bitmap) -> Bitmap {
        let mut chunks = Vec::with_capacity(self.chunks.len() + other.chunks.len());
        let mut left = 0usize;
        let mut right = 0usize;
        while left < self.chunks.len() && right < other.chunks.len() {
            let left_chunk = &self.chunks[left];
            let right_chunk = &other.chunks[right];
            match left_chunk.key.cmp(&right_chunk.key) {
                std::cmp::Ordering::Less => {
                    chunks.push(Chunk {
                        key: left_chunk.key,
                        container: left_chunk.container.clone(),
                    });
                    left += 1;
                }
                std::cmp::Ordering::Greater => {
                    chunks.push(Chunk {
                        key: right_chunk.key,
                        container: right_chunk.container.clone(),
                    });
                    right += 1;
                }
                std::cmp::Ordering::Equal => {
                    chunks.push(Chunk {
                        key: left_chunk.key,
                        container: union_containers(&left_chunk.container, &right_chunk.container),
                    });
                    left += 1;
                    right += 1;
                }
            }
        }
        while left < self.chunks.len() {
            chunks.push(Chunk {
                key: self.chunks[left].key,
                container: self.chunks[left].container.clone(),
            });
            left += 1;
        }
        while right < other.chunks.len() {
            chunks.push(Chunk {
                key: other.chunks[right].key,
                container: other.chunks[right].container.clone(),
            });
            right += 1;
        }
        Bitmap::from_valid_chunks(chunks)
    }

    pub fn difference(&self, other: &Bitmap) -> Bitmap {
        let mut chunks = Vec::with_capacity(self.chunks.len());
        let mut left = 0usize;
        let mut right = 0usize;
        while left < self.chunks.len() && right < other.chunks.len() {
            let left_chunk = &self.chunks[left];
            let right_chunk = &other.chunks[right];
            match left_chunk.key.cmp(&right_chunk.key) {
                std::cmp::Ordering::Less => {
                    chunks.push(left_chunk.clone());
                    left += 1;
                }
                std::cmp::Ordering::Greater => right += 1,
                std::cmp::Ordering::Equal => {
                    if let Some(container) =
                        difference_containers(&left_chunk.container, &right_chunk.container)
                    {
                        chunks.push(Chunk {
                            key: left_chunk.key,
                            container,
                        });
                    }
                    left += 1;
                    right += 1;
                }
            }
        }
        while left < self.chunks.len() {
            chunks.push(self.chunks[left].clone());
            left += 1;
        }
        Bitmap::from_valid_chunks(chunks)
    }

    pub fn symmetric_difference(&self, other: &Bitmap) -> Bitmap {
        let mut chunks = Vec::with_capacity(self.chunks.len() + other.chunks.len());
        let mut left = 0usize;
        let mut right = 0usize;
        while left < self.chunks.len() && right < other.chunks.len() {
            let left_chunk = &self.chunks[left];
            let right_chunk = &other.chunks[right];
            match left_chunk.key.cmp(&right_chunk.key) {
                std::cmp::Ordering::Less => {
                    chunks.push(left_chunk.clone());
                    left += 1;
                }
                std::cmp::Ordering::Greater => {
                    chunks.push(right_chunk.clone());
                    right += 1;
                }
                std::cmp::Ordering::Equal => {
                    if let Some(container) = symmetric_difference_containers(
                        &left_chunk.container,
                        &right_chunk.container,
                    ) {
                        chunks.push(Chunk {
                            key: left_chunk.key,
                            container,
                        });
                    }
                    left += 1;
                    right += 1;
                }
            }
        }
        while left < self.chunks.len() {
            chunks.push(self.chunks[left].clone());
            left += 1;
        }
        while right < other.chunks.len() {
            chunks.push(other.chunks[right].clone());
            right += 1;
        }
        Bitmap::from_valid_chunks(chunks)
    }

    pub fn intersect_with(&mut self, other: &Bitmap) {
        *self = self.intersection(other);
    }

    pub fn union_with(&mut self, other: &Bitmap) {
        *self = self.union(other);
    }

    pub fn difference_with(&mut self, other: &Bitmap) {
        *self = self.difference(other);
    }

    pub fn union_many(sets: &[&Bitmap]) -> Bitmap {
        let mut result = Bitmap::empty();
        for set in sets {
            result = result.union(set);
        }
        result
    }

    pub fn intersect_many(sets: &[&Bitmap]) -> Option<Bitmap> {
        let mut iterator = sets.iter();
        let first = *iterator.next()?;
        let mut result = first.clone();
        for set in iterator {
            result = result.intersection(set);
            if result.is_empty() {
                break;
            }
        }
        Some(result)
    }

    pub fn difference_many(base: &Bitmap, subtracted: &[&Bitmap]) -> Bitmap {
        let mut result = base.clone();
        for set in subtracted {
            result = result.difference(set);
        }
        result
    }
}

impl PartialEq for Bitmap {
    fn eq(&self, other: &Self) -> bool {
        self.len() == other.len() && self.iter().eq(other.iter())
    }
}

impl Eq for Bitmap {}

impl fmt::Debug for Bitmap {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Bitmap")
            .field("len", &self.count)
            .field("chunks", &self.chunks.len())
            .finish()
    }
}

impl FromIterator<u64> for Bitmap {
    fn from_iter<I: IntoIterator<Item = u64>>(iter: I) -> Self {
        Self::from_ids(iter)
    }
}
