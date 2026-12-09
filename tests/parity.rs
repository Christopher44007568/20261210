use contingency_merge_test::{
    chi2_survival, evaluate, CategoryOrder, ContingencyTable, TestStatus,
};

fn assert_close(actual: f64, expected: f64, tolerance: f64) {
    assert!(
        (actual - expected).abs() <= tolerance,
        "actual={actual} expected={expected} diff={}",
        (actual - expected).abs()
    );
}

fn known_table() -> ContingencyTable {
    let mut table = ContingencyTable::new();
    table.add_count("r1", "c1", 10).unwrap();
    table.add_count("r1", "c2", 20).unwrap();
    table.add_count("r2", "c1", 30).unwrap();
    table.add_count("r2", "c2", 40).unwrap();
    table
}

#[test]
fn exact_counts_and_margins_are_preserved() {
    let mut table = ContingencyTable::new();
    table.declare_row("empty_row");
    table.declare_column("empty_col");
    table.add("a", "x").unwrap();
    table.add("a", "x").unwrap();
    table.add_count("a", "y", 7).unwrap();
    table.add_count("b", "x", 3).unwrap();

    assert_eq!(table.total(), 12);
    assert_eq!(table.count("a", "x"), 2);
    assert_eq!(table.count("a", "y"), 7);
    assert_eq!(table.count("b", "x"), 3);
    assert_eq!(table.count("b", "y"), 0);
    assert_eq!(table.row_margin("a"), Some(9));
    assert_eq!(table.row_margin("b"), Some(3));
    assert_eq!(table.row_margin("empty_row"), Some(0));
    assert_eq!(table.column_margin("x"), Some(5));
    assert_eq!(table.column_margin("y"), Some(7));
    assert_eq!(table.column_margin("empty_col"), Some(0));
    assert_eq!(table.nonzero_cell_count(), 3);
    assert_eq!(table.full_cell_count(), Some(9));

    let rows = table.canonical_row_margins(CategoryOrder::Lexicographic);
    assert_eq!(
        rows,
        vec![
            ("a".to_owned(), 9),
            ("b".to_owned(), 3),
            ("empty_row".to_owned(), 0)
        ]
    );
    let columns = table.canonical_column_margins(CategoryOrder::Lexicographic);
    assert_eq!(
        columns,
        vec![
            ("empty_col".to_owned(), 0),
            ("x".to_owned(), 5),
            ("y".to_owned(), 7)
        ]
    );
}

#[test]
fn known_pearson_value_and_tail_match_high_precision_reference() {
    let table = known_table();
    let outcome = evaluate(&table, 0.05).unwrap();
    assert_eq!(outcome.status, TestStatus::Ok);
    assert_eq!(outcome.df, 1);
    assert_close(outcome.statistic, 0.793_650_793_650_793_6, 1e-14);
    assert_close(outcome.p_value, 0.372_998_483_613_487_14, 1e-12);
    assert_close(
        outcome.critical_value.unwrap(),
        3.841_458_820_694_124,
        1e-10,
    );
    assert!(!outcome.reject);
    assert_eq!(outcome.conclusion, "do_not_reject_independence");

    let sparse = {
        let mut table = ContingencyTable::new();
        table.add_count("a", "x", 1).unwrap();
        table.add_count("b", "y", 1).unwrap();
        table
    };
    let sparse_outcome = evaluate(&sparse, 0.05).unwrap();
    assert_close(sparse_outcome.statistic, 2.0, 1e-14);
    assert_close(sparse_outcome.p_value, 0.157_299_207_050_284_88, 1e-12);
    assert!(sparse_outcome.yates_2x2.is_some());
}

#[test]
fn gamma_tail_matches_erfc_known_values() {
    assert_close(chi2_survival(2.0, 1), 0.157_299_207_050_284_88, 1e-14);
    assert_close(chi2_survival(10.0, 1), 0.001_565_402_258_002_548, 1e-14);
    assert_close(chi2_survival(5.991, 2), 0.050_011_615_026_579_095, 1e-12);
    assert_eq!(chi2_survival(0.0, 10), 1.0);
    assert_eq!(chi2_survival(1.0, 0), 1.0);
}

#[test]
fn shard_merge_is_order_independent_and_associative() {
    let shard_one = {
        let mut table = ContingencyTable::new();
        table.add_count("r1", "c1", 10).unwrap();
        table.add_count("r1", "c2", 20).unwrap();
        table.declare_row("empty_row");
        table
    };
    let shard_two = {
        let mut table = ContingencyTable::new();
        table.add_count("r2", "c1", 30).unwrap();
        table.add_count("r2", "c2", 40).unwrap();
        table.declare_column("empty_col");
        table
    };
    let empty_shard = ContingencyTable::new();

    let mut forward = ContingencyTable::new();
    forward.merge(&shard_one).unwrap();
    forward.merge(&empty_shard).unwrap();
    forward.merge(&shard_two).unwrap();

    let mut reversed = ContingencyTable::new();
    reversed.merge(&shard_two).unwrap();
    reversed.merge(&empty_shard).unwrap();
    reversed.merge(&shard_one).unwrap();

    let mut grouped = ContingencyTable::new();
    grouped
        .merge_many([&shard_two, &shard_one, &empty_shard])
        .unwrap();

    for table in [&forward, &reversed, &grouped] {
        assert_eq!(table.total(), 100);
        assert_eq!(table.row_margin("r1"), Some(30));
        assert_eq!(table.row_margin("r2"), Some(70));
        assert_eq!(table.column_margin("c1"), Some(40));
        assert_eq!(table.column_margin("c2"), Some(60));
        assert_eq!(table.row_margin("empty_row"), Some(0));
        assert_eq!(table.column_margin("empty_col"), Some(0));
        assert_eq!(table.nonzero_cell_count(), 4);
    }

    let forward_report = evaluate(&forward, 0.05).unwrap();
    let reversed_report = evaluate(&reversed, 0.05).unwrap();
    let grouped_report = evaluate(&grouped, 0.05).unwrap();
    assert_eq!(forward_report.statistic, reversed_report.statistic);
    assert_eq!(forward_report.p_value, reversed_report.p_value);
    assert_eq!(forward_report.statistic, grouped_report.statistic);
    assert_eq!(forward_report.p_value, grouped_report.p_value);
}

#[test]
fn degenerate_and_empty_tables_have_deterministic_status() {
    let empty = ContingencyTable::new();
    let outcome = evaluate(&empty, 0.05).unwrap();
    assert_eq!(outcome.status, TestStatus::Empty);
    assert_eq!(outcome.p_value, 1.0);
    assert_eq!(outcome.df, 0);
    assert!(!outcome.testable);

    let mut declared_empty = ContingencyTable::new();
    declared_empty.declare_row("ghost");
    declared_empty.declare_column("ghost_col");
    let outcome = evaluate(&declared_empty, 0.01).unwrap();
    assert_eq!(outcome.status, TestStatus::Empty);
    assert_eq!(outcome.empty_row_count, 1);
    assert_eq!(outcome.empty_column_count, 1);

    let mut single = ContingencyTable::new();
    single.add_count("only", "only_col", 42).unwrap();
    let outcome = evaluate(&single, 0.05).unwrap();
    assert_eq!(outcome.status, TestStatus::SingleCategory);
    assert_eq!(outcome.statistic, 0.0);
    assert_eq!(outcome.p_value, 1.0);

    let mut one_row = ContingencyTable::new();
    one_row.add_count("group", "a", 1).unwrap();
    one_row.add_count("group", "b", 2).unwrap();
    let outcome = evaluate(&one_row, 0.05).unwrap();
    assert_eq!(outcome.status, TestStatus::DegenerateDimension);

    let mut one_column = ContingencyTable::new();
    one_column.add_count("a", "category", 1).unwrap();
    one_column.add_count("b", "category", 2).unwrap();
    let outcome = evaluate(&one_column, 0.05).unwrap();
    assert_eq!(outcome.status, TestStatus::DegenerateDimension);
}

#[test]
fn sparse_update_memory_shape_does_not_allocate_cartesian_cells() {
    let mut table = ContingencyTable::with_capacity(128, 128, 4);
    for index in 0..101_u32 {
        table.declare_row(&format!("row-{index}"));
        table.declare_column(&format!("col-{index}"));
    }
    table.add_count("row-0", "col-0", 1).unwrap();
    table.add_count("row-99", "col-99", 1).unwrap();
    table.add_count("row-50", "col-25", 1).unwrap();
    assert_eq!(table.nonzero_cell_count(), 3);
    assert_eq!(table.full_cell_count(), Some(10201));
    assert_eq!(table.active_row_count(), 3);
    assert_eq!(table.active_column_count(), 3);
}
