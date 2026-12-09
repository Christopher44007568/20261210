use crate::error::{ContingencyError, Result};
use crate::hash::{fx_map_with_capacity, FxMap};
use std::cmp::Ordering;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct CellKey {
    pub row: u32,
    pub column: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CanonicalCell<'a> {
    pub row: &'a str,
    pub column: &'a str,
    pub count: u128,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum CategoryOrder {
    #[default]
    Lexicographic,
    Numeric,
    Natural,
}

#[derive(Debug, Clone, Default)]
pub struct ContingencyTable {
    rows: Vec<String>,
    columns: Vec<String>,
    row_index: FxMap<String, u32>,
    column_index: FxMap<String, u32>,
    cells: FxMap<CellKey, u128>,
    row_margins: Vec<u128>,
    column_margins: Vec<u128>,
    total: u128,
}

impl ContingencyTable {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn with_capacity(row_hint: usize, column_hint: usize, cell_hint: usize) -> Self {
        Self {
            rows: Vec::with_capacity(row_hint),
            columns: Vec::with_capacity(column_hint),
            row_index: fx_map_with_capacity(row_hint),
            column_index: fx_map_with_capacity(column_hint),
            cells: fx_map_with_capacity(cell_hint),
            row_margins: Vec::with_capacity(row_hint),
            column_margins: Vec::with_capacity(column_hint),
            total: 0,
        }
    }

    pub fn declare_row(&mut self, label: &str) -> u32 {
        if let Some(&index) = self.row_index.get(label) {
            return index;
        }
        let index = self.rows.len() as u32;
        self.rows.push(label.to_owned());
        self.row_margins.push(0);
        self.row_index.insert(label.to_owned(), index);
        index
    }

    pub fn declare_column(&mut self, label: &str) -> u32 {
        if let Some(&index) = self.column_index.get(label) {
            return index;
        }
        let index = self.columns.len() as u32;
        self.columns.push(label.to_owned());
        self.column_margins.push(0);
        self.column_index.insert(label.to_owned(), index);
        index
    }

    pub fn add(&mut self, row: &str, column: &str) -> Result<()> {
        self.add_count(row, column, 1)
    }

    pub fn add_count(&mut self, row: &str, column: &str, count: u128) -> Result<()> {
        if count == 0 {
            self.declare_row(row);
            self.declare_column(column);
            return Ok(());
        }

        let row_index = self.declare_row(row);
        let column_index = self.declare_column(column);
        let key = CellKey {
            row: row_index,
            column: column_index,
        };

        let old_cell = self.cells.get(&key).copied().unwrap_or(0);
        let new_cell = old_cell
            .checked_add(count)
            .ok_or(ContingencyError::Overflow {
                operation: "cell count addition",
            })?;
        let row_slot = row_index as usize;
        let column_slot = column_index as usize;
        let new_row_margin =
            self.row_margins[row_slot]
                .checked_add(count)
                .ok_or(ContingencyError::Overflow {
                    operation: "row margin addition",
                })?;
        let new_column_margin = self.column_margins[column_slot].checked_add(count).ok_or(
            ContingencyError::Overflow {
                operation: "column margin addition",
            },
        )?;
        let new_total = self
            .total
            .checked_add(count)
            .ok_or(ContingencyError::Overflow {
                operation: "total addition",
            })?;

        self.cells.insert(key, new_cell);
        self.row_margins[row_slot] = new_row_margin;
        self.column_margins[column_slot] = new_column_margin;
        self.total = new_total;
        Ok(())
    }

    pub fn merge(&mut self, other: &Self) -> Result<()> {
        for label in &other.rows {
            self.declare_row(label);
        }
        for label in &other.columns {
            self.declare_column(label);
        }

        for (key, &count) in &other.cells {
            let row = other.rows[key.row as usize].as_str();
            let column = other.columns[key.column as usize].as_str();
            self.add_count(row, column, count)?;
        }
        Ok(())
    }

    pub fn merge_many<'a, I>(&mut self, shards: I) -> Result<()>
    where
        I: IntoIterator<Item = &'a Self>,
    {
        for shard in shards {
            self.merge(shard)?;
        }
        Ok(())
    }

    pub fn row_labels(&self) -> &[String] {
        &self.rows
    }

    pub fn column_labels(&self) -> &[String] {
        &self.columns
    }

    pub fn row_margins(&self) -> &[u128] {
        &self.row_margins
    }

    pub fn column_margins(&self) -> &[u128] {
        &self.column_margins
    }

    pub fn total(&self) -> u128 {
        self.total
    }

    pub fn nonzero_cell_count(&self) -> usize {
        self.cells.len()
    }

    pub fn full_cell_count(&self) -> Option<usize> {
        self.rows.len().checked_mul(self.columns.len())
    }

    pub fn count(&self, row: &str, column: &str) -> u128 {
        match (self.row_index.get(row), self.column_index.get(column)) {
            (Some(&row), Some(&column)) => self
                .cells
                .get(&CellKey { row, column })
                .copied()
                .unwrap_or(0),
            _ => 0,
        }
    }

    pub fn row_margin(&self, row: &str) -> Option<u128> {
        self.row_index
            .get(row)
            .map(|&index| self.row_margins[index as usize])
    }

    pub fn column_margin(&self, column: &str) -> Option<u128> {
        self.column_index
            .get(column)
            .map(|&index| self.column_margins[index as usize])
    }

    pub fn active_row_count(&self) -> usize {
        self.row_margins.iter().filter(|count| **count > 0).count()
    }

    pub fn active_column_count(&self) -> usize {
        self.column_margins
            .iter()
            .filter(|count| **count > 0)
            .count()
    }

    pub fn empty_row_labels(&self, order: CategoryOrder) -> Vec<String> {
        self.canonical_row_margins(order)
            .into_iter()
            .filter_map(|(label, margin)| (margin == 0).then_some(label))
            .collect()
    }

    pub fn empty_column_labels(&self, order: CategoryOrder) -> Vec<String> {
        self.canonical_column_margins(order)
            .into_iter()
            .filter_map(|(label, margin)| (margin == 0).then_some(label))
            .collect()
    }

    pub fn canonical_row_margins(&self, order: CategoryOrder) -> Vec<(String, u128)> {
        let mut values: Vec<(String, u128)> = self
            .rows
            .iter()
            .zip(self.row_margins.iter().copied())
            .map(|(label, margin)| (label.clone(), margin))
            .collect();
        sort_label_pairs(&mut values, order);
        values
    }

    pub fn canonical_column_margins(&self, order: CategoryOrder) -> Vec<(String, u128)> {
        let mut values: Vec<(String, u128)> = self
            .columns
            .iter()
            .zip(self.column_margins.iter().copied())
            .map(|(label, margin)| (label.clone(), margin))
            .collect();
        sort_label_pairs(&mut values, order);
        values
    }

    pub fn canonical_cells(&self, order: CategoryOrder) -> Vec<CanonicalCell<'_>> {
        let mut cells: Vec<CanonicalCell<'_>> = self
            .cells
            .iter()
            .map(|(key, &count)| CanonicalCell {
                row: self.rows[key.row as usize].as_str(),
                column: self.columns[key.column as usize].as_str(),
                count,
            })
            .collect();
        cells.sort_by(|left, right| {
            compare_labels(left.row, right.row, order)
                .then_with(|| compare_labels(left.column, right.column, order))
        });
        cells
    }

    pub fn iter_raw_cells(&self) -> impl Iterator<Item = (u32, u32, u128)> + '_ {
        self.cells
            .iter()
            .map(|(key, &count)| (key.row, key.column, count))
    }
}

fn sort_label_pairs(values: &mut [(String, u128)], order: CategoryOrder) {
    values.sort_by(|left, right| compare_labels(&left.0, &right.0, order));
}

pub fn compare_labels(left: &str, right: &str, order: CategoryOrder) -> Ordering {
    match order {
        CategoryOrder::Lexicographic => left.cmp(right),
        CategoryOrder::Numeric => compare_numeric_whole(left, right),
        CategoryOrder::Natural => compare_natural(left, right),
    }
}

fn compare_numeric_whole(left: &str, right: &str) -> Ordering {
    match (left.parse::<u128>(), right.parse::<u128>()) {
        (Ok(left_number), Ok(right_number)) => left_number.cmp(&right_number),
        _ => left.cmp(right),
    }
}

fn compare_natural(left: &str, right: &str) -> Ordering {
    let mut left_chars = left.char_indices().peekable();
    let mut right_chars = right.char_indices().peekable();

    loop {
        match (left_chars.peek().copied(), right_chars.peek().copied()) {
            (None, None) => return Ordering::Equal,
            (None, Some(_)) => return Ordering::Less,
            (Some(_), None) => return Ordering::Greater,
            (Some((_, left_char)), Some((_, right_char))) => {
                if left_char.is_ascii_digit() && right_char.is_ascii_digit() {
                    let mut left_value = 0_u128;
                    let mut left_digits = 0_usize;
                    for (_, character) in left_chars.by_ref() {
                        if !character.is_ascii_digit() {
                            break;
                        }
                        left_value = left_value
                            .saturating_mul(10)
                            .saturating_add(u128::from(character as u8 - b'0'));
                        left_digits += 1;
                    }
                    let mut right_value = 0_u128;
                    let mut right_digits = 0_usize;
                    for (_, character) in right_chars.by_ref() {
                        if !character.is_ascii_digit() {
                            break;
                        }
                        right_value = right_value
                            .saturating_mul(10)
                            .saturating_add(u128::from(character as u8 - b'0'));
                        right_digits += 1;
                    }
                    match left_digits
                        .cmp(&right_digits)
                        .then(left_value.cmp(&right_value))
                    {
                        Ordering::Equal => {}
                        ordering => return ordering,
                    }
                } else {
                    match left_char.cmp(&right_char) {
                        Ordering::Equal => {
                            left_chars.next();
                            right_chars.next();
                        }
                        ordering => return ordering,
                    }
                }
            }
        }
    }
}

pub fn parse_count(value: &str) -> Result<u128> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Err(ContingencyError::InvalidInput {
            message: "empty count".to_owned(),
        });
    }
    let normalized = trimmed.replace(['_', ','], "");
    normalized
        .parse::<u128>()
        .map_err(|_| ContingencyError::InvalidInput {
            message: format!("{trimmed:?} is not a non-negative integer count"),
        })
}

pub fn is_integer_label(value: &str) -> bool {
    !value.trim().is_empty() && value.trim().chars().all(|ch| ch.is_ascii_digit())
}

pub fn choose_order(labels: &[String]) -> CategoryOrder {
    if !labels.is_empty() && labels.iter().all(|label| is_integer_label(label)) {
        CategoryOrder::Numeric
    } else {
        CategoryOrder::Lexicographic
    }
}
