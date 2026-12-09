use ordered_stream_merge::{MergeOptions, MultiWayMerger, Record, VecBlockSource};

fn main() {
    let sources = vec![
        VecBlockSource::new(vec![vec![
            Record::new(1_i64, "alice"),
            Record::new(2_i64, "bob"),
        ]]),
        VecBlockSource::new(vec![vec![Record::new(1_i64, "carol")]]),
    ];

    let merger = MultiWayMerger::new(sources, MergeOptions::default());
    for chunk in merger {
        for item in chunk {
            println!(
                "key={} source={} value={}",
                item.item.key, item.source, item.item.value
            );
        }
    }
}
