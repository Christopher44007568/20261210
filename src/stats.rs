use crate::error::{ContingencyError, Result};
use crate::table::ContingencyTable;

#[link(name = "m")]
extern "C" {
    fn lgamma(value: f64) -> f64;
}

#[inline]
fn ln_gamma(value: f64) -> f64 {
    unsafe { lgamma(value) }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TestStatus {
    Empty,
    SingleCategory,
    DegenerateDimension,
    Ok,
}

impl TestStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Empty => "empty",
            Self::SingleCategory => "single_category",
            Self::DegenerateDimension => "degenerate_dimension",
            Self::Ok => "ok",
        }
    }
}

#[derive(Debug, Clone)]
pub struct ExtraTest {
    pub statistic: f64,
    pub p_value: f64,
    pub df: u64,
}

#[derive(Debug, Clone)]
pub struct TestOutcome {
    pub status: TestStatus,
    pub test_name: &'static str,
    pub alpha: f64,
    pub statistic: f64,
    pub p_value: f64,
    pub df: u64,
    pub critical_value: Option<f64>,
    pub reject: bool,
    pub conclusion: &'static str,
    pub testable: bool,
    pub total: u128,
    pub row_category_count: usize,
    pub column_category_count: usize,
    pub active_row_count: usize,
    pub active_column_count: usize,
    pub empty_row_count: usize,
    pub empty_column_count: usize,
    pub nonzero_cell_count: usize,
    pub full_cell_count: Option<usize>,
    pub yates_2x2: Option<ExtraTest>,
    pub likelihood_ratio: Option<ExtraTest>,
}

pub fn evaluate(table: &ContingencyTable, alpha: f64) -> Result<TestOutcome> {
    if !(0.0 < alpha && alpha < 1.0) || !alpha.is_finite() {
        return Err(ContingencyError::InvalidInput {
            message: format!("alpha must be finite and in (0, 1), got {alpha}"),
        });
    }

    let total = table.total();
    let row_count = table.row_labels().len();
    let column_count = table.column_labels().len();
    let active_rows = table.active_row_count();
    let active_columns = table.active_column_count();
    let empty_rows = row_count - active_rows;
    let empty_columns = column_count - active_columns;
    let nonzero_cells = table.nonzero_cell_count();
    let full_cells = table.full_cell_count();

    if total == 0 {
        return Ok(TestOutcome {
            status: TestStatus::Empty,
            test_name: "pearson_chi_square_independence",
            alpha,
            statistic: 0.0,
            p_value: 1.0,
            df: 0,
            critical_value: None,
            reject: false,
            conclusion: "empty_table_not_tested",
            testable: false,
            total,
            row_category_count: row_count,
            column_category_count: column_count,
            active_row_count: active_rows,
            active_column_count: active_columns,
            empty_row_count: empty_rows,
            empty_column_count: empty_columns,
            nonzero_cell_count: nonzero_cells,
            full_cell_count: full_cells,
            yates_2x2: None,
            likelihood_ratio: None,
        });
    }

    if active_rows == 1 && active_columns == 1 {
        return Ok(TestOutcome {
            status: TestStatus::SingleCategory,
            test_name: "pearson_chi_square_independence",
            alpha,
            statistic: 0.0,
            p_value: 1.0,
            df: 0,
            critical_value: None,
            reject: false,
            conclusion: "single_category_not_tested",
            testable: false,
            total,
            row_category_count: row_count,
            column_category_count: column_count,
            active_row_count: active_rows,
            active_column_count: active_columns,
            empty_row_count: empty_rows,
            empty_column_count: empty_columns,
            nonzero_cell_count: nonzero_cells,
            full_cell_count: full_cells,
            yates_2x2: None,
            likelihood_ratio: None,
        });
    }

    if active_rows < 2 || active_columns < 2 {
        return Ok(TestOutcome {
            status: TestStatus::DegenerateDimension,
            test_name: "pearson_chi_square_independence",
            alpha,
            statistic: 0.0,
            p_value: 1.0,
            df: 0,
            critical_value: None,
            reject: false,
            conclusion: "degenerate_dimension_not_tested",
            testable: false,
            total,
            row_category_count: row_count,
            column_category_count: column_count,
            active_row_count: active_rows,
            active_column_count: active_columns,
            empty_row_count: empty_rows,
            empty_column_count: empty_columns,
            nonzero_cell_count: nonzero_cells,
            full_cell_count: full_cells,
            yates_2x2: None,
            likelihood_ratio: None,
        });
    }

    let statistic = pearson_statistic(table);
    let df = ((active_rows - 1) * (active_columns - 1)) as u64;
    let p_value = chi2_survival(statistic, df);
    let critical_value = chi2_quantile(alpha, df);
    let reject = p_value <= alpha;
    let conclusion = if reject {
        "reject_independence"
    } else {
        "do_not_reject_independence"
    };

    let yates_2x2 = yates_2x2(table);
    let likelihood_ratio = likelihood_ratio_statistic(table).map(|statistic| ExtraTest {
        statistic,
        p_value: chi2_survival(statistic, df),
        df,
    });

    Ok(TestOutcome {
        status: TestStatus::Ok,
        test_name: "pearson_chi_square_independence",
        alpha,
        statistic,
        p_value,
        df,
        critical_value,
        reject,
        conclusion,
        testable: true,
        total,
        row_category_count: row_count,
        column_category_count: column_count,
        active_row_count: active_rows,
        active_column_count: active_columns,
        empty_row_count: empty_rows,
        empty_column_count: empty_columns,
        nonzero_cell_count: nonzero_cells,
        full_cell_count: full_cells,
        yates_2x2,
        likelihood_ratio,
    })
}

fn pearson_statistic(table: &ContingencyTable) -> f64 {
    let total = table.total();
    let total_squared = total.checked_mul(total);
    let mut sum_rc_products = 0_u128;
    let mut use_exact_zero_mass = true;
    let mut terms = KahanSum::new();
    let mut positive_terms = KahanSum::new();

    let canonical_cells = table.canonical_cells(crate::table::CategoryOrder::Lexicographic);
    for cell in &canonical_cells {
        let row_margin = table.row_margin(cell.row).unwrap_or(0);
        let column_margin = table.column_margin(cell.column).unwrap_or(0);
        let count = cell.count;

        let rc_product = match row_margin.checked_mul(column_margin) {
            Some(product) => product,
            None => {
                use_exact_zero_mass = false;
                continue;
            }
        };
        sum_rc_products = match sum_rc_products.checked_add(rc_product) {
            Some(sum) => sum,
            None => {
                use_exact_zero_mass = false;
                sum_rc_products = 0;
                break;
            }
        };

        let term = match total
            .checked_mul(count)
            .map(|total_count| total_count.abs_diff(rc_product))
        {
            Some(difference) => {
                let difference_f64 = difference as f64;
                let denominator = total as f64 * row_margin as f64 * column_margin as f64;
                difference_f64 * difference_f64 / denominator
            }
            None => {
                let total_f64 = total as f64;
                let count_f64 = count as f64;
                let row_f64 = row_margin as f64;
                let column_f64 = column_margin as f64;
                total_f64 * count_f64 * count_f64 / (row_f64 * column_f64)
            }
        };
        terms.add(term);

        let positive_term =
            total as f64 * count as f64 * count as f64 / (row_margin as f64 * column_margin as f64);
        positive_terms.add(positive_term);
    }

    if use_exact_zero_mass {
        if let Some(n_squared) = total_squared {
            let zero_mass_numerator = n_squared.saturating_sub(sum_rc_products);
            let zero_mass = zero_mass_numerator as f64 / total as f64;
            terms.add(zero_mass);
            return terms.value().max(0.0);
        }
    }

    (positive_terms.value() - total as f64).max(0.0)
}

fn likelihood_ratio_statistic(table: &ContingencyTable) -> Option<f64> {
    let total = table.total();
    let mut sum = KahanSum::new();
    let canonical_cells = table.canonical_cells(crate::table::CategoryOrder::Lexicographic);
    for cell in &canonical_cells {
        let row_margin = table.row_margin(cell.row).unwrap_or(0);
        let column_margin = table.column_margin(cell.column).unwrap_or(0);
        let count = cell.count;
        let expected = row_margin as f64 * column_margin as f64 / total as f64;
        if expected > 0.0 {
            let ratio = count as f64 / expected;
            if ratio > 0.0 {
                sum.add(2.0 * count as f64 * ratio.ln());
            }
        }
    }
    Some(sum.value().max(0.0))
}

fn yates_2x2(table: &ContingencyTable) -> Option<ExtraTest> {
    if table.active_row_count() != 2 || table.active_column_count() != 2 {
        return None;
    }
    let rows = table.canonical_row_margins(crate::table::CategoryOrder::Lexicographic);
    let columns = table.canonical_column_margins(crate::table::CategoryOrder::Lexicographic);
    if rows.len() != 2 || columns.len() != 2 {
        return None;
    }
    let a = table.count(&rows[0].0, &columns[0].0);
    let b = table.count(&rows[0].0, &columns[1].0);
    let c = table.count(&rows[1].0, &columns[0].0);
    let d = table.count(&rows[1].0, &columns[1].0);
    let total = table.total();
    let row_one = a + b;
    let row_two = c + d;
    let column_one = a + c;
    let column_two = b + d;

    let determinant = (a * d).abs_diff(b * c);
    let half_total = total / 2;
    let corrected_difference = determinant.saturating_sub(half_total);
    if corrected_difference == 0 {
        return Some(ExtraTest {
            statistic: 0.0,
            p_value: 1.0,
            df: 1,
        });
    }

    let statistic = (total as f64) * (corrected_difference as f64).powi(2)
        / ((row_one as f64) * (row_two as f64) * (column_one as f64) * (column_two as f64));
    let p_value = chi2_survival(statistic, 1);
    Some(ExtraTest {
        statistic: statistic.max(0.0),
        p_value,
        df: 1,
    })
}

#[derive(Debug, Clone, Copy, Default)]
struct KahanSum {
    sum: f64,
    correction: f64,
}

impl KahanSum {
    fn new() -> Self {
        Self::default()
    }

    fn add(&mut self, value: f64) {
        let adjusted = value - self.correction;
        let next = self.sum + adjusted;
        self.correction = (next - self.sum) - adjusted;
        self.sum = next;
    }

    fn value(&self) -> f64 {
        self.sum
    }
}

pub fn chi2_survival(statistic: f64, degrees_of_freedom: u64) -> f64 {
    if !statistic.is_finite() || statistic <= 0.0 || degrees_of_freedom == 0 {
        return 1.0;
    }
    let a = degrees_of_freedom as f64 / 2.0;
    let x = statistic / 2.0;
    regularized_upper_gamma(a, x)
}

pub fn chi2_quantile(probability: f64, degrees_of_freedom: u64) -> Option<f64> {
    if !(0.0 < probability && probability < 1.0) || degrees_of_freedom == 0 {
        return None;
    }
    let mut low = 0.0_f64;
    let mut high = 1.0_f64;
    for _ in 0..128 {
        if chi2_survival(high, degrees_of_freedom) <= probability {
            break;
        }
        high *= 2.0;
        if !high.is_finite() {
            return None;
        }
    }
    for _ in 0..100 {
        let middle = (low + high) / 2.0;
        if chi2_survival(middle, degrees_of_freedom) > probability {
            low = middle;
        } else {
            high = middle;
        }
    }
    Some((low + high) / 2.0)
}

fn regularized_upper_gamma(a: f64, x: f64) -> f64 {
    if x <= 0.0 {
        return 1.0;
    }
    if x < a + 1.0 {
        let lower = regularized_lower_gamma_series(a, x);
        (1.0 - lower).clamp(0.0, 1.0)
    } else {
        upper_gamma_continuous_fraction(a, x).clamp(0.0, 1.0)
    }
}

fn regularized_lower_gamma_series(a: f64, x: f64) -> f64 {
    const EPSILON: f64 = 1.0e-15;
    let mut ap = a;
    let mut term = 1.0 / a;
    let mut sum = term;
    for _ in 0..1000 {
        ap += 1.0;
        term *= x / ap;
        sum += term;
        if term.abs() <= sum.abs() * EPSILON {
            break;
        }
    }
    let log_front = -x + a * x.ln() - ln_gamma(a);
    if log_front < -745.0 {
        return 0.0;
    }
    (sum * log_front.exp()).clamp(0.0, 1.0)
}

fn upper_gamma_continuous_fraction(a: f64, x: f64) -> f64 {
    const EPSILON: f64 = 1.0e-15;
    const TINY: f64 = 1.0e-300;

    let mut b = x + 1.0 - a;
    let mut c = 1.0e300;
    let mut d = 1.0 / b;
    let mut fraction = d;

    for iteration in 1..=1000 {
        let an = -(iteration as f64) * (iteration as f64 - a);
        b += 2.0;
        d = an * d + b;
        if d.abs() < TINY {
            d = TINY;
        }
        c = b + an / c;
        if c.abs() < TINY {
            c = TINY;
        }
        d = 1.0 / d;
        let delta = d * c;
        fraction *= delta;
        if (delta - 1.0).abs() <= EPSILON && iteration > 10 {
            break;
        }
    }

    let log_front = -x + a * x.ln() - ln_gamma(a);
    if log_front < -745.0 {
        return 0.0;
    }
    fraction * log_front.exp()
}
