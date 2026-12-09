use rectsum2d::benchmark::Rng;
use rectsum2d::core::{PrefixTable, Rect};
use rectsum2d::reference::naive_rect_sum;

#[test]
fn canonical_semantics_and_examples() {
    let data = vec![1_i64, 2, 3, 4, 5, 6];
    let table = PrefixTable::build_i64(&data, 2, 3).unwrap();

    assert_eq!(table.query_one_i128(Rect::new(0, 0, 2, 3)).unwrap(), 21);
    assert_eq!(table.query_one_i128(Rect::new(2, 3, 0, 0)).unwrap(), 21);
    assert_eq!(table.query_one_i128(Rect::new(1, 2, 2, 3)).unwrap(), 6);
    assert_eq!(table.query_one_i128(Rect::new(0, 0, 0, 3)).unwrap(), 0);
    assert_eq!(table.query_one_i128(Rect::new(1, 1, 1, 1)).unwrap(), 0);
    assert!(table
        .query_one_i128(Rect::new(0, 0, 3, 3))
        .is_err());
}

#[test]
fn overflow_widens_to_i128() {
    let data = vec![i64::MAX, i64::MAX, i64::MIN, i64::MIN];
    let table = PrefixTable::build_i64(&data, 2, 2).unwrap();
    assert_eq!(table.accumulator_width(), 16);
    assert_eq!(
        table
            .query_one_i128(Rect::new(0, 0, 1, 2))
            .unwrap(),
        2 * i64::MAX as i128
    );
    assert_eq!(
        table
            .query_one_i128(Rect::new(1, 0, 2, 2))
            .unwrap(),
        2 * i64::MIN as i128
    );
    let mut narrow = [0_i64; 1];
    assert!(table
        .query_batch_i64(&[Rect::new(0, 0, 1, 2)], &mut narrow)
        .is_err());
}

#[test]
fn randomized_odd_shapes_and_batch_order() {
    let mut rng = Rng::new(0x0d13_2026_1210);
    for (rows, cols) in [
        (1_u32, 1_u32),
        (1, 33),
        (33, 1),
        (33, 17),
        (65, 129),
        (1001, 1003),
    ] {
        let data: Vec<i64> = (0..rows as usize * cols as usize)
            .map(|_| rng.signed_small())
            .collect();
        let checksum_before: i128 = data.iter().map(|value| *value as i128).sum();
        let table = PrefixTable::build_i64(&data, rows, cols).unwrap();
        let mut rects = Vec::new();
        for _ in 0..257 {
            rects.push(Rect::new(
                rng.bounded(rows + 1) as i32,
                rng.bounded(cols + 1) as i32,
                rng.bounded(rows + 1) as i32,
                rng.bounded(cols + 1) as i32,
            ));
        }
        rects.push(Rect::new(0, 0, rows as i32, cols as i32));
        let mut exact = vec![0_i128; rects.len()];
        table.query_batch_i128(&rects, &mut exact).unwrap();
        for (rect, actual) in rects.iter().zip(exact) {
            let expected = naive_rect_sum(&data, cols, *rect);
            assert_eq!(actual, expected, "shape {rows}x{cols} rect {rect:?}");
        }
        let checksum_after: i128 = data.iter().map(|value| *value as i128).sum();
        assert_eq!(checksum_before, checksum_after);
    }
}

#[test]
fn duplicate_queries_are_stable_and_ordered() {
    let data: Vec<i64> = (0..64).map(|index| (index as i64 * 37) - 1000).collect();
    let table = PrefixTable::build_i64(&data, 8, 8).unwrap();
    let rects = vec![
        Rect::new(0, 0, 8, 8),
        Rect::new(2, 3, 7, 6),
        Rect::new(7, 6, 2, 3),
        Rect::new(2, 3, 7, 6),
        Rect::new(0, 0, 1, 1),
    ];
    let mut output = vec![0_i128; rects.len()];
    table.query_batch_i128(&rects, &mut output).unwrap();
    for (rect, value) in rects.iter().zip(&output) {
        assert_eq!(*value, naive_rect_sum(&data, 8, *rect));
    }
    assert_eq!(output[1], output[3]);
}

#[test]
fn parallel_batch_preserves_order_and_exact_values() {
    let mut rng = Rng::new(0x0a11_0132);
    let rows = 129_u32;
    let cols = 131_u32;
    let data: Vec<i64> = (0..rows as usize * cols as usize)
        .map(|_| rng.signed_small())
        .collect();
    let table = PrefixTable::build_i64(&data, rows, cols).unwrap();
    let count = 200_000_usize;
    let rects: Vec<Rect> = (0..count)
        .map(|_| {
            Rect::new(
                rng.bounded(rows + 1) as i32,
                rng.bounded(cols + 1) as i32,
                rng.bounded(rows + 1) as i32,
                rng.bounded(cols + 1) as i32,
            )
            .canonical_half_open()
        })
        .collect();
    let mut narrow = vec![0_i64; count];
    table
        .query_batch_i64_parallel(&rects, &mut narrow)
        .unwrap();
    let mut wide = vec![0_i128; count];
    table.query_batch_i128(&rects, &mut wide).unwrap();
    for (index, (narrow_value, wide_value)) in narrow.iter().zip(wide).enumerate() {
        assert_eq!(*narrow_value as i128, wide_value, "parallel mismatch at {index}");
    }
    for index in (0..count).step_by(997) {
        assert_eq!(
            narrow[index] as i128,
            naive_rect_sum(&data, cols, rects[index])
        );
    }
}
