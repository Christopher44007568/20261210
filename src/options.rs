use crate::matrix::Scalar;

/// Rules for zero-valued sparse entries.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum ZeroPolicy {
    /// Remove exact zero inputs before summing and remove a coalesced group
    /// whose left-folded sum is exactly zero.
    #[default]
    Canonical,
    /// Remove exact zero inputs, but retain nonzero-coordinate groups whose
    /// duplicate sum cancels to zero.
    SkipInputOnly,
    /// Keep every input value and every coalesced group, including zeros.
    Preserve,
}

impl ZeroPolicy {
    pub fn keeps_input(self, value: Scalar) -> bool {
        match self {
            ZeroPolicy::Preserve => true,
            ZeroPolicy::Canonical | ZeroPolicy::SkipInputOnly => value != 0.0,
        }
    }

    pub fn filters_aggregated_zero(self) -> bool {
        matches!(self, ZeroPolicy::Canonical)
    }
}

/// Tuning knobs for deterministic transposition.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct TransposeOptions {
    pub zero_policy: ZeroPolicy,
}

impl TransposeOptions {
    pub const fn canonical() -> Self {
        Self {
            zero_policy: ZeroPolicy::Canonical,
        }
    }
}
