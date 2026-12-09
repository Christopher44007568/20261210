//! Deterministic JSON serialization for [`crate::estimator::Report`].

use std::fmt::Write as _;

use crate::estimator::Report;

/// Format an `f64` as a JSON number using Rust's shortest round-trip Display;
/// non-finite values become `null` (the estimator never produces them on the
/// supported input domain).
fn number(value: f64) -> String {
    if value.is_finite() {
        format!("{value}")
    } else {
        "null".to_string()
    }
}

fn uint(value: u64) -> String {
    value.to_string()
}

/// Serialize the report as pretty-printed, key-order-stable JSON. No
/// timestamps or random values are included so identical states produce
/// byte-identical reports.
#[must_use]
pub fn report_json(report: &Report) -> String {
    let mut out = String::with_capacity(1024);
    let _ = writeln!(out, "{{");
    let _ = writeln!(out, "  \"schema\": \"{}\",", report.schema);
    let _ = writeln!(out, "  \"model\": \"weighted-beta-binomial\",");
    let _ = writeln!(out, "  \"confidence\": {},", number(report.confidence));
    let _ = writeln!(
        out,
        "  \"tail_probability\": {},",
        number(report.tail_probability)
    );
    let _ = writeln!(out, "  \"prior\": {{");
    let _ = writeln!(out, "    \"alpha\": {},", number(report.prior_alpha));
    let _ = writeln!(out, "    \"beta\": {}", number(report.prior_beta));
    let _ = writeln!(out, "  }},");
    let _ = writeln!(out, "  \"counts\": {{");
    let _ = writeln!(out, "    \"records_seen\": {},", uint(report.records_seen));
    let _ = writeln!(
        out,
        "    \"invalid_records\": {},",
        uint(report.invalid_records)
    );
    let _ = writeln!(
        out,
        "    \"duplicate_records\": {},",
        uint(report.duplicate_records)
    );
    let _ = writeln!(
        out,
        "    \"unique_events\": {},",
        uint(report.unique_events)
    );
    let _ = writeln!(
        out,
        "    \"success_events\": {},",
        uint(report.success_events)
    );
    let _ = writeln!(
        out,
        "    \"failure_events\": {}",
        uint(report.failure_events)
    );
    let _ = writeln!(out, "  }},");
    let _ = writeln!(out, "  \"weighted_totals\": {{");
    let _ = writeln!(
        out,
        "    \"weighted_success\": {},",
        number(report.weighted_success)
    );
    let _ = writeln!(
        out,
        "    \"weighted_failure\": {}",
        number(report.weighted_failure)
    );
    let _ = writeln!(out, "  }},");
    let _ = writeln!(out, "  \"posterior\": {{");
    let _ = writeln!(out, "    \"alpha\": {},", number(report.alpha));
    let _ = writeln!(out, "    \"beta\": {},", number(report.beta));
    let _ = writeln!(out, "    \"mean\": {}", number(report.posterior_mean));
    let _ = writeln!(out, "  }},");
    let _ = writeln!(out, "  \"interval\": {{");
    let _ = writeln!(out, "    \"lower\": {},", number(report.lower));
    let _ = writeln!(out, "    \"upper\": {},", number(report.upper));
    let _ = writeln!(out, "    \"ordered\": {},", report.lower <= report.upper);
    let _ = writeln!(
        out,
        "    \"within_bounds\": {}",
        (0.0..=1.0).contains(&report.lower) && (0.0..=1.0).contains(&report.upper)
    );
    let _ = writeln!(out, "  }},");
    let _ = writeln!(out, "  \"state\": {{");
    let _ = writeln!(
        out,
        "    \"checksum_fnv1a64\": \"{:016x}\",",
        report.state_checksum
    );
    let _ = writeln!(
        out,
        "    \"dedup_capacity_slots\": {},",
        uint(report.dedup_capacity_slots as u64)
    );
    let _ = writeln!(
        out,
        "    \"snapshot_bytes\": {}",
        uint(report.snapshot_bytes as u64)
    );
    let _ = writeln!(out, "  }}");
    let _ = writeln!(out, "}}");
    out
}
