use crate::block::{
    bit_clear, bit_get, bit_set, collect_bits, count_words, Container, BLOCK_WORDS, SPARSE_LIMIT,
};

fn merge_union_arrays(left: &[u16], right: &[u16]) -> Vec<u16> {
    let mut result = Vec::with_capacity(left.len() + right.len());
    let mut i = 0;
    let mut j = 0;
    while i < left.len() && j < right.len() {
        match left[i].cmp(&right[j]) {
            std::cmp::Ordering::Less => {
                result.push(left[i]);
                i += 1;
            }
            std::cmp::Ordering::Greater => {
                result.push(right[j]);
                j += 1;
            }
            std::cmp::Ordering::Equal => {
                result.push(left[i]);
                i += 1;
                j += 1;
            }
        }
    }
    result.extend_from_slice(&left[i..]);
    result.extend_from_slice(&right[j..]);
    result
}

fn intersect_arrays(left: &[u16], right: &[u16]) -> Vec<u16> {
    let mut result = Vec::new();
    let mut i = 0;
    let mut j = 0;
    while i < left.len() && j < right.len() {
        match left[i].cmp(&right[j]) {
            std::cmp::Ordering::Less => i += 1,
            std::cmp::Ordering::Greater => j += 1,
            std::cmp::Ordering::Equal => {
                result.push(left[i]);
                i += 1;
                j += 1;
            }
        }
    }
    result
}

fn difference_arrays(left: &[u16], right: &[u16]) -> Vec<u16> {
    let mut result = Vec::with_capacity(left.len());
    let mut i = 0;
    let mut j = 0;
    while i < left.len() {
        while j < right.len() && right[j] < left[i] {
            j += 1;
        }
        if j < right.len() && right[j] == left[i] {
            i += 1;
        } else {
            result.push(left[i]);
            i += 1;
        }
    }
    result
}

fn xor_arrays(left: &[u16], right: &[u16]) -> Vec<u16> {
    let mut result = Vec::with_capacity(left.len() + right.len());
    let mut i = 0;
    let mut j = 0;
    while i < left.len() && j < right.len() {
        match left[i].cmp(&right[j]) {
            std::cmp::Ordering::Less => {
                result.push(left[i]);
                i += 1;
            }
            std::cmp::Ordering::Greater => {
                result.push(right[j]);
                j += 1;
            }
            std::cmp::Ordering::Equal => {
                i += 1;
                j += 1;
            }
        }
    }
    result.extend_from_slice(&left[i..]);
    result.extend_from_slice(&right[j..]);
    result
}

fn normalize_bits(words: Box<[u64; BLOCK_WORDS]>) -> Option<Container> {
    let count = count_words(&words);
    if count == 0 {
        None
    } else if count <= SPARSE_LIMIT {
        Some(Container::Array(collect_bits(&words)))
    } else {
        Some(Container::Bits(words))
    }
}

pub fn intersect_containers(left: &Container, right: &Container) -> Option<Container> {
    match (left, right) {
        (Container::Array(left), Container::Array(right)) => {
            let values = intersect_arrays(left, right);
            if values.is_empty() {
                None
            } else {
                Some(Container::from_sorted_unique(&values))
            }
        }
        (Container::Bits(left), Container::Bits(right)) => {
            let mut words = Box::new([0u64; BLOCK_WORDS]);
            for index in 0..BLOCK_WORDS {
                words[index] = left[index] & right[index];
            }
            normalize_bits(words)
        }
        (Container::Bits(bits), Container::Array(values)) => {
            let result: Vec<u16> = values
                .iter()
                .copied()
                .filter(|value| bit_get(bits, *value))
                .collect();
            if result.is_empty() {
                None
            } else {
                Some(Container::from_sorted_unique(&result))
            }
        }
        (Container::Array(values), Container::Bits(bits)) => {
            let result: Vec<u16> = values
                .iter()
                .copied()
                .filter(|value| bit_get(bits, *value))
                .collect();
            if result.is_empty() {
                None
            } else {
                Some(Container::from_sorted_unique(&result))
            }
        }
    }
}

pub fn union_containers(left: &Container, right: &Container) -> Container {
    match (left, right) {
        (Container::Array(left), Container::Array(right)) => {
            Container::from_sorted_unique(&merge_union_arrays(left, right))
        }
        (Container::Bits(left), Container::Bits(right)) => {
            let mut words = left.clone();
            for index in 0..BLOCK_WORDS {
                words[index] |= right[index];
            }
            Container::Bits(words)
        }
        (Container::Bits(bits), Container::Array(values)) => {
            let mut words = bits.clone();
            for value in values {
                bit_set(&mut words, *value);
            }
            Container::Bits(words)
        }
        (Container::Array(values), Container::Bits(bits)) => {
            let mut words = bits.clone();
            for value in values {
                bit_set(&mut words, *value);
            }
            Container::Bits(words)
        }
    }
}

pub fn difference_containers(left: &Container, right: &Container) -> Option<Container> {
    match (left, right) {
        (Container::Array(left), Container::Array(right)) => {
            let values = difference_arrays(left, right);
            if values.is_empty() {
                None
            } else {
                Some(Container::from_sorted_unique(&values))
            }
        }
        (Container::Array(values), Container::Bits(bits)) => {
            let result: Vec<u16> = values
                .iter()
                .copied()
                .filter(|value| !bit_get(bits, *value))
                .collect();
            if result.is_empty() {
                None
            } else {
                Some(Container::from_sorted_unique(&result))
            }
        }
        (Container::Bits(bits), Container::Array(values)) => {
            let mut words = bits.clone();
            for value in values {
                bit_clear(&mut words, *value);
            }
            normalize_bits(words)
        }
        (Container::Bits(left), Container::Bits(right)) => {
            let mut words = Box::new([0u64; BLOCK_WORDS]);
            for index in 0..BLOCK_WORDS {
                words[index] = left[index] & !right[index];
            }
            normalize_bits(words)
        }
    }
}

pub fn symmetric_difference_containers(left: &Container, right: &Container) -> Option<Container> {
    match (left, right) {
        (Container::Array(left), Container::Array(right)) => {
            let values = xor_arrays(left, right);
            if values.is_empty() {
                None
            } else {
                Some(Container::from_sorted_unique(&values))
            }
        }
        (Container::Bits(left), Container::Bits(right)) => {
            let mut words = Box::new([0u64; BLOCK_WORDS]);
            for index in 0..BLOCK_WORDS {
                words[index] = left[index] ^ right[index];
            }
            normalize_bits(words)
        }
        (Container::Bits(bits), Container::Array(values)) => {
            let mut words = bits.clone();
            for value in values {
                if bit_get(&words, *value) {
                    bit_clear(&mut words, *value);
                } else {
                    bit_set(&mut words, *value);
                }
            }
            normalize_bits(words)
        }
        (Container::Array(values), Container::Bits(bits)) => {
            let mut words = bits.clone();
            for value in values {
                if bit_get(&words, *value) {
                    bit_clear(&mut words, *value);
                } else {
                    bit_set(&mut words, *value);
                }
            }
            normalize_bits(words)
        }
    }
}
