use rank_correlation::{F64RankSummary, OrderedF64, RankStatus, RankSummary};

fn next_u64(state: &mut u64) -> u64 {
    let mut value = *state;
    value ^= value << 13;
    value ^= value >> 7;
    value ^= value << 17;
    *state = value;
    value
}

fn average_ranks(values: &[f64]) -> Vec<f64> {
    let n = values.len();
    let mut indices: Vec<usize> = (0..n).collect();
    indices.sort_by(|left, right| {
        values[*left]
            .partial_cmp(&values[*right])
            .unwrap_or(std::cmp::Ordering::Equal)
    });

    let mut ranks = vec![0.0_f64; n];
    let mut start = 0;
    while start < n {
        let mut end = start + 1;
        while end < n && values[indices[end]] == values[indices[start]] {
            end += 1;
        }
        let average_rank = (start + 1 + end) as f64 / 2.0;
        for index in &indices[start..end] {
            ranks[*index] = average_rank;
        }
        start = end;
    }
    ranks
}

#[derive(Debug)]
struct Reference {
    n: usize,
    rho: f64,
    tie_x: f64,
    tie_y: f64,
    ss_x: f64,
    ss_y: f64,
}

fn reference(rows: &[(f64, f64)]) -> Reference {
    let n = rows.len();
    let xs: Vec<f64> = rows.iter().map(|(x, _)| *x).collect();
    let ys: Vec<f64> = rows.iter().map(|(_, y)| *y).collect();
    let rx = average_ranks(&xs);
    let ry = average_ranks(&ys);

    let mean_x = rx.iter().sum::<f64>() / n as f64;
    let mean_y = ry.iter().sum::<f64>() / n as f64;
    let mut covariance = 0.0;
    let mut ss_x = 0.0;
    let mut ss_y = 0.0;
    for index in 0..n {
        let dx = rx[index] - mean_x;
        let dy = ry[index] - mean_y;
        covariance += dx * dy;
        ss_x += dx * dx;
        ss_y += dy * dy;
    }

    let tie_x = tie_correction(&xs);
    let tie_y = tie_correction(&ys);
    let rho = if ss_x > 0.0 && ss_y > 0.0 {
        covariance / (ss_x.sqrt() * ss_y.sqrt())
    } else {
        0.0
    };

    Reference {
        n,
        rho: rho.clamp(-1.0, 1.0),
        tie_x,
        tie_y,
        ss_x,
        ss_y,
    }
}

fn tie_correction(values: &[f64]) -> f64 {
    let mut sorted = values.to_vec();
    sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mut total = 0.0;
    let mut start = 0;
    while start < sorted.len() {
        let mut end = start + 1;
        while end < sorted.len() && sorted[end] == sorted[start] {
            end += 1;
        }
        let count = (end - start) as f64;
        total += (count * count * count - count) / 12.0;
        start = end;
    }
    total
}

fn add_f64_row(summary: &mut F64RankSummary, row: (f64, f64)) {
    summary.update(
        OrderedF64::new(row.0).expect("test x is finite and non-NaN"),
        OrderedF64::new(row.1).expect("test y is finite and non-NaN"),
    );
}

fn summary_from_rows(rows: &[(f64, f64)]) -> F64RankSummary {
    let mut summary = F64RankSummary::new();
    for row in rows {
        add_f64_row(&mut summary, *row);
    }
    summary
}

fn contiguous_shards(rows: &[(f64, f64)], seed: u64, max_size: usize) -> Vec<Vec<(f64, f64)>> {
    let mut state = seed;
    let mut shards = Vec::new();
    let mut start = 0;
    while start < rows.len() {
        let size = 1 + (next_u64(&mut state) as usize % max_size.min(rows.len() - start).max(1));
        let end = (start + size).min(rows.len());
        shards.push(rows[start..end].to_vec());
        start = end;
    }
    shards
}

fn round_robin_shards(rows: &[(f64, f64)], shard_count: usize) -> Vec<Vec<(f64, f64)>> {
    let mut shards = vec![Vec::new(); shard_count];
    for (index, row) in rows.iter().enumerate() {
        shards[index % shard_count].push(*row);
    }
    shards
}

fn merge_f64_shards(shards: &[Vec<(f64, f64)>], order: &[usize]) -> F64RankSummary {
    let mut merged = F64RankSummary::new();
    for &index in order {
        let mut shard = F64RankSummary::new();
        for row in &shards[index] {
            add_f64_row(&mut shard, *row);
        }
        merged.merge(shard);
    }
    merged
}

#[test]
fn known_tie_example_matches_exact_formula() {
    let rows = vec![(1.0, 1.0), (1.0, 2.0), (2.0, 2.0)];
    let result = summary_from_rows(&rows).result();
    assert_eq!(result.valid_count, 3);
    assert_eq!(result.status, RankStatus::Ok);
    assert!((result.rho - 0.5).abs() < 1e-12);
    assert_eq!(result.exact_cross_deviation, 3);
    assert_eq!(result.exact_rank2_ss_x, 6);
    assert_eq!(result.exact_rank2_ss_y, 6);
    assert!((result.tie_correction_x - 0.5).abs() < 1e-12);
    assert!((result.tie_correction_y - 0.5).abs() < 1e-12);
}

#[test]
fn perfect_monotonic_tie_patterns_are_exact_plus_and_minus_one() {
    let increasing = vec![
        (1.0, 10.0),
        (1.0, 10.0),
        (2.0, 20.0),
        (2.0, 20.0),
        (3.0, 30.0),
    ];
    let result = summary_from_rows(&increasing).result();
    assert_eq!(result.status, RankStatus::Ok);
    assert!((result.rho - 1.0).abs() < 1e-14);
    assert_eq!(result.exact_cross_deviation, result.exact_rank2_ss_x);
    assert_eq!(result.exact_rank2_ss_x, result.exact_rank2_ss_y);

    let decreasing = vec![
        (1.0, 30.0),
        (1.0, 30.0),
        (2.0, 20.0),
        (2.0, 20.0),
        (3.0, 10.0),
    ];
    let result = summary_from_rows(&decreasing).result();
    assert!((result.rho + 1.0).abs() < 1e-14);
    assert_eq!(result.exact_cross_deviation, -result.exact_rank2_ss_x);
}

#[test]
fn random_datasets_match_full_sort_reference_and_shard_merges() {
    for case in 0..48_u64 {
        let seed = 0x5144_0000 + case;
        let mut state = seed;
        let n = 1 + (next_u64(&mut state) as usize % 900);
        let mode = (case % 4) as usize;
        let mut rows = Vec::with_capacity(n);

        for index in 0..n {
            let random = next_u64(&mut state);
            let x = match mode {
                0 => (random % 13) as f64 - 6.0,
                1 => (random % 97) as f64 / 3.0,
                2 => index as f64 * 0.31 + (random % 7) as f64 * 0.125,
                _ => ((random % 5) as f64) * 100.0 + (random % 11) as f64,
            };
            let y = match mode {
                0 => (next_u64(&mut state) % 11) as f64 - 5.0,
                1 => (next_u64(&mut state) % 89) as f64 / 2.0,
                2 => index as f64 * 0.27 + (next_u64(&mut state) % 5) as f64 * 0.25,
                _ => ((next_u64(&mut state) % 7) as f64) * 10.0 + (random % 13) as f64,
            };
            rows.push((x, y));
        }

        let reference = reference(&rows);
        let full = summary_from_rows(&rows).result();
        assert_eq!(full.valid_count as usize, reference.n, "case {case} count");
        assert!(
            (full.rho - reference.rho).abs() < 1e-10,
            "case {case}: rho {} vs reference {} rows {rows:?}",
            full.rho,
            reference.rho
        );
        assert!(
            (full.tie_correction_x - reference.tie_x).abs() < 1e-8,
            "case {case}: tie x {} vs {}",
            full.tie_correction_x,
            reference.tie_x
        );
        assert!(
            (full.tie_correction_y - reference.tie_y).abs() < 1e-8,
            "case {case}: tie y {} vs {}",
            full.tie_correction_y,
            reference.tie_y
        );
        assert!(
            (full.centered_rank_ss_x - reference.ss_x).abs() < 1e-7,
            "case {case}: ss x {} vs {}",
            full.centered_rank_ss_x,
            reference.ss_x
        );
        assert!(
            (full.centered_rank_ss_y - reference.ss_y).abs() < 1e-7,
            "case {case}: ss y {} vs {}",
            full.centered_rank_ss_y,
            reference.ss_y
        );

        let contiguous = contiguous_shards(&rows, seed ^ 0x9e37, 37);
        let forward: Vec<usize> = (0..contiguous.len()).collect();
        let reversed: Vec<usize> = (0..contiguous.len()).rev().collect();
        let merged_forward = merge_f64_shards(&contiguous, &forward).result();
        let merged_reversed = merge_f64_shards(&contiguous, &reversed).result();
        assert_eq!(merged_forward, full, "case {case} contiguous forward");
        assert_eq!(merged_reversed, full, "case {case} contiguous reversed");

        let round_robin = round_robin_shards(&rows, 1 + (case as usize % 9));
        let order: Vec<usize> = (0..round_robin.len()).collect();
        let merged_round_robin = merge_f64_shards(&round_robin, &order).result();
        assert_eq!(merged_round_robin, full, "case {case} round robin");

        let singleton: Vec<Vec<(f64, f64)>> = rows.iter().map(|row| vec![*row]).collect();
        let singleton_order: Vec<usize> = (0..singleton.len()).collect();
        let merged_singletons = merge_f64_shards(&singleton, &singleton_order).result();
        assert_eq!(merged_singletons, full, "case {case} singleton shards");
    }
}

#[test]
fn strictly_order_preserving_transforms_do_not_change_result() {
    let mut state = 0x_abcd_1234;
    let mut integer_rows = Vec::new();
    for _ in 0..500 {
        let x = (next_u64(&mut state) % 21) as i64 - 10;
        let y = (next_u64(&mut state) % 17) as i64 - 8;
        integer_rows.push((x, y));
    }

    let base = {
        let mut summary = RankSummary::<i64>::new();
        for (x, y) in &integer_rows {
            summary.update(*x, *y);
        }
        summary.result()
    };

    let affine = {
        let mut summary = RankSummary::<i64>::new();
        for (x, y) in &integer_rows {
            summary.update(x * 3 + 1, y * 5 - 2);
        }
        summary.result()
    };
    assert_eq!(affine.rho.to_bits(), base.rho.to_bits());
    assert_eq!(affine.exact_cross_deviation, base.exact_cross_deviation);
    assert_eq!(affine.exact_rank2_ss_x, base.exact_rank2_ss_x);

    let cubic = {
        let mut summary = RankSummary::<i64>::new();
        for (x, y) in &integer_rows {
            summary.update(x * x * x, y * y * y);
        }
        summary.result()
    };
    assert_eq!(cubic.rho.to_bits(), base.rho.to_bits());
    assert_eq!(cubic.exact_cross_deviation, base.exact_cross_deviation);

    let nonnegative: Vec<(f64, f64)> = (0..300)
        .map(|index| {
            let x = (index % 25) as f64;
            let y = ((index * 7) % 23) as f64;
            (x, y)
        })
        .collect();
    let exp_base = summary_from_rows(&nonnegative).result();
    let exp_transformed = {
        let mut summary = F64RankSummary::new();
        for (x, y) in &nonnegative {
            summary.update(
                OrderedF64::new(x.exp()).unwrap(),
                OrderedF64::new(y.exp() * 1.5 + 2.0).unwrap(),
            );
        }
        summary.result()
    };
    assert_eq!(exp_transformed.rho.to_bits(), exp_base.rho.to_bits());
    assert_eq!(
        exp_transformed.exact_cross_deviation,
        exp_base.exact_cross_deviation
    );

    let mut transformed_shards = vec![Vec::new(); 7];
    for (index, (x, y)) in nonnegative.iter().enumerate() {
        transformed_shards[index % 7].push((x.exp(), y.exp()));
    }
    let shard_result = {
        let mut merged = F64RankSummary::new();
        for shard in &transformed_shards {
            let mut part = F64RankSummary::new();
            for (x, y) in shard {
                part.update(OrderedF64::new(*x).unwrap(), OrderedF64::new(*y).unwrap());
            }
            merged.merge(part);
        }
        merged.result()
    };
    assert_eq!(shard_result.rho.to_bits(), exp_base.rho.to_bits());
}

#[test]
fn constant_and_degenerate_series_are_finite_deterministic_states() {
    let mut all_constant = F64RankSummary::new();
    for _ in 0..10_000 {
        all_constant.update(
            OrderedF64::new(3.5).unwrap(),
            OrderedF64::new(-2.25).unwrap(),
        );
    }
    let first = all_constant.result();
    let second = all_constant.result();
    assert_eq!(first.status, RankStatus::ConstantBoth);
    assert!(!first.rho_defined);
    assert!(first.rho.is_finite() && first.rho == 0.0);
    assert_eq!(first.rho.to_bits(), second.rho.to_bits());
    assert_eq!(first.exact_rank2_ss_x, 0);
    assert_eq!(first.exact_rank2_ss_y, 0);

    let mut constant_x = F64RankSummary::new();
    for index in 0..100 {
        constant_x.update(
            OrderedF64::new(7.0).unwrap(),
            OrderedF64::new(index as f64).unwrap(),
        );
    }
    let result = constant_x.result();
    assert_eq!(result.status, RankStatus::ConstantX);
    assert!(!result.rho_defined);
    assert!(result.rho.is_finite());

    let mut constant_y = F64RankSummary::new();
    for index in 0..100 {
        constant_y.update(
            OrderedF64::new(index as f64).unwrap(),
            OrderedF64::new(0.0).unwrap(),
        );
    }
    assert_eq!(constant_y.result().status, RankStatus::ConstantY);

    assert_eq!(F64RankSummary::new().result().status, RankStatus::Empty);
    let mut one = F64RankSummary::new();
    one.update(OrderedF64::new(1.0).unwrap(), OrderedF64::new(2.0).unwrap());
    assert_eq!(one.result().status, RankStatus::SingleObservation);

    let zero_variants = {
        let mut summary = F64RankSummary::new();
        summary.update(
            OrderedF64::new(-0.0).unwrap(),
            OrderedF64::new(1.0).unwrap(),
        );
        summary.update(OrderedF64::new(0.0).unwrap(), OrderedF64::new(2.0).unwrap());
        summary.result()
    };
    assert_eq!(zero_variants.distinct_x, 1);
    assert_eq!(zero_variants.status, RankStatus::ConstantX);
}

#[test]
fn missing_values_are_excluded_and_empty_shards_are_neutral() {
    let rows = vec![(1.0, 2.0), (2.0, 3.0), (3.0, 4.0)];
    let expected = summary_from_rows(&rows).result();

    let mut summary = F64RankSummary::new();
    summary.update_option(
        Some(OrderedF64::new(1.0).unwrap()),
        Some(OrderedF64::new(2.0).unwrap()),
    );
    summary.update_option(None, Some(OrderedF64::new(99.0).unwrap()));
    summary.update_option(Some(OrderedF64::new(99.0).unwrap()), None);
    summary.update_option(None, None);
    summary.update(OrderedF64::new(2.0).unwrap(), OrderedF64::new(3.0).unwrap());
    summary.update(OrderedF64::new(3.0).unwrap(), OrderedF64::new(4.0).unwrap());
    let empty_shard = F64RankSummary::new();
    summary.merge(empty_shard.clone());
    summary.merge(empty_shard);

    let result = summary.result();
    assert_eq!(result.valid_count, expected.valid_count);
    assert_eq!(result.missing_count, 3);
    assert_eq!(result.rho.to_bits(), expected.rho.to_bits());
    assert_eq!(result.status, expected.status);
}

#[test]
fn state_memory_tracks_distinct_values_not_update_count() {
    let mut summary = RankSummary::<i64>::new();
    for update in 0..200_000_u64 {
        let x = (update % 8) as i64;
        let y = ((update * 3) % 8) as i64;
        summary.update(x, y);
    }
    assert_eq!(summary.valid_count(), 200_000);
    assert_eq!(summary.distinct_x(), 8);
    assert_eq!(summary.distinct_y(), 8);
    assert!(summary.distinct_pairs() <= 8 * 8);
    let pairs_after_first_wave = summary.distinct_pairs();

    for update in 200_000..400_000_u64 {
        let x = (update % 8) as i64;
        let y = ((update * 3) % 8) as i64;
        summary.update(x, y);
    }
    assert_eq!(summary.distinct_x(), 8);
    assert_eq!(summary.distinct_y(), 8);
    assert_eq!(summary.distinct_pairs(), pairs_after_first_wave);

    let mut growing = RankSummary::<i64>::new();
    for value in 0..10_000_i64 {
        growing.update(value, value);
    }
    assert_eq!(growing.distinct_x(), 10_000);
    assert_eq!(growing.distinct_y(), 10_000);
    assert_eq!(growing.distinct_pairs(), 10_000);
}
