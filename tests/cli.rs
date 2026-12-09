use std::process::Command;

fn unique_csv(name: &str, contents: &str) -> std::path::PathBuf {
    let path = std::env::temp_dir().join(format!(
        "rankcorr-{name}-{}-{}.csv",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::write(&path, contents).unwrap();
    path
}

#[test]
fn cli_merges_csv_shards_and_reports_constant_state() {
    let shard_a = unique_csv("a", "x,y\n1,2\n1,3\n2,3\n");
    let shard_b = unique_csv("b", "2,4\n3,4\nnull,9\n");
    let binary = env!("CARGO_BIN_EXE_rankcorr");
    let output = Command::new(binary)
        .arg(&shard_a)
        .arg(&shard_b)
        .output()
        .expect("run rankcorr CLI");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(stdout.contains("\"valid_count\": 5"), "stdout={stdout}");
    assert!(stdout.contains("\"missing_count\": 1"), "stdout={stdout}");
    assert!(stdout.contains("\"status\": \"ok\""), "stdout={stdout}");
    assert!(stdout.contains("\"rho_defined\": true"), "stdout={stdout}");

    let constant = unique_csv("constant", "1,7\n1,7\n1,7\n");
    let output = Command::new(binary)
        .arg(&constant)
        .output()
        .expect("run rankcorr constant CLI");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(
        stdout.contains("\"status\": \"constant_both\""),
        "stdout={stdout}"
    );
    assert!(stdout.contains("\"rho_defined\": false"), "stdout={stdout}");
    assert!(stdout.contains("\"rho\": 0"), "stdout={stdout}");

    let json = unique_csv("json", "[1,2]\n[2,3]\n[3,4]\n");
    let output = Command::new(binary)
        .arg(&json)
        .output()
        .expect("run rankcorr JSON CLI");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(stdout.contains("\"valid_count\": 3"), "stdout={stdout}");
    assert!(stdout.contains("\"status\": \"ok\""), "stdout={stdout}");

    let _ = std::fs::remove_file(shard_a);
    let _ = std::fs::remove_file(shard_b);
    let _ = std::fs::remove_file(constant);
    let _ = std::fs::remove_file(json);
}
