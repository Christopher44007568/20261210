use contingency_merge_test::{evaluate, render_report, CategoryOrder, ContingencyTable};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut shard_a = ContingencyTable::new();
    shard_a.add_count("group_a", "rare", 1)?;
    shard_a.add_count("group_a", "common", 120)?;
    shard_a.declare_row("empty_group");

    let mut shard_b = ContingencyTable::new();
    shard_b.add_count("group_b", "rare", 4)?;
    shard_b.add_count("group_b", "common", 180)?;
    shard_b.declare_column("unused_category");

    let mut merged = ContingencyTable::new();
    merged.merge(&shard_a)?;
    merged.merge(&shard_b)?;

    let outcome = evaluate(&merged, 0.05)?;
    let report = render_report(&merged, &outcome, CategoryOrder::Lexicographic);
    println!("{report}");

    assert_eq!(merged.total(), 305);
    assert_eq!(merged.nonzero_cell_count(), 4);
    assert_eq!(outcome.status.as_str(), "ok");
    Ok(())
}
