use std::collections::HashSet;
use std::time::{SystemTime, UNIX_EPOCH};

use bitbatch::reference;
use bitbatch::Bitmap;

fn next_random(state: &mut u64) -> u64 {
    let mut value = *state;
    value ^= value << 13;
    value ^= value >> 7;
    value ^= value << 17;
    *state = value;
    value
}

fn sorted_unique(values: &[u64]) -> Vec<u64> {
    let mut result = values.to_vec();
    result.sort_unstable();
    result.dedup();
    result
}

fn assert_semantics(left: &[u64], right: &[u64]) {
    let left_bitmap = Bitmap::from_ids(left.iter().copied());
    let right_bitmap = Bitmap::from_ids(right.iter().copied());

    assert_eq!(left_bitmap.to_ids(), sorted_unique(left));
    assert_eq!(right_bitmap.to_ids(), sorted_unique(right));

    let intersection = left_bitmap.intersection(&right_bitmap);
    let union = left_bitmap.union(&right_bitmap);
    let difference = left_bitmap.difference(&right_bitmap);
    let symmetric = left_bitmap.symmetric_difference(&right_bitmap);

    assert_eq!(
        intersection.to_ids(),
        reference::intersection_ids(left, right)
    );
    assert_eq!(union.to_ids(), reference::union_ids(left, right));
    assert_eq!(difference.to_ids(), reference::difference_ids(left, right));

    let mut expected_symmetric = reference::union_ids(
        &reference::difference_ids(left, right),
        &reference::difference_ids(right, left),
    );
    expected_symmetric.sort_unstable();
    assert_eq!(symmetric.to_ids(), expected_symmetric);

    let left_hash: HashSet<u64> = left.iter().copied().collect();
    for id in left.iter().chain(right.iter()).take(4096) {
        assert_eq!(left_bitmap.contains(*id), left_hash.contains(id));
    }

    let mut query = sorted_unique(left);
    query.extend(right.iter().copied());
    query = sorted_unique(&query);
    let flags = left_bitmap.contains_many(&query);
    let sorted_flags = left_bitmap.contains_many_sorted(&query);
    assert_eq!(flags, sorted_flags);
    for (id, flag) in query.iter().zip(flags) {
        assert_eq!(flag, left_hash.contains(id));
    }

    let round_tripped_left = Bitmap::decode(&left_bitmap.encode()).unwrap();
    let round_tripped_right = Bitmap::decode(&right_bitmap.encode()).unwrap();
    assert_eq!(round_tripped_left, left_bitmap);
    assert_eq!(round_tripped_right, right_bitmap);
    assert_eq!(round_tripped_left.encode(), left_bitmap.encode());
    assert_eq!(round_tripped_right.encode(), right_bitmap.encode());

    for result in [&intersection, &union, &difference, &symmetric] {
        let encoded = result.encode();
        let decoded = Bitmap::decode(&encoded).expect("result round-trip must succeed");
        assert_eq!(&decoded, result);
        assert_eq!(decoded.to_ids(), result.to_ids());
    }

    let round_intersection = round_tripped_left.intersection(&round_tripped_right);
    let round_union = round_tripped_left.union(&round_tripped_right);
    let round_difference = round_tripped_left.difference(&round_tripped_right);
    assert_eq!(round_intersection, intersection);
    assert_eq!(round_union, union);
    assert_eq!(round_difference, difference);
}

#[test]
fn empty_sets_have_exact_semantics() {
    let empty = Bitmap::empty();
    assert_eq!(empty.len(), 0);
    assert!(!empty.contains(0));
    assert!(!empty.contains(u64::MAX));
    assert_eq!(empty.to_ids(), Vec::<u64>::new());
    assert_eq!(Bitmap::decode(&empty.encode()).unwrap(), empty);

    let other = Bitmap::from_ids([0, 1, 2, u64::MAX]);
    assert!(empty.intersection(&other).is_empty());
    assert_eq!(empty.union(&other), other);
    assert!(empty.difference(&other).is_empty());
    assert_eq!(other.difference(&empty), other);
    assert_eq!(other.intersection(&empty), empty);
}

#[test]
fn extreme_u64_boundaries_and_duplicates() {
    let left = [
        0,
        0,
        1,
        u16::MAX as u64,
        65_536,
        u32::MAX as u64,
        u32::MAX as u64 + 1,
        u64::MAX - 1,
        u64::MAX,
        u64::MAX,
    ];
    let right = [
        1,
        u16::MAX as u64,
        65_535,
        65_536,
        u32::MAX as u64,
        u32::MAX as u64 + 2,
        u64::MAX - 1,
        u64::MAX,
        u64::MAX - 1,
    ];
    assert_semantics(&left, &right);

    let bitmap = Bitmap::from_ids(left);
    let ids = bitmap.to_ids();
    assert_eq!(
        ids,
        vec![
            0,
            1,
            65_535,
            65_536,
            4_294_967_295,
            4_294_967_296,
            u64::MAX - 1,
            u64::MAX
        ]
    );
    for id in [
        0u64,
        65_535,
        65_536,
        u32::MAX as u64,
        u32::MAX as u64 + 1,
        u64::MAX - 1,
        u64::MAX,
    ] {
        assert!(bitmap.contains(id));
    }
    assert!(!bitmap.contains(65_537));
    assert!(!bitmap.contains(u32::MAX as u64 + 2));
}

#[test]
fn block_container_thresholds_are_exact() {
    let array_edge: Vec<u64> = (0..=4095).collect();
    let bits_edge: Vec<u64> = (4090..=8192).collect();
    assert_semantics(&array_edge, &bits_edge);

    let just_over_array: Vec<u64> = (0..=4096).collect();
    let array_other: Vec<u64> = (4096..=8191).collect();
    assert_semantics(&just_over_array, &array_other);

    let whole_block: Vec<u64> = (0..65_536).collect();
    let shifted: Vec<u64> = (65_536..131_072).collect();
    assert_semantics(&whole_block, &shifted);
}

#[test]
fn dense_multi_block_ranges_match_reference() {
    let left: Vec<u64> = (0..200_000).collect();
    let right: Vec<u64> = (100_000..300_000).collect();
    assert_semantics(&left, &right);
}

#[test]
fn seeded_random_dense_sparse_and_duplicate_workloads() {
    for seed in 0..32u64 {
        let mut state = 0x9e37_79b9_7f4a_7c15u64 ^ (seed.wrapping_mul(0x94d0_49bb_1333_111d));
        let domain = match seed % 4 {
            0 => 1_000_000u64,
            1 => 200_000u64,
            2 => 10_000u64,
            _ => u64::MAX,
        };
        let count = 120 + (next_random(&mut state) % 4_000) as usize;
        let mut left = Vec::with_capacity(count * 2);
        let mut right = Vec::with_capacity(count * 2);

        for _ in 0..count {
            let id = if domain == u64::MAX {
                next_random(&mut state)
            } else {
                next_random(&mut state) % domain
            };
            left.push(id);
            if next_random(&mut state) % 5 == 0 {
                left.push(id);
            }

            let id = if domain == u64::MAX {
                next_random(&mut state)
            } else {
                next_random(&mut state) % domain
            };
            right.push(id);
            if next_random(&mut state) % 7 == 0 {
                right.push(id);
            }
        }

        assert_semantics(&left, &right);
    }
}

#[test]
fn batch_many_operations_match_reference() {
    let raw: Vec<Vec<u64>> = (0..6)
        .map(|set| {
            let mut values = Vec::new();
            for id in 0..3000u64 {
                if (id.wrapping_mul(37) + set * 101) % 100 < 45 + set * 3 {
                    values.push(id);
                    if id % 17 == 0 {
                        values.push(id);
                    }
                }
            }
            values
        })
        .collect();

    let bitmaps: Vec<Bitmap> = raw
        .iter()
        .map(|ids| Bitmap::from_ids(ids.iter().copied()))
        .collect();
    let references: Vec<&Bitmap> = bitmaps.iter().collect();

    let union = Bitmap::union_many(&references);
    let mut expected_union: Vec<u64> = raw.iter().flatten().copied().collect();
    expected_union.sort_unstable();
    expected_union.dedup();
    assert_eq!(union.to_ids(), expected_union);

    let intersection = Bitmap::intersect_many(&references).expect("nonempty batch");
    let mut expected_intersection: HashSet<u64> = raw[0].iter().copied().collect();
    for ids in &raw[1..] {
        let other: HashSet<u64> = ids.iter().copied().collect();
        expected_intersection.retain(|id| other.contains(id));
    }
    let mut expected_intersection: Vec<u64> = expected_intersection.into_iter().collect();
    expected_intersection.sort_unstable();
    assert_eq!(intersection.to_ids(), expected_intersection);

    let mut all_subtracted = Vec::new();
    for ids in &raw[1..] {
        all_subtracted.extend_from_slice(ids);
    }
    let difference = Bitmap::difference_many(&bitmaps[0], &references[1..]);
    assert_eq!(
        difference.to_ids(),
        reference::difference_ids(&raw[0], &all_subtracted)
    );

    assert!(Bitmap::intersect_many(&[]).is_none());
    let empty_union = Bitmap::union_many(&[]);
    assert!(empty_union.is_empty());
    let empty_difference = Bitmap::difference_many(&bitmaps[0], &[]);
    assert_eq!(empty_difference, bitmaps[0]);
}

#[test]
fn sorted_constructor_rejects_unsorted_input() {
    assert!(Bitmap::from_sorted_unique_ids(&[1, 2, 2]).is_err());
    assert!(Bitmap::from_sorted_unique_ids(&[2, 1]).is_err());
    assert!(Bitmap::from_sorted_unique_ids(&[]).is_ok());
    assert!(Bitmap::from_sorted_unique_ids(&[0, 1, u64::MAX]).is_ok());
}

#[test]
fn file_round_trip_preserves_all_high_ids() {
    let bitmap = Bitmap::from_ids([0, 1, 65_535, 65_536, 4_294_967_295, u64::MAX]);
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let path = std::env::temp_dir().join(format!(
        "bitbatch-file-roundtrip-{}-{nanos}.bin",
        std::process::id()
    ));

    bitmap.save(&path).unwrap();
    let loaded = Bitmap::load(&path).unwrap();
    assert_eq!(loaded, bitmap);
    std::fs::remove_file(&path).unwrap();
}

#[test]
fn corrupted_or_truncated_serialization_is_rejected() {
    let bitmap = Bitmap::from_ids([0, 1, 65_535, 65_536, u64::MAX]);
    let bytes = bitmap.encode();
    assert!(Bitmap::decode(&[]).is_err());

    for cut in 1..20 {
        let truncated = &bytes[..bytes.len().saturating_sub(cut)];
        assert!(
            Bitmap::decode(truncated).is_err(),
            "truncation by {cut} bytes was accepted"
        );
    }

    let mut flipped_payload = bytes.clone();
    flipped_payload[10] ^= 0xff;
    assert!(Bitmap::decode(&flipped_payload).is_err());

    let mut flipped_checksum = bytes.clone();
    let last = flipped_checksum.len() - 1;
    flipped_checksum[last] ^= 0x01;
    assert!(Bitmap::decode(&flipped_checksum).is_err());

    let mut bad_magic = bytes.clone();
    bad_magic[0] ^= 0x01;
    assert!(Bitmap::decode(&bad_magic).is_err());
}
