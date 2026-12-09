//! Fixed-capacity open-addressing dedup table.
//!
//! Memory is allocated once at construction and never grows with the number of
//! processed records: the table holds at most `capacity` slots and refuses new
//! keys at a 70 % load factor with a typed error instead of silently dropping
//! or double-counting an event. Linear probing keeps the hot path allocation
//! free and cache friendly.

use crate::error::{Error, Result};
use crate::hash::{table_index, EMPTY_KEY};

/// One table slot: the event identity plus the canonical first-seen payload.
#[derive(Clone, Copy, Debug)]
pub struct Slot {
    pub key: u128,
    pub weight: f64,
    pub success: u8,
}

impl Slot {
    const EMPTY: Slot = Slot {
        key: EMPTY_KEY,
        weight: 0.0,
        success: 0,
    };
}

/// Result of a dedup insertion attempt.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum InsertOutcome {
    /// The key was new and its payload was stored.
    New,
    /// The key was already present; the record is a duplicate and was ignored.
    Duplicate,
}

/// Fixed-size open-addressing hash set with per-key first-seen payload.
#[derive(Debug)]
pub struct DedupTable {
    slots: Vec<Slot>,
    mask: usize,
    len: usize,
}

impl DedupTable {
    /// Create a table with at least `requested` slots, rounded up to a power of
    /// two (minimum 16 slots).
    pub fn new(requested: usize) -> Result<Self> {
        let mut capacity = requested.max(16);
        capacity = capacity.next_power_of_two();
        // Guard against absurd allocations on 32-bit or misconfigured callers.
        if capacity > (1usize << 30) {
            return Err(Error::InvalidArgument(format!(
                "dedup capacity {capacity} exceeds the 2^30 slot safety limit"
            )));
        }
        let slots = vec![Slot::EMPTY; capacity];
        Ok(Self {
            slots,
            mask: capacity - 1,
            len: 0,
        })
    }

    #[must_use]
    pub fn capacity(&self) -> usize {
        self.slots.len()
    }

    #[must_use]
    pub fn len(&self) -> usize {
        self.len
    }

    #[must_use]
    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    /// Compact on-disk/state size of the raw slot array (25 bytes per slot).
    #[must_use]
    pub fn raw_byte_len(&self) -> usize {
        self.slots.len() * 25
    }

    /// Insert `key` with its first-seen `(success, weight)` payload.
    ///
    /// Returns [`InsertOutcome::New`] when the event was stored and
    /// [`InsertOutcome::Duplicate`] when the key already existed (the new
    /// payload is ignored, implementing first-seen-wins idempotent ingestion).
    pub fn insert(&mut self, key: u128, success: bool, weight: f64) -> Result<InsertOutcome> {
        if key == EMPTY_KEY {
            return Err(Error::Parse("dedup key must not be zero".into()));
        }
        // Stay below the load at which linear probing degrades sharply.
        if self.len * 10 >= self.capacity() * 7 {
            return Err(Error::DedupTableFull {
                capacity_slots: self.capacity(),
                occupied: self.len,
            });
        }

        let mut index = table_index(key, self.mask);
        loop {
            let slot = &mut self.slots[index];
            if slot.key == EMPTY_KEY {
                *slot = Slot {
                    key,
                    weight,
                    success: u8::from(success),
                };
                self.len += 1;
                return Ok(InsertOutcome::New);
            }
            if slot.key == key {
                return Ok(InsertOutcome::Duplicate);
            }
            index = (index + 1) & self.mask;
        }
    }

    /// Iterate occupied slots in deterministic table-array order.
    pub fn occupied(&self) -> impl Iterator<Item = &Slot> {
        self.slots.iter().filter(|slot| slot.key != EMPTY_KEY)
    }

    /// Raw slot array access used by the snapshot codec.
    #[must_use]
    pub fn slots(&self) -> &[Slot] {
        &self.slots
    }

    /// Rebuild a table from serialized slots (snapshot restore).
    pub fn from_slots(slots: Vec<Slot>, len: usize) -> Result<Self> {
        if !slots.len().is_power_of_two() || slots.len() < 16 {
            return Err(Error::CorruptSnapshot(
                "dedup slot array has invalid capacity".into(),
            ));
        }
        if len > slots.len() {
            return Err(Error::CorruptSnapshot(
                "dedup occupancy exceeds capacity".into(),
            ));
        }
        Ok(Self {
            mask: slots.len() - 1,
            slots,
            len,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::hash::exact_key;

    #[test]
    fn dedup_counts_each_key_once() {
        let mut table = DedupTable::new(64).unwrap();
        let key = exact_key(7);
        assert_eq!(table.insert(key, true, 1.0).unwrap(), InsertOutcome::New);
        assert_eq!(
            table.insert(key, false, 9.0).unwrap(),
            InsertOutcome::Duplicate
        );
        assert_eq!(table.len(), 1);
        let slot = table.occupied().next().unwrap();
        assert_eq!(slot.success, 1);
        assert_eq!(slot.weight, 1.0); // first-seen payload wins
    }

    #[test]
    fn fixed_capacity_rejects_overflow() {
        let mut table = DedupTable::new(16).unwrap(); // 16 slots, 70% -> 11 keys max
        for id in 0..12u64 {
            assert!(table.insert(exact_key(id), true, 1.0).is_ok());
        }
        let err = table.insert(exact_key(100), true, 1.0).unwrap_err();
        assert!(matches!(err, Error::DedupTableFull { .. }));
        assert_eq!(table.len(), 12);
    }

    #[test]
    fn probing_handles_clustered_keys() {
        let mut table = DedupTable::new(1024).unwrap();
        for id in 0..500u64 {
            table.insert(exact_key(id), id % 2 == 0, id as f64).unwrap();
        }
        assert_eq!(table.len(), 500);
        for id in 0..500u64 {
            assert_eq!(
                table.insert(exact_key(id), false, 0.0).unwrap(),
                InsertOutcome::Duplicate
            );
        }
    }
}
