use std::fs;
use std::time::{SystemTime, UNIX_EPOCH};

use csr_transpose::generate::{adversarial_matrix, GeneratorConfig};
use csr_transpose::reference::{assert_same_csr, elementwise_dictionary_transpose};
use csr_transpose::wide::transpose_wide;
use csr_transpose::{
    transpose, transpose_batch, transpose_batch_parallel, transpose_with_options, CsrMatrix,
    TransposeOptions, ZeroPolicy,
};

#[derive(Clone, Debug)]
struct CheckReport {
    name: &'static str,
    passed: bool,
    detail: String,
}

fn record(name: &'static str, result: Result<(), String>) -> CheckReport {
    match result {
        Ok(()) => CheckReport {
            name,
            passed: true,
            detail: "passed".into(),
        },
        Err(detail) => CheckReport {
            name,
            passed: false,
            detail,
        },
    }
}

fn handcrafted() -> Result<(), String> {
    let input = CsrMatrix::new(
        3,
        4,
        vec![0_u64, 5, 5, 9],
        vec![2, 0, 2, 3, 0, 0, 2, 1, 2],
        vec![0.1, 0.2, 0.3, 0.0, -0.2, 1.0, 2.0, 0.0, 3.0],
    )
    .map_err(|error| error.to_string())?;

    let actual = transpose(&input).map_err(|error| error.to_string())?;
    let expected = elementwise_dictionary_transpose(&input, TransposeOptions::canonical());
    assert_same_csr(&actual, &expected);

    let options = TransposeOptions {
        zero_policy: ZeroPolicy::SkipInputOnly,
    };
    let actual_skip = transpose_with_options(&input, options).map_err(|error| error.to_string())?;
    let expected_skip = elementwise_dictionary_transpose(&input, options);
    assert_same_csr(&actual_skip, &expected_skip);
    Ok(())
}

fn wide_extreme() -> Result<(), String> {
    let input = adversarial_matrix();
    let actual =
        transpose_wide(&input, TransposeOptions::canonical()).map_err(|error| error.to_string())?;
    actual.validate().map_err(|error| error.to_string())?;
    if !actual.active_rows.contains(&(u64::MAX - 1)) {
        return Err("u64::MAX-1 active column missing".into());
    }
    if actual.to_dense().is_ok() {
        return Err("u64-wide matrix should not expand to dense CSR".into());
    }
    Ok(())
}

fn randomized() -> Result<(), String> {
    for seed in 0..32_u64 {
        let config = GeneratorConfig {
            nnz: 300 + (seed as usize * 41) % 700,
            rows: 20 + seed % 25,
            cols: 25 + seed % 35,
            unique_coords: 220,
            zero_every: 17,
            seed: 0xabcdef0123456789 ^ seed,
        };
        let input = config.build().map_err(|error| error.to_string())?;
        for policy in [
            ZeroPolicy::Canonical,
            ZeroPolicy::SkipInputOnly,
            ZeroPolicy::Preserve,
        ] {
            let options = TransposeOptions {
                zero_policy: policy,
            };
            let actual =
                transpose_with_options(&input, options).map_err(|error| error.to_string())?;
            let expected = elementwise_dictionary_transpose(&input, options);
            assert_same_csr(&actual, &expected);
        }
        let once = transpose(&input).map_err(|error| error.to_string())?;
        let twice = transpose(&once).map_err(|error| error.to_string())?;
        let thrice = transpose(&twice).map_err(|error| error.to_string())?;
        assert_same_csr(&once, &thrice);
    }
    Ok(())
}

fn batch() -> Result<(), String> {
    let matrices = vec![
        CsrMatrix::empty(4, 6).map_err(|error| error.to_string())?,
        GeneratorConfig::default()
            .clone()
            .with_nnz(256)
            .build()
            .map_err(|error| error.to_string())?,
    ];
    let sequential = transpose_batch(&matrices).map_err(|error| error.to_string())?;
    let parallel = transpose_batch_parallel(&matrices).map_err(|error| error.to_string())?;
    if parallel != sequential || sequential.len() != matrices.len() {
        return Err("batch order/result mismatch".into());
    }
    if transpose_batch(&[]).is_ok() {
        return Err("empty batch should fail".into());
    }
    Ok(())
}

trait GeneratorExt {
    fn with_nnz(self, nnz: usize) -> Self;
}

impl GeneratorExt for GeneratorConfig {
    fn with_nnz(mut self, nnz: usize) -> Self {
        self.nnz = nnz;
        self.unique_coords = nnz * 2 / 3;
        self
    }
}

fn main() {
    let checks = [
        record("handcrafted", handcrafted()),
        record("wide_u64_column", wide_extreme()),
        record("random_differential_32_seeds", randomized()),
        record("batch_order", batch()),
    ];
    let passed = checks.iter().all(|check| check.passed);
    let timestamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0);

    let check_json = checks
        .iter()
        .map(|check| {
            format!(
                "{{\"name\":\"{}\",\"passed\":{},\"detail\":\"{}\"}}",
                check.name,
                check.passed,
                check.detail.replace('"', "\\\"")
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    let report = format!(
        "{{\"schema\":\"csr-transpose-acceptance/v1\",\"generated_at_unix\":{timestamp},\"passed\":{passed},\"checks\":[{check_json}]}}\n"
    );

    if let Err(error) = fs::create_dir_all("artifacts") {
        eprintln!("failed to create artifacts directory: {error}");
        std::process::exit(1);
    }
    if let Err(error) = fs::write("artifacts/acceptance.json", &report) {
        eprintln!("failed to write acceptance report: {error}");
        std::process::exit(1);
    }
    println!("{report}");
    if !passed {
        eprintln!("ACCEPTANCE_FAILED");
        std::process::exit(1);
    }
    println!("ACCEPTANCE_OK");
}
