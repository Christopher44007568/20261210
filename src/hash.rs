use std::hash::{BuildHasherDefault, Hasher};
use std::ops::BitXor;

#[derive(Clone, Copy, Default)]
pub struct FxHasher {
    hash: usize,
}

const FX_SEED: usize = 0x517c_c1b7_2722_0a95;

impl FxHasher {
    #[inline]
    fn add_usize(&mut self, value: usize) {
        self.hash = self.hash.rotate_left(5).bitxor(value).wrapping_mul(FX_SEED);
    }
}

impl Hasher for FxHasher {
    #[inline]
    fn finish(&self) -> u64 {
        let mut value = self.hash as u64;
        value ^= value >> 33;
        value = value.wrapping_mul(0xff51_afd7_ed55_8ccd);
        value ^= value >> 33;
        value = value.wrapping_mul(0xc4ce_b9fe_1a85_ec53);
        value ^= value >> 33;
        value
    }

    #[inline]
    fn write(&mut self, bytes: &[u8]) {
        let mut hash = self.hash;
        let mut rest = bytes;

        while rest.len() >= std::mem::size_of::<usize>() {
            let mut word = [0_u8; std::mem::size_of::<usize>()];
            let word_len = word.len();
            word.copy_from_slice(&rest[..word_len]);
            let value = usize::from_ne_bytes(word);
            hash = hash.rotate_left(5).bitxor(value).wrapping_mul(FX_SEED);
            rest = &rest[word.len()..];
        }

        if rest.len() >= 4 {
            let mut word = [0_u8; 4];
            word.copy_from_slice(&rest[..4]);
            let value = u32::from_ne_bytes(word) as usize;
            hash = hash.rotate_left(5).bitxor(value).wrapping_mul(FX_SEED);
            rest = &rest[4..];
        }

        if rest.len() >= 2 {
            let mut word = [0_u8; 2];
            word.copy_from_slice(&rest[..2]);
            let value = u16::from_ne_bytes(word) as usize;
            hash = hash.rotate_left(5).bitxor(value).wrapping_mul(FX_SEED);
            rest = &rest[2..];
        }

        if let Some(&byte) = rest.first() {
            hash = hash
                .rotate_left(5)
                .bitxor(byte as usize)
                .wrapping_mul(FX_SEED);
        }

        self.hash = hash;
    }

    #[inline]
    fn write_usize(&mut self, value: usize) {
        self.add_usize(value);
    }

    #[inline]
    fn write_u64(&mut self, value: u64) {
        self.add_usize(value as usize);
    }

    #[inline]
    fn write_u32(&mut self, value: u32) {
        self.add_usize(value as usize);
    }
}

pub type FxBuildHasher = BuildHasherDefault<FxHasher>;

pub type FxMap<K, V> = std::collections::HashMap<K, V, FxBuildHasher>;

pub fn fx_map<K, V>() -> FxMap<K, V> {
    FxMap::with_hasher(FxBuildHasher::default())
}

pub fn fx_map_with_capacity<K, V>(capacity: usize) -> FxMap<K, V> {
    FxMap::with_capacity_and_hasher(capacity, FxBuildHasher::default())
}
