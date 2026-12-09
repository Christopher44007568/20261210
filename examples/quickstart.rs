use rank_correlation::{OrderedF64, RankSummary};

fn pair(x: f64, y: f64) -> (OrderedF64, OrderedF64) {
    (
        OrderedF64::new(x).expect("finite x"),
        OrderedF64::new(y).expect("finite y"),
    )
}

fn main() {
    let mut shard_a = RankSummary::<OrderedF64>::new();
    for (x, y) in [(1.0, 2.0), (1.0, 3.0), (2.0, 3.0)] {
        let (x, y) = pair(x, y);
        shard_a.update(x, y);
    }

    let mut shard_b = RankSummary::<OrderedF64>::new();
    for (x, y) in [(2.0, 4.0), (3.0, 4.0), (3.0, 5.0)] {
        let (x, y) = pair(x, y);
        shard_b.update(x, y);
    }
    shard_b.update_option(Some(OrderedF64::new(9.0).unwrap()), None);

    let mut merged = RankSummary::<OrderedF64>::new();
    merged.merge(shard_a);
    merged.merge(shard_b);

    let result = merged.result();
    println!("{}", result.to_json());
}
