use std::cmp::Ordering;
use std::hash::{Hash, Hasher};

const HIGH_BIT: u64 = 1_u64 << 63;

/// A total-order key for binary64 values that groups `+0.0` and `-0.0`.
///
/// `NaN` is deliberately rejected by [`OrderedF64::new`]: it is not an
/// order-preserving numeric observation and must be handled as invalid input.
#[derive(Clone, Copy, Debug)]
pub struct OrderedF64(u64);

impl OrderedF64 {
    pub fn new(value: f64) -> Option<Self> {
        if value.is_nan() {
            return None;
        }

        let bits = if value == 0.0 { 0 } else { value.to_bits() };
        let key = if bits & HIGH_BIT == 0 {
            bits ^ HIGH_BIT
        } else {
            !bits
        };
        Some(Self(key))
    }

    pub fn from_bits_key(key: u64) -> Self {
        Self(key)
    }

    pub fn key(self) -> u64 {
        self.0
    }

    pub fn to_f64(self) -> f64 {
        let key = self.0;
        if key == HIGH_BIT {
            0.0
        } else if key & HIGH_BIT == 0 {
            f64::from_bits(!key)
        } else {
            f64::from_bits(key ^ HIGH_BIT)
        }
    }
}

impl PartialEq for OrderedF64 {
    fn eq(&self, other: &Self) -> bool {
        self.0 == other.0
    }
}

impl Eq for OrderedF64 {}

impl Hash for OrderedF64 {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.0.hash(state);
    }
}

impl PartialOrd for OrderedF64 {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for OrderedF64 {
    fn cmp(&self, other: &Self) -> Ordering {
        self.0.cmp(&other.0)
    }
}

impl TryFrom<f64> for OrderedF64 {
    type Error = &'static str;

    fn try_from(value: f64) -> Result<Self, Self::Error> {
        Self::new(value).ok_or("NaN cannot be used as an ordered rank value")
    }
}
