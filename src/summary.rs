use crate::hash::{fx_map, fx_map_with_capacity, FxMap};
use crate::result::{RankResult, RankStatus};
use std::hash::Hash;

/// A mergeable exact summary for Spearman rank correlation.
///
/// The hot path stores one sparse frequency entry per distinct paired value
/// `(x, y)`. Marginal frequencies and average ranks are derived only when
/// [`RankSummary::result`] is called. The complete observation stream is never
/// retained.
#[derive(Debug, Clone)]
pub struct RankSummary<V>
where
    V: Ord + Hash + Eq + Clone,
{
    valid_count: u64,
    missing_count: u64,
    invalid_count: u64,
    joint: FxMap<(V, V), u64>,
}

impl<V> Default for RankSummary<V>
where
    V: Ord + Hash + Eq + Clone,
{
    fn default() -> Self {
        Self::new()
    }
}

impl<V> RankSummary<V>
where
    V: Ord + Hash + Eq + Clone,
{
    pub fn new() -> Self {
        Self {
            valid_count: 0,
            missing_count: 0,
            invalid_count: 0,
            joint: fx_map(),
        }
    }

    pub fn with_capacity(distinct_pair_hint: usize) -> Self {
        Self {
            valid_count: 0,
            missing_count: 0,
            invalid_count: 0,
            joint: fx_map_with_capacity(distinct_pair_hint),
        }
    }

    #[inline]
    pub fn valid_count(&self) -> u64 {
        self.valid_count
    }

    #[inline]
    pub fn missing_count(&self) -> u64 {
        self.missing_count
    }

    #[inline]
    pub fn invalid_count(&self) -> u64 {
        self.invalid_count
    }

    /// Number of distinct x values represented by the joint table.
    ///
    /// The streaming hot path deliberately does not maintain duplicate marginal
    /// maps; this scans the sparse joint keys. Prefer [`RankResult::distinct_x`]
    /// after finalization when both marginals are needed.
    pub fn distinct_x(&self) -> usize {
        let mut seen = fx_map_with_capacity(self.joint.len());
        for (x, _) in self.joint.keys() {
            seen.entry(x.clone()).or_insert(());
        }
        seen.len()
    }

    /// Number of distinct y values represented by the joint table.
    pub fn distinct_y(&self) -> usize {
        let mut seen = fx_map_with_capacity(self.joint.len());
        for (_, y) in self.joint.keys() {
            seen.entry(y.clone()).or_insert(());
        }
        seen.len()
    }

    #[inline]
    pub fn distinct_pairs(&self) -> usize {
        self.joint.len()
    }

    pub fn joint_frequencies(&self) -> &FxMap<(V, V), u64> {
        &self.joint
    }

    /// Add one complete paired observation.
    #[inline]
    pub fn update(&mut self, x: V, y: V) {
        self.valid_count = self.valid_count.saturating_add(1);
        *self.joint.entry((x, y)).or_insert(0) += 1;
    }

    /// Add an observation whose coordinates are optional. A pair is valid
    /// only when both coordinates are present; missing coordinates are never
    /// replaced by a center or zero.
    #[inline]
    pub fn update_option(&mut self, x: Option<V>, y: Option<V>) {
        match (x, y) {
            (Some(x), Some(y)) => self.update(x, y),
            _ => self.missing_count = self.missing_count.saturating_add(1),
        }
    }

    #[inline]
    pub fn record_missing(&mut self) {
        self.missing_count = self.missing_count.saturating_add(1);
    }

    #[inline]
    pub fn record_invalid(&mut self) {
        self.invalid_count = self.invalid_count.saturating_add(1);
    }

    /// Merge another shard summary by additive frequency counts. The final
    /// rank calculation sorts keys, so shard arrival and merge order cannot
    /// change the result.
    pub fn merge(&mut self, mut other: Self) {
        self.valid_count = self.valid_count.saturating_add(other.valid_count);
        self.missing_count = self.missing_count.saturating_add(other.missing_count);
        self.invalid_count = self.invalid_count.saturating_add(other.invalid_count);

        for (key, count) in other.joint.drain() {
            *self.joint.entry(key).or_insert(0) += count;
        }
    }

    /// Merge a borrowed shard without consuming it.
    pub fn merge_ref(&mut self, other: &Self) {
        self.valid_count = self.valid_count.saturating_add(other.valid_count);
        self.missing_count = self.missing_count.saturating_add(other.missing_count);
        self.invalid_count = self.invalid_count.saturating_add(other.invalid_count);

        for (key, count) in &other.joint {
            let key = key.clone();
            *self.joint.entry(key).or_insert(0) += count;
        }
    }

    /// Compute the exact average-rank Pearson correlation and tie adjustments.
    pub fn result(&self) -> RankResult {
        let n = self.valid_count as i128;

        let mut x_counts: FxMap<V, u64> = fx_map();
        let mut y_counts: FxMap<V, u64> = fx_map();
        for ((x, y), count) in &self.joint {
            *x_counts.entry(x.clone()).or_insert(0) += count;
            *y_counts.entry(y.clone()).or_insert(0) += count;
        }

        let (x_rank2, x_ss, x_tie_numerator, x_tied_groups) = rank_moments(&x_counts, n);
        let (y_rank2, y_ss, y_tie_numerator, y_tied_groups) = rank_moments(&y_counts, n);

        let mut cross_product = 0_i128;
        for ((x, y), count) in &self.joint {
            let x_rank = x_rank2
                .get(x)
                .copied()
                .expect("joint x key must exist in marginal frequency map");
            let y_rank = y_rank2
                .get(y)
                .copied()
                .expect("joint y key must exist in marginal frequency map");
            cross_product += (*count as i128) * x_rank * y_rank;
        }

        let center = n + 1;
        let cross_deviation = cross_product - n * center * center;

        let status = if n == 0 {
            RankStatus::Empty
        } else if n == 1 {
            RankStatus::SingleObservation
        } else if x_ss == 0 && y_ss == 0 {
            RankStatus::ConstantBoth
        } else if x_ss == 0 {
            RankStatus::ConstantX
        } else if y_ss == 0 {
            RankStatus::ConstantY
        } else {
            RankStatus::Ok
        };

        let rho = if status.rho_defined() {
            let numerator = cross_deviation as f64;
            let denominator = ((x_ss as f64) * (y_ss as f64)).sqrt();
            let value = numerator / denominator;
            value.clamp(-1.0, 1.0)
        } else {
            0.0
        };

        RankResult {
            valid_count: self.valid_count,
            missing_count: self.missing_count,
            invalid_count: self.invalid_count,
            distinct_x: x_counts.len(),
            distinct_y: y_counts.len(),
            distinct_pairs: self.joint.len(),
            rho,
            rho_defined: status.rho_defined(),
            status,
            tie_correction_x: x_tie_numerator as f64 / 12.0,
            tie_correction_y: y_tie_numerator as f64 / 12.0,
            tied_group_count_x: x_tied_groups,
            tied_group_count_y: y_tied_groups,
            centered_rank_ss_x: x_ss as f64 / 4.0,
            centered_rank_ss_y: y_ss as f64 / 4.0,
            centered_rank_product_sum: cross_deviation as f64 / 4.0,
            exact_cross_rank2_product: cross_product,
            exact_cross_deviation: cross_deviation,
            exact_rank2_ss_x: x_ss,
            exact_rank2_ss_y: y_ss,
            exact_tie_numerator_x: x_tie_numerator,
            exact_tie_numerator_y: y_tie_numerator,
        }
    }
}

fn rank_moments<V>(counts: &FxMap<V, u64>, n: i128) -> (FxMap<&V, i128>, i128, i128, usize)
where
    V: Ord + Hash + Eq + Clone,
{
    let mut groups: Vec<(&V, u64)> = counts
        .iter()
        .map(|(value, count)| (value, *count))
        .collect();
    groups.sort_unstable_by_key(|(value, _)| *value);

    let mut ranks = fx_map_with_capacity(groups.len());
    let mut sum_squares = 0_i128;
    let mut tie_numerator = 0_i128;
    let mut tied_groups = 0_usize;
    let mut lower_count = 0_i128;
    let center = n + 1;

    for (value, count) in groups {
        let tie_size = count as i128;
        let rank2 = 2 * lower_count + tie_size + 1;
        ranks.insert(value, rank2);

        let deviation = rank2 - center;
        sum_squares += tie_size * deviation * deviation;
        tie_numerator += tie_size * tie_size * tie_size - tie_size;
        if count > 1 {
            tied_groups += 1;
        }

        lower_count += tie_size;
    }

    debug_assert_eq!(lower_count, n);
    (ranks, sum_squares, tie_numerator, tied_groups)
}
