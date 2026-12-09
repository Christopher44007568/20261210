use std::fmt::Write as _;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RankStatus {
    Ok,
    Empty,
    SingleObservation,
    ConstantX,
    ConstantY,
    ConstantBoth,
}

impl RankStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Ok => "ok",
            Self::Empty => "empty",
            Self::SingleObservation => "single_observation",
            Self::ConstantX => "constant_x",
            Self::ConstantY => "constant_y",
            Self::ConstantBoth => "constant_both",
        }
    }

    pub fn rho_defined(self) -> bool {
        matches!(self, Self::Ok)
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct RankResult {
    pub valid_count: u64,
    pub missing_count: u64,
    pub invalid_count: u64,
    pub distinct_x: usize,
    pub distinct_y: usize,
    pub distinct_pairs: usize,
    pub rho: f64,
    pub rho_defined: bool,
    pub status: RankStatus,
    pub tie_correction_x: f64,
    pub tie_correction_y: f64,
    pub tied_group_count_x: usize,
    pub tied_group_count_y: usize,
    pub centered_rank_ss_x: f64,
    pub centered_rank_ss_y: f64,
    pub centered_rank_product_sum: f64,
    pub exact_cross_rank2_product: i128,
    pub exact_cross_deviation: i128,
    pub exact_rank2_ss_x: i128,
    pub exact_rank2_ss_y: i128,
    pub exact_tie_numerator_x: i128,
    pub exact_tie_numerator_y: i128,
}

impl RankResult {
    /// Convenience coefficient for callers that need a finite number even for
    /// degenerate series. Prefer [`RankResult::rho`] together with
    /// [`RankResult::rho_defined`] for statistically strict handling.
    pub fn rho_or_zero(&self) -> f64 {
        if self.rho_defined {
            self.rho
        } else {
            0.0
        }
    }

    pub fn to_json(&self) -> String {
        let mut out = String::with_capacity(1024);
        let _ = write!(
            out,
            "{{\n  \"schema\": \"rank-correlation/1\",\n  \
             \"valid_count\": {},\n  \
             \"missing_count\": {},\n  \
             \"invalid_count\": {},\n  \
             \"distinct_x\": {},\n  \
             \"distinct_y\": {},\n  \
             \"distinct_pairs\": {},\n  \
             \"rho\": {},\n  \
             \"rho_defined\": {},\n  \
             \"status\": \"{}\",\n  \
             \"tie_correction_x\": {},\n  \
             \"tie_correction_y\": {},\n  \
             \"tied_group_count_x\": {},\n  \
             \"tied_group_count_y\": {},\n  \
             \"centered_rank_ss_x\": {},\n  \
             \"centered_rank_ss_y\": {},\n  \
             \"centered_rank_product_sum\": {},\n  \
             \"exact\": {{\n  \
               \"cross_rank2_product\": {},\n  \
               \"cross_deviation\": {},\n  \
               \"rank2_ss_x\": {},\n  \
               \"rank2_ss_y\": {},\n  \
               \"tie_numerator_x\": {},\n  \
               \"tie_numerator_y\": {}\n  }}\n}}",
            self.valid_count,
            self.missing_count,
            self.invalid_count,
            self.distinct_x,
            self.distinct_y,
            self.distinct_pairs,
            self.rho,
            self.rho_defined,
            self.status.as_str(),
            self.tie_correction_x,
            self.tie_correction_y,
            self.tied_group_count_x,
            self.tied_group_count_y,
            self.centered_rank_ss_x,
            self.centered_rank_ss_y,
            self.centered_rank_product_sum,
            self.exact_cross_rank2_product,
            self.exact_cross_deviation,
            self.exact_rank2_ss_x,
            self.exact_rank2_ss_y,
            self.exact_tie_numerator_x,
            self.exact_tie_numerator_y,
        );
        out
    }
}
