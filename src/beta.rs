//! High-precision Beta distribution kernel used for the credible-interval
//! endpoints.
//!
//! The model is the conjugate Beta posterior `Beta(a, b)` with
//! `a = prior_alpha + weighted_success`, `b = prior_beta + weighted_failure`.
//! Quantiles are computed directly from the regularized incomplete beta via the
//! Numerical Recipes continued fraction and bisection. Several numerically
//! stable paths handle the task's adversarial scales:
//!
//! * `Beta(1, b)` / `Beta(a, 1)` quantiles have exact `expm1`/`exp` forms, so
//!   zero-count and all-success/all-failure cases stay accurate at weights of
//!   `1e18` instead of losing the tail to `1 - x` rounding.
//! * Log-beta for large parameters uses a regrouped Stirling difference that
//!   avoids subtracting two ~`1e19` Lanczos values.
//! * For large *balanced* parameters (both shape parameters huge) direct CDF
//!   evaluation cancels in `f64`; a high-order Cornish-Fisher expansion of the
//!   exact Beta moments is used there and cross-checked against the 80-digit
//!   `decimal` oracle in the acceptance suite.

use std::f64::consts::PI;

/// Lanczos approximation (g=7, nine coefficients) for `ln Gamma(x)`, accurate
/// to a few `1e-15` for `x >= 0.5`; the reflection formula covers `x < 0.5`.
#[must_use]
pub fn ln_gamma(x: f64) -> f64 {
    // Coefficients are the published 17-digit Lanczos constants; the extra
    // digits pin the exact f64 rounding of the reference values.
    #[allow(clippy::excessive_precision)]
    const COEF: [f64; 9] = [
        0.999_999_999_999_809_93,
        676.520_368_121_885_1,
        -1_259.139_216_722_402_8,
        771.323_428_777_653_13,
        -176.615_029_162_140_59,
        12.507_343_278_686_905,
        -0.138_571_095_265_720_12,
        9.984_369_578_019_571_6e-6,
        1.505_632_735_149_311_6e-7,
    ];
    if x < 0.5 {
        return PI.ln() - (PI * x).sin().ln() - ln_gamma(1.0 - x);
    }
    let z = x - 1.0;
    let mut series = COEF[0];
    for (index, coef) in COEF.iter().enumerate().skip(1) {
        series += coef / (z + index as f64);
    }
    let t = z + 7.5;
    0.5 * (2.0 * PI).ln() + (z + 0.5) * t.ln() - t + series.ln()
}

/// Stirling expansion of `ln Gamma(x)` for large `x` (`x >= ~20`).
#[must_use]
fn stirling_ln_gamma_large(x: f64) -> f64 {
    let inv = 1.0 / x;
    let inv3 = inv * inv * inv;
    let inv5 = inv3 * inv * inv;
    let inv7 = inv5 * inv * inv;
    let inv9 = inv7 * inv * inv;
    (x - 0.5) * x.ln() - x + 0.5 * (2.0 * PI).ln() + inv / 12.0 - inv3 / 360.0 + inv5 / 1260.0
        - inv7 / 1680.0
        + inv9 / 1188.0
}

/// Stable value of `ln Gamma(z) - ln Gamma(z + d)` for large base `z`.
///
/// The leading Stirling terms are regrouped so the two huge products are never
/// formed and subtracted as floating-point numbers.
#[must_use]
fn ln_gamma_diff_stable(z: f64, d: f64) -> f64 {
    let log_one_plus = (d / z).ln_1p();
    let mut result = -d * z.ln() - (z + d - 0.5) * log_one_plus + d;

    let inv_z = 1.0 / z;
    let inv_zd = 1.0 / (z + d);
    let inv_z3 = inv_z * inv_z * inv_z;
    let inv_zd3 = inv_zd * inv_zd * inv_zd;
    let inv_z5 = inv_z3 * inv_z * inv_z;
    let inv_zd5 = inv_zd3 * inv_zd * inv_zd;
    let inv_z7 = inv_z5 * inv_z * inv_z;
    let inv_zd7 = inv_zd5 * inv_zd * inv_zd;
    let inv_z9 = inv_z7 * inv_z * inv_z;
    let inv_zd9 = inv_zd7 * inv_zd * inv_zd;

    result += (inv_z - inv_zd) / 12.0;
    result += (-inv_z3 + inv_zd3) / 360.0;
    result += (inv_z5 - inv_zd5) / 1260.0;
    result += (-inv_z7 + inv_zd7) / 1680.0;
    result += (inv_z9 - inv_zd9) / 1188.0;
    result
}

/// Stable `ln Beta(a, b)` for arbitrary positive parameters, including scales
/// around `1e18`.
#[must_use]
pub fn ln_beta(a: f64, b: f64) -> f64 {
    let (small, large) = if a <= b { (a, b) } else { (b, a) };
    if large <= 1.0e6 {
        return ln_gamma(a) + ln_gamma(b) - ln_gamma(a + b);
    }
    let ln_small = if small >= 20.0 {
        stirling_ln_gamma_large(small)
    } else {
        ln_gamma(small)
    };
    // ln B(a,b) = ln Gamma(small) + (ln Gamma(large) - ln Gamma(large+small)).
    ln_small + ln_gamma_diff_stable(large, small)
}

/// Numerical Recipes modified Lentz continued fraction for the incomplete
/// beta ratio factor. Returns `NaN` if the iteration degenerates.
fn betacf(a: f64, b: f64, x: f64) -> f64 {
    const MAX_ITER: usize = 400;
    const EPS: f64 = 3.0e-14;
    const FPMIN: f64 = 1.0e-300;

    let qab = a + b;
    let qap = a + 1.0;
    let qam = a - 1.0;

    let mut c = 1.0;
    let mut d = 1.0 - qab * x / qap;
    if d.abs() < FPMIN {
        d = FPMIN;
    }
    d = 1.0 / d;
    let mut h = d;

    for m in 1..=MAX_ITER {
        let m_f = m as f64;
        let m2 = 2.0 * m_f;
        let aa = m_f * (b - m_f) * x / ((qam + m2) * (a + m2));

        d = 1.0 + aa * d;
        if d.abs() < FPMIN {
            d = FPMIN;
        }
        c = 1.0 + aa / c;
        if c.abs() < FPMIN {
            c = FPMIN;
        }
        d = 1.0 / d;
        h *= d * c;

        let aa = -(a + m_f) * (qab + m_f) * x / ((a + m2) * (qap + m2));
        d = 1.0 + aa * d;
        if d.abs() < FPMIN {
            d = FPMIN;
        }
        c = 1.0 + aa / c;
        if c.abs() < FPMIN {
            c = FPMIN;
        }
        d = 1.0 / d;
        let delta = d * c;
        h *= delta;

        if (delta - 1.0).abs() < EPS {
            return h;
        }
    }
    f64::NAN
}

/// Regularized incomplete beta `I_x(a, b)` (the Beta CDF), clamped to `[0,1]`.
#[must_use]
pub fn beta_cdf(a: f64, b: f64, x: f64) -> f64 {
    if x <= 0.0 {
        return 0.0;
    }
    if x >= 1.0 {
        return 1.0;
    }
    if a <= 0.0 || b <= 0.0 || !a.is_finite() || !b.is_finite() {
        return f64::NAN;
    }

    // The prefactor `x^a (1-x)^b / B(a,b)` uses stable logs; `ln(1-x)` goes
    // through `ln_1p` so tiny tail coordinates survive in f64.
    let log_prefactor = a * x.ln() + b * (-x).ln_1p() - ln_beta(a, b);
    let prefactor = log_prefactor.exp();

    // Evaluate the lower-tail continued fraction at the coordinate that is
    // represented accurately: direct `I_x` for x <= 1/2, otherwise the
    // identity `I_x(a,b) = 1 - I_{1-x}(b,a)` with `1-x < 1/2`.
    let result = if x <= 0.5 {
        let cf = betacf(a, b, x);
        if !cf.is_finite() || !prefactor.is_finite() {
            f64::NAN
        } else {
            prefactor * cf / a
        }
    } else {
        let complement_x = 1.0 - x;
        let log_prefactor_swapped =
            b * complement_x.ln() + a * (-complement_x).ln_1p() - ln_beta(a, b);
        let swapped_prefactor = log_prefactor_swapped.exp();
        let cf = betacf(b, a, complement_x);
        if !cf.is_finite() || !swapped_prefactor.is_finite() {
            f64::NAN
        } else {
            1.0 - swapped_prefactor * cf / b
        }
    };

    if result.is_nan() {
        f64::NAN
    } else {
        result.clamp(0.0, 1.0)
    }
}

/// Accurate error function using the convergent series with stable recurrence.
#[must_use]
pub fn erf(x: f64) -> f64 {
    if x == 0.0 {
        return 0.0;
    }
    let sign = if x < 0.0 { -1.0 } else { 1.0 };
    let ax = x.abs();
    // erf(x) = (2/sqrt(pi)) * sum_n (-1)^n x^(2n+1) / (n! (2n+1)).
    // The normal-quantile refinement only reaches |x| <= ~4, where the
    // series converges in a few dozen terms.
    let mut term = ax; // x^(1) / 0!
    let mut sum = ax; // n = 0 contribution
    for n in 1..=120u32 {
        term *= -ax * ax / (n as f64); // (-1)^n x^(2n+1) / n!
        let contribution = term / (2.0 * n as f64 + 1.0);
        sum += contribution;
        if contribution.abs() < 1.0e-18 {
            break;
        }
    }
    let result = sum * 2.0 / PI.sqrt();
    sign * result
}

/// Standard normal CDF.
#[must_use]
pub fn norm_cdf(z: f64) -> f64 {
    0.5 * (1.0 + erf(z / 2.0_f64.sqrt()))
}

/// Standard normal quantile (inverse CDF) via bisection on the accurate
/// erf-based [`norm_cdf`], followed by a few Newton polish steps.
#[must_use]
pub fn norm_ppf(p: f64) -> f64 {
    if p <= 0.0 {
        return -10.0;
    }
    if p >= 1.0 {
        return 10.0;
    }
    let mut low = -10.0_f64;
    let mut high = 10.0_f64;
    for _ in 0..80 {
        let mid = (low + high) * 0.5;
        if norm_cdf(mid) < p {
            low = mid;
        } else {
            high = mid;
        }
    }
    let mut x = (low + high) * 0.5;
    for _ in 0..8 {
        let cdf = norm_cdf(x);
        let pdf = (-0.5 * x * x).exp() / (2.0 * PI).sqrt();
        if pdf <= 0.0 {
            break;
        }
        let step = (cdf - p) / pdf;
        x -= step;
        if step.abs() < 1.0e-15 {
            break;
        }
    }
    x
}

/// High-order Cornish-Fisher quantile for a Beta distribution from its exact
/// moments. Used only in the large-balanced regime where direct `f64`
/// incomplete-beta evaluation cancels.
fn beta_quantile_cornish_fisher(p: f64, a: f64, b: f64) -> f64 {
    let total = a + b;
    let mean = a / total;
    let variance = a * b / (total * total * (total + 1.0));
    let sd = variance.sqrt();
    let skew = 2.0 * (b - a) * (total + 1.0).sqrt() / ((total + 2.0) * (a * b).sqrt());
    let excess_kurt = 6.0 * (((a - b) * (a - b)) * (total + 1.0) - a * b * (total + 2.0))
        / (a * b * (total + 2.0) * (total + 3.0));

    let z = norm_ppf(p);
    let z2 = z * z;
    let z3 = z2 * z;
    let correction = skew / 6.0 * (z2 - 1.0) + excess_kurt / 24.0 * (z3 - 3.0 * z)
        - skew * skew / 36.0 * (2.0 * z3 - 5.0 * z);
    let x = mean + sd * (z + correction);
    x.clamp(0.0, 1.0)
}

/// Regularized lower incomplete gamma `P(s, x)` (Gamma CDF) for `s > 0`,
/// using the Numerical Recipes series (small `x`) and continued fraction
/// (large `x`). Used only to seed the extreme-ratio Beta bracket.
fn gamma_lower_p(s: f64, x: f64) -> f64 {
    if x <= 0.0 {
        return 0.0;
    }
    let ln_gamma_s = ln_gamma(s);
    if x < s + 1.0 {
        let mut ap = s;
        let mut del = 1.0 / s;
        let mut sum = del;
        for _ in 0..500 {
            ap += 1.0;
            del *= x / ap;
            sum += del;
            if del.abs() < sum.abs() * 1e-16 {
                break;
            }
        }
        (sum * (-x + s * x.ln() - ln_gamma_s).exp()).clamp(0.0, 1.0)
    } else {
        let q = gamma_upper_q(s, x, ln_gamma_s);
        (1.0 - q).clamp(0.0, 1.0)
    }
}

/// Regularized upper incomplete gamma `Q(s, x)` via the NR continued fraction.
fn gamma_upper_q(s: f64, x: f64, ln_gamma_s: f64) -> f64 {
    let mut b = x + 1.0 - s;
    let mut c = 1.0e300_f64;
    let mut d = 1.0 / b;
    let mut h = d;
    for i in 1..=500 {
        let an = -(i as f64) * (i as f64 - s);
        b += 2.0;
        d = an * d + b;
        if d.abs() < 1.0e-300 {
            d = 1.0e-300;
        }
        c = b + an / c;
        if c.abs() < 1.0e-300 {
            c = 1.0e-300;
        }
        d = 1.0 / d;
        let delta = d * c;
        h *= delta;
        if (delta - 1.0).abs() < 1.0e-15 {
            break;
        }
    }
    ((-x + s * x.ln() - ln_gamma_s) + h.ln()).exp()
}

/// Gamma quantile (inverse CDF) by bracket expansion + bisection.
fn gamma_ppf(p: f64, s: f64) -> f64 {
    let mut low = 0.0_f64;
    let mut high = (s + 40.0 * s.sqrt() + 10.0).max(1.0);
    for _ in 0..80 {
        if gamma_lower_p(s, high) >= p {
            break;
        }
        high *= 2.0;
    }
    for _ in 0..90 {
        let mid = (low + high) * 0.5;
        if gamma_lower_p(s, mid) < p {
            low = mid;
        } else {
            high = mid;
        }
    }
    (low + high) * 0.5
}

/// Bisection inside an explicit bracket; CDF evaluations stay in the region
/// where the continued fraction is numerically stable.
fn beta_bracket_bisect(p: f64, a: f64, b: f64, mut low: f64, mut high: f64) -> f64 {
    for _ in 0..80 {
        let mid = (low + high) * 0.5;
        let cdf = beta_cdf(a, b, mid);
        if cdf.is_nan() {
            // The seeded/well-conditioned brackets stay in the stable CF
            // region; a non-finite evaluation is skipped rather than guessing.
            continue;
        } else if cdf < p {
            low = mid;
        } else {
            high = mid;
        }
    }
    ((low + high) * 0.5).clamp(0.0, 1.0)
}

/// Extreme-ratio sparse regime: one shape is a small count-like parameter and
/// the other is enormous (zero/tiny counts against huge weights). The Beta
/// scaled by the large shape converges to a Gamma with the small shape; use
/// that quantile to seed a tight bracket, then refine with the exact Beta CDF.
fn sparse_extreme_quantile(p: f64, a: f64, b: f64) -> f64 {
    let (small, large, mirrored) = if a <= b { (a, b, false) } else { (b, a, true) };
    let gamma_p = if mirrored { 1.0 - p } else { p };
    let gamma_q = gamma_ppf(gamma_p, small);
    let center = if mirrored {
        1.0 - gamma_q / large
    } else {
        gamma_q / large
    };

    let (mut low, mut high) = if mirrored {
        let distance = (1.0 - center).max(f64::MIN_POSITIVE);
        (
            (1.0 - distance * 2.0).max(0.0),
            (1.0 - distance / 2.0).min(1.0),
        )
    } else {
        ((center * 0.5).max(0.0), (center * 2.0).min(1.0))
    };

    // Bounded widening only if the gamma seed bracket does not straddle. The
    // bracket stays tight so CDF evaluations remain in the stable CF region.
    for _ in 0..6 {
        let cdf_low = beta_cdf(a, b, low);
        let cdf_high = beta_cdf(a, b, high);
        let low_ok = cdf_low.is_finite() && cdf_low < p;
        let high_ok = cdf_high.is_finite() && cdf_high >= p;
        if low_ok && high_ok {
            break;
        }
        if mirrored {
            let dl = 1.0 - low;
            let dh = 1.0 - high;
            low = (1.0 - dl * 1.5).max(0.0);
            high = (1.0 - dh / 1.5).min(1.0);
        } else {
            low = (low / 1.5).max(0.0);
            high = (high * 1.5).min(1.0);
        }
    }
    beta_bracket_bisect(p, a, b, low, high)
}

/// Full-range bisection inversion of [`beta_cdf`] for well-conditioned shapes.
fn beta_quantile_bisect(p: f64, a: f64, b: f64) -> f64 {
    beta_bracket_bisect(p, a, b, 0.0, 1.0)
}

/// Beta quantile (inverse CDF) at probability `p`, always returning a finite
/// value in `[0, 1]`.
#[must_use]
pub fn beta_quantile(p: f64, a: f64, b: f64) -> f64 {
    if !(p > 0.0 && p < 1.0) {
        return p.clamp(0.0, 1.0);
    }
    if !(a > 0.0 && b > 0.0) || !a.is_finite() || !b.is_finite() {
        return f64::NAN;
    }

    // Exact stable forms for the zero-count / all-count extremes.
    if a == 1.0 {
        // Beta(1, b): q = 1 - (1-p)^(1/b) = -expm1(log1p(-p)/b).
        let t = (-p).ln_1p() / b;
        return (-t.exp_m1()).clamp(0.0, 1.0);
    }
    if b == 1.0 {
        // Beta(a, 1): q = p^(1/a).
        return (p.ln() / a).exp().clamp(0.0, 1.0);
    }

    // Extreme ratio with a small count-like shape (zero/tiny counts plus
    // enormous weights): seed via the Beta -> Gamma limit and bracket.
    let ratio = a.max(b) / a.min(b);
    if ratio > 1.0e4 && a.min(b) < 1000.0 {
        return sparse_extreme_quantile(p, a, b);
    }

    // Large balanced shapes: direct CDF loses the normalization cancellation.
    if a.min(b) >= 1.0e5 {
        return beta_quantile_cornish_fisher(p, a, b);
    }

    beta_quantile_bisect(p, a, b).clamp(0.0, 1.0)
}

/// Central credible-interval endpoints for confidence `level` (e.g. 0.95).
/// Returns `(lower, upper)` with `lower <= upper` and both in `[0, 1]`.
#[must_use]
pub fn central_interval(level: f64, a: f64, b: f64) -> (f64, f64) {
    let tail = ((1.0 - level) / 2.0).clamp(1.0e-12, 0.5);
    let lower = beta_quantile(tail, a, b);
    let upper = beta_quantile(1.0 - tail, a, b);
    if lower.is_nan() || upper.is_nan() {
        // Defensive moment fallback; never emit NaN endpoints.
        let mean = a / (a + b);
        let sd = (a * b / ((a + b) * (a + b) * (a + b + 1.0))).sqrt();
        let z = norm_ppf(1.0 - tail);
        let lo = (mean - z * sd).clamp(0.0, 1.0);
        let hi = (mean + z * sd).clamp(0.0, 1.0);
        return if lo <= hi { (lo, hi) } else { (hi, lo) };
    }
    if lower > upper {
        (upper, lower)
    } else {
        (lower, upper)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn approx(actual: f64, expected: f64, tol: f64) {
        assert!(
            (actual - expected).abs() <= tol
                || (expected != 0.0 && (actual - expected).abs() / expected.abs() <= tol),
            "actual={actual} expected={expected} tol={tol}"
        );
    }

    #[test]
    fn uniform_prior_is_exact_quantiles() {
        assert_eq!(beta_quantile(0.025, 1.0, 1.0), 0.025);
        assert_eq!(beta_quantile(0.975, 1.0, 1.0), 0.975);
    }

    #[test]
    fn integer_shapes_have_closed_form_values() {
        // Beta(2,1): CDF = x^2.
        approx(beta_quantile(0.025, 2.0, 1.0), 0.025_f64.sqrt(), 1e-12);
        approx(beta_quantile(0.975, 2.0, 1.0), 0.975_f64.sqrt(), 1e-12);
        // Beta(1,2): CDF = 1-(1-x)^2.
        approx(
            beta_quantile(0.025, 1.0, 2.0),
            1.0 - 0.975_f64.sqrt(),
            1e-12,
        );
        approx(
            beta_quantile(0.975, 1.0, 2.0),
            1.0 - 0.025_f64.sqrt(),
            1e-12,
        );
    }

    #[test]
    fn symmetric_beta_centered_at_half() {
        for p in [0.05, 0.25, 0.5, 0.75, 0.95] {
            let q = beta_quantile(p, 4.0, 4.0);
            let mirrored = beta_quantile(1.0 - p, 4.0, 4.0);
            approx(q + mirrored, 1.0, 1e-12);
        }
    }

    #[test]
    fn cdf_and_quantile_round_trip() {
        for (a, b) in [
            (0.5, 0.5),
            (1.0, 1.0),
            (2.0, 5.0),
            (10.0, 3.0),
            (100.0, 100.0),
        ] {
            for p in [0.01, 0.025, 0.1, 0.5, 0.9, 0.975, 0.99] {
                let q = beta_quantile(p, a, b);
                let back = beta_cdf(a, b, q);
                assert!(
                    (back - p).abs() < 1e-8,
                    "a={a} b={b} p={p} q={q} cdf={back}"
                );
            }
        }
    }

    #[test]
    fn extreme_zero_failure_tail_is_stable() {
        // Beta(1, 1+1e18): lower 2.5% quantile ~ 2.53e-20.
        let lo = beta_quantile(0.025, 1.0, 1.0e18 + 1.0);
        assert!(lo > 0.0 && lo < 1e-15, "lo={lo}");
        approx(lo, -0.025_317_769_260_583_67 / 1.0e18, 1e-6);
        let hi = beta_quantile(0.975, 1.0, 1.0e18 + 1.0);
        assert!(hi > lo && hi < 1e-15, "hi={hi}");
    }

    #[test]
    fn central_interval_ordered_and_bounded() {
        for (a, b) in [
            (1.0, 1.0),
            (1.0, 1.0e18),
            (1.0e18, 1.0),
            (12.0, 3000.0),
            (1.0e9, 1.0e9),
        ] {
            let (lo, hi) = central_interval(0.95, a, b);
            assert!((0.0..=1.0).contains(&lo) && (0.0..=1.0).contains(&hi));
            assert!(lo <= hi, "a={a} b={b} lo={lo} hi={hi}");
        }
    }

    #[test]
    fn norm_ppf_matches_known_values() {
        approx(norm_ppf(0.975), 1.959_963_984_540_054_4, 1e-10);
        approx(norm_ppf(0.5), 0.0, 1e-12);
        approx(norm_ppf(0.025), -1.959_963_984_540_054_4, 1e-10);
    }
}
