use bitbatch::Bitmap;

fn ratio(result: &Bitmap, inputs: &[&Bitmap]) -> f64 {
    let input_bytes: usize = inputs.iter().map(|bitmap| bitmap.memory_bytes()).sum();
    result.memory_bytes() as f64 / input_bytes as f64
}

fn assert_within_budget(result: &Bitmap, inputs: &[&Bitmap], label: &str) {
    let value = ratio(result, inputs);
    assert!(
        value <= 1.3,
        "{label}: result memory ratio {value:.3} exceeds 1.30"
    );
}

#[test]
fn dense_overlapping_blocks_result_stays_within_budget() {
    let left_ids: Vec<u64> = (0..1_000_000).collect();
    let right_ids: Vec<u64> = (500_000..1_500_000).collect();
    let left = Bitmap::from_ids(left_ids);
    let right = Bitmap::from_ids(right_ids);
    let inputs = [&left, &right];

    assert_within_budget(&left.union(&right), &inputs, "dense union");
    assert_within_budget(&left.intersection(&right), &inputs, "dense intersection");
    assert_within_budget(&left.difference(&right), &inputs, "dense difference");
}

#[test]
fn disjoint_dense_blocks_result_matches_input_storage() {
    let left_ids: Vec<u64> = (0..65_536).collect();
    let right_start = 100u64 << 16;
    let right_ids: Vec<u64> = (right_start..right_start + 65_536).collect();
    let left = Bitmap::from_ids(left_ids);
    let right = Bitmap::from_ids(right_ids);
    let inputs = [&left, &right];

    let union = left.union(&right);
    assert_eq!(union.chunk_count(), 2);
    assert_within_budget(&union, &inputs, "disjoint union");
    assert!(left.intersection(&right).is_empty());
    assert_eq!(left.difference(&right), left);
}

#[test]
fn sparse_full_range_high_ids_keep_chunk_overhead_bounded() {
    let left_ids: Vec<u64> = (0..128)
        .map(|index| u64::MAX - index as u64 * (1u64 << 40))
        .collect();
    let right_ids: Vec<u64> = (64..192)
        .map(|index| u64::MAX - index as u64 * (1u64 << 40) - 17)
        .collect();
    let left = Bitmap::from_ids(left_ids);
    let right = Bitmap::from_ids(right_ids);
    let inputs = [&left, &right];

    let union = left.union(&right);
    let intersection = left.intersection(&right);
    let difference = left.difference(&right);
    assert_within_budget(&union, &inputs, "sparse high union");
    assert_within_budget(&intersection, &inputs, "sparse high intersection");
    assert_within_budget(&difference, &inputs, "sparse high difference");

    let roundtrip = Bitmap::decode(&union.encode()).unwrap();
    assert_eq!(roundtrip, union);
    assert_within_budget(&roundtrip, &inputs, "sparse high roundtrip");
}

#[test]
fn many_dense_sets_batch_accumulator_stays_compact() {
    let sets: Vec<Bitmap> = (0..8)
        .map(|set| {
            let offset = (set as u64) * 1_000;
            Bitmap::from_ids((0..65_536u64).map(|id| id + offset))
        })
        .collect();
    let references: Vec<&Bitmap> = sets.iter().collect();
    let union = Bitmap::union_many(&references);
    let intersection = Bitmap::intersect_many(&references).unwrap();
    let inputs = references.clone();

    assert_within_budget(&union, &inputs, "many-set union");
    assert_within_budget(&intersection, &inputs, "many-set intersection");
    assert!(union.len() >= 65_536);
}
