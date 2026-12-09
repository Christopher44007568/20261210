use crate::error::{Error, Result};

pub const BLOCK_BITS: u32 = 16;
pub const BLOCK_SIZE: u64 = 1 << BLOCK_BITS;
pub const BLOCK_WORDS: usize = (BLOCK_SIZE / 64) as usize;
pub const SPARSE_LIMIT: usize = 4096;

#[inline]
pub fn block_key(id: u64) -> u64 {
    id >> BLOCK_BITS
}

#[inline]
pub fn low_bits(id: u64) -> u16 {
    id as u16
}

#[inline]
pub fn make_id(key: u64, low: u16) -> u64 {
    (key << BLOCK_BITS) | u64::from(low)
}

#[inline]
pub fn bit_index(low: u16) -> (usize, u64) {
    let index = usize::from(low);
    (index / 64, 1u64 << (index % 64))
}

#[inline]
pub fn bit_get(words: &[u64; BLOCK_WORDS], low: u16) -> bool {
    let (word, mask) = bit_index(low);
    words[word] & mask != 0
}

#[inline]
pub fn bit_set(words: &mut [u64; BLOCK_WORDS], low: u16) {
    let (word, mask) = bit_index(low);
    words[word] |= mask;
}

#[inline]
pub fn bit_clear(words: &mut [u64; BLOCK_WORDS], low: u16) {
    let (word, mask) = bit_index(low);
    words[word] &= !mask;
}

pub fn count_words(words: &[u64; BLOCK_WORDS]) -> usize {
    words.iter().map(|word| word.count_ones() as usize).sum()
}

pub fn collect_bits(words: &[u64; BLOCK_WORDS]) -> Vec<u16> {
    let mut values = Vec::new();
    for (word_index, &word_ref) in words.iter().enumerate() {
        let mut word = word_ref;
        while word != 0 {
            let bit = word.trailing_zeros() as usize;
            let low = (word_index * 64 + bit) as u16;
            values.push(low);
            word &= word - 1;
        }
    }
    values
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Container {
    Array(Vec<u16>),
    Bits(Box<[u64; BLOCK_WORDS]>),
}

impl Container {
    pub fn from_sorted_unique(values: &[u16]) -> Self {
        if values.len() <= SPARSE_LIMIT {
            Container::Array(values.to_vec())
        } else {
            let mut words = Box::new([0u64; BLOCK_WORDS]);
            for value in values {
                bit_set(&mut words, *value);
            }
            Container::Bits(words)
        }
    }

    pub fn len(&self) -> usize {
        match self {
            Container::Array(values) => values.len(),
            Container::Bits(words) => count_words(words),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[inline]
    pub fn contains_low(&self, low: u16) -> bool {
        match self {
            Container::Array(values) => values.binary_search(&low).is_ok(),
            Container::Bits(words) => bit_get(words, low),
        }
    }

    pub fn heap_bytes(&self) -> usize {
        match self {
            Container::Array(values) => values.capacity() * std::mem::size_of::<u16>(),
            Container::Bits(_) => BLOCK_WORDS * std::mem::size_of::<u64>(),
        }
    }

    pub fn validate(&self, expected_key: u64) -> Result<()> {
        match self {
            Container::Array(values) => {
                if values.is_empty() {
                    return Err(Error::Format("empty array container".into()));
                }
                if values.len() > u16::MAX as usize + 1 {
                    return Err(Error::Format("array container has too many values".into()));
                }
                for pair in values.windows(2) {
                    if pair[0] >= pair[1] {
                        return Err(Error::Format("array values are not strictly sorted".into()));
                    }
                }
            }
            Container::Bits(words) => {
                if count_words(words) == 0 {
                    return Err(Error::Format("empty bitset container".into()));
                }
            }
        }
        let _ = expected_key;
        Ok(())
    }
}
