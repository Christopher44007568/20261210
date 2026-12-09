//! Deterministic, allocation-free event identity hashing.
//!
//! String event ids are mapped to a 128-bit fingerprint made of two independent
//! splitmix64 mixings. Numeric ids use an exact tagged `u128` key, so the common
//! benchmark case (integer event ids) is deduped with zero collision risk.

/// The empty-slot marker used by the open-addressing table. Every real key is
/// nonzero: exact numeric keys always carry the top tag bit, and fingerprints
/// are mapped away from zero.
pub const EMPTY_KEY: u128 = 0;

/// Tag bit set on exact (numeric) event keys.
pub const EXACT_TAG: u128 = 1u128 << 127;

/// SplitMix64 finalizer. Deterministic across platforms and Rust versions.
#[must_use]
pub fn splitmix64(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9e37_79b9_7f4a_7c15);
    x = (x ^ (x >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
    x ^ (x >> 31)
}

/// Exact key for a numeric event id.
#[must_use]
pub fn exact_key(id: u64) -> u128 {
    EXACT_TAG | (id as u128)
}

/// 128-bit deterministic fingerprint of an arbitrary byte-string event id.
#[must_use]
pub fn fingerprint_bytes(data: &[u8]) -> u128 {
    let mut first = 0x243f_6a88_85a3_08d3_u64;
    let mut second = 0x1319_8a2e_0370_7344_u64;

    let mut offset = 0;
    while offset + 8 <= data.len() {
        let mut word = [0_u8; 8];
        word.copy_from_slice(&data[offset..offset + 8]);
        let chunk = u64::from_le_bytes(word);
        first = splitmix64(first ^ chunk);
        second = splitmix64(second ^ chunk.wrapping_mul(0x9e37_79b9_7f4a_7c15));
        offset += 8;
    }

    let mut tail_word = 0_u64;
    for (index, byte) in data[offset..].iter().enumerate() {
        tail_word |= (*byte as u64) << (8 * index);
    }
    let length_mix = data.len() as u64;
    first = splitmix64(first ^ tail_word ^ length_mix);
    second = splitmix64(second ^ tail_word ^ length_mix.wrapping_mul(0xd6e8_feb5_82cc_9e19));

    let key = ((first as u128) << 64) | (second as u128);
    if key == EMPTY_KEY {
        1
    } else {
        key
    }
}

/// Fast table index from a 128-bit key (well distributed via SplitMix).
#[must_use]
pub fn table_index(key: u128, mask: usize) -> usize {
    let mixed = splitmix64((key as u64) ^ (key >> 64) as u64);
    (mixed as usize) & mask
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fingerprint_is_stable_and_distinct() {
        let a = fingerprint_bytes(b"evt-000001");
        let b = fingerprint_bytes(b"evt-000001");
        let c = fingerprint_bytes(b"evt-000002");
        assert_eq!(a, b);
        assert_ne!(a, c);
        assert_ne!(a, EMPTY_KEY);
    }

    #[test]
    fn exact_keys_are_unique_and_nonempty() {
        assert_ne!(exact_key(0), EMPTY_KEY);
        assert_ne!(exact_key(0), exact_key(1));
        assert_ne!(exact_key(u64::MAX), EMPTY_KEY);
        assert_eq!(exact_key(42) & !EXACT_TAG, 42);
    }

    #[test]
    fn index_stays_in_range() {
        let mask = (1usize << 16) - 1;
        for id in 0..10_000u64 {
            assert!(table_index(exact_key(id), mask) <= mask);
            assert!(table_index(fingerprint_bytes(&id.to_le_bytes()), mask) <= mask);
        }
    }
}
