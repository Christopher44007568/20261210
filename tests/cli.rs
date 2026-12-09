use contingency_merge_test::json_lite::JsonValue;
use std::path::PathBuf;
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

fn binary() -> PathBuf {
    PathBuf::from(env!("CARGO_BIN_EXE_contingency-test"))
}

fn unique_dir(name: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let path = std::env::temp_dir().join(format!(
        "contingency-cli-{name}-{}-{nanos}",
        std::process::id()
    ));
    std::fs::create_dir_all(&path).unwrap();
    path
}

fn parse_stdout(output: &std::process::Output) -> JsonValue {
    let stdout = String::from_utf8(output.stdout.clone()).unwrap();
    contingency_merge_test::json_lite::parse(&stdout).unwrap()
}

fn number<'a>(value: &'a JsonValue, key: &str) -> &'a JsonValue {
    value.get(key).expect("missing JSON field")
}

#[test]
fn cli_merges_shards_and_preserves_empty_categories() {
    let directory = unique_dir("shards");
    let first = directory.join("first.csv");
    let second = directory.join("second.csv");
    let empty = directory.join("empty.csv");
    std::fs::write(&first, "row,column,count\nr1,c1,10\nr1,c2,20\n").unwrap();
    std::fs::write(&second, "r2,c1,30\nr2,c2,40\n").unwrap();
    std::fs::write(&empty, "").unwrap();

    let output = Command::new(binary())
        .args([
            "--declare-row",
            "empty_group",
            "--declare-column",
            "empty_category",
            &first.to_string_lossy(),
            &second.to_string_lossy(),
            &empty.to_string_lossy(),
        ])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "stderr={}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report = parse_stdout(&output);
    assert_eq!(number(&report, "status").as_str(), Some("ok"));
    assert_eq!(number(&report, "total").as_u128(), Some(100));
    assert_eq!(
        number(&report, "chi2")
            .as_str()
            .unwrap()
            .parse::<f64>()
            .unwrap(),
        0.793_650_793_650_793_6
    );
    assert_eq!(number(&report, "row_margins").as_array().unwrap().len(), 3);
    assert_eq!(
        number(&report, "column_margins").as_array().unwrap().len(),
        3
    );
    assert_eq!(
        number(&report, "empty_row_categories").as_array().unwrap()[0].as_str(),
        Some("empty_group")
    );
    assert_eq!(
        number(&report, "empty_column_categories")
            .as_array()
            .unwrap()[0]
            .as_str(),
        Some("empty_category")
    );
    assert_eq!(number(&report, "nonzero_cell_count").as_u128(), Some(4));
}

#[test]
fn cli_wide_format_and_stdin_edge_status() {
    let directory = unique_dir("wide");
    let wide = directory.join("wide.csv");
    std::fs::write(&wide, "group,rare,common\nempty,0,0\ng1,1,2\ng2,3,4\n").unwrap();
    let output = Command::new(binary())
        .args(["--format", "wide", &wide.to_string_lossy()])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "stderr={}",
        String::from_utf8_lossy(&output.stderr)
    );
    let report = parse_stdout(&output);
    assert_eq!(number(&report, "status").as_str(), Some("ok"));
    assert_eq!(
        number(&report, "row_categories").as_array().unwrap().len(),
        3
    );
    assert_eq!(
        number(&report, "column_categories")
            .as_array()
            .unwrap()
            .len(),
        2
    );
    assert_eq!(
        number(&report, "empty_row_categories")
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(number(&report, "total").as_u128(), Some(10));

    let output = Command::new(binary())
        .args(["--declare-row", "ghost"])
        .stdin(std::process::Stdio::null())
        .output()
        .unwrap();
    assert!(output.status.success());
    let report = parse_stdout(&output);
    assert_eq!(number(&report, "status").as_str(), Some("empty"));
    assert_eq!(number(&report, "p_value").as_str(), Some("1"));
}

#[test]
fn cli_rejects_bad_record_with_nonzero_status() {
    let directory = unique_dir("bad");
    let bad = directory.join("bad.csv");
    std::fs::write(&bad, "only-one-field\n").unwrap();
    let output = Command::new(binary()).arg(&bad).output().unwrap();
    assert!(!output.status.success());
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(stderr.contains("invalid input"), "stderr={stderr}");
}
