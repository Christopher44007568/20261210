use crate::error::{ContingencyError, Result};
use crate::json_lite::{self, JsonValue};
use crate::table::{parse_count, ContingencyTable};
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum InputFormat {
    #[default]
    Auto,
    Long,
    Wide,
    JsonLines,
    TableJson,
}

impl InputFormat {
    pub fn parse(value: &str) -> Result<Self> {
        match value.to_ascii_lowercase().as_str() {
            "auto" => Ok(Self::Auto),
            "long" | "records" | "csv" | "tsv" => Ok(Self::Long),
            "wide" | "matrix" => Ok(Self::Wide),
            "jsonl" | "ndjson" | "json-lines" => Ok(Self::JsonLines),
            "table-json" | "table_json" | "json" => Ok(Self::TableJson),
            other => Err(ContingencyError::InvalidInput {
                message: format!("unknown input format {other:?}"),
            }),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum HeaderMode {
    #[default]
    Auto,
    Always,
    Never,
}

impl HeaderMode {
    pub fn parse(value: &str) -> Result<Self> {
        match value.to_ascii_lowercase().as_str() {
            "auto" => Ok(Self::Auto),
            "always" | "yes" | "true" => Ok(Self::Always),
            "never" | "no" | "false" => Ok(Self::Never),
            other => Err(ContingencyError::InvalidInput {
                message: format!("unknown header mode {other:?}"),
            }),
        }
    }
}

#[derive(Debug, Clone, Copy, Default)]
pub struct LoadOptions {
    pub format: InputFormat,
    pub header: HeaderMode,
}

#[derive(Debug, Clone, Default)]
pub struct LoadStats {
    pub lines: u64,
    pub header_lines: u64,
    pub data_records: u64,
    pub cell_updates: u64,
    pub skipped_lines: u64,
}

const ROW_HEADER_NAMES: [&str; 10] = [
    "row",
    "rows",
    "row_category",
    "row_categories",
    "group",
    "groups",
    "group_id",
    "group_name",
    "x",
    "first",
];

const COLUMN_HEADER_NAMES: [&str; 11] = [
    "column",
    "columns",
    "column_category",
    "column_categories",
    "col",
    "cols",
    "col_id",
    "col_name",
    "category",
    "categories",
    "y",
];

const ROW_JSON_KEYS: [&str; 8] = [
    "row",
    "row_label",
    "row_category",
    "group",
    "group_id",
    "group_name",
    "row_id",
    "x",
];

const COLUMN_JSON_KEYS: [&str; 9] = [
    "column",
    "column_label",
    "column_category",
    "col",
    "col_label",
    "category",
    "category_id",
    "col_id",
    "y",
];

const COUNT_JSON_KEYS: [&str; 5] = ["count", "n", "frequency", "freq", "weight"];

pub fn load_file(
    path: &Path,
    table: &mut ContingencyTable,
    options: &LoadOptions,
) -> Result<LoadStats> {
    let file = File::open(path)?;
    let mut reader = BufReader::new(file);
    load_reader(&mut reader, table, options)
}

pub fn load_reader<R: BufRead>(
    reader: &mut R,
    table: &mut ContingencyTable,
    options: &LoadOptions,
) -> Result<LoadStats> {
    if options.format == InputFormat::TableJson {
        let mut text = String::new();
        reader.read_to_string(&mut text)?;
        let value = json_lite::parse(&text)?;
        load_table_json_value(&value, table)?;
        return Ok(LoadStats {
            lines: 1,
            data_records: 1,
            ..LoadStats::default()
        });
    }

    let mut stats = LoadStats::default();
    let mut line = String::new();
    let mut long_header_seen = false;
    let mut wide_header_seen = false;
    let mut wide_columns: Vec<String> = Vec::new();

    loop {
        line.clear();
        let read_bytes = reader.read_line(&mut line)?;
        if read_bytes == 0 {
            break;
        }
        stats.lines += 1;

        let trimmed = line.trim_matches(['\r', '\n']).trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            stats.skipped_lines += 1;
            continue;
        }

        if trimmed.starts_with('{') || trimmed.starts_with('[') {
            load_json_line(trimmed, table, &mut stats)?;
            continue;
        }

        match options.format {
            InputFormat::Wide => {
                if !wide_header_seen {
                    wide_header_seen = true;
                    if options.header != HeaderMode::Never {
                        let fields = split_fields(trimmed);
                        if fields.len() < 2 {
                            return Err(ContingencyError::InvalidInput {
                                message:
                                    "wide table header needs a row label and at least one column"
                                        .to_owned(),
                            });
                        }
                        wide_columns = fields[1..].to_vec();
                        for column in &wide_columns {
                            table.declare_column(column);
                        }
                        stats.header_lines += 1;
                        continue;
                    }
                }
                load_wide_line(trimmed, table, &wide_columns, &mut stats)?;
            }
            InputFormat::Long
            | InputFormat::Auto
            | InputFormat::JsonLines
            | InputFormat::TableJson => {
                let fields = split_fields(trimmed);
                if !long_header_seen {
                    long_header_seen = true;
                    if options.header == HeaderMode::Always
                        || (options.header == HeaderMode::Auto && is_long_header(&fields))
                    {
                        stats.header_lines += 1;
                        continue;
                    }
                }
                load_long_fields(&fields, table, &mut stats)?;
            }
        }
    }

    Ok(stats)
}

fn load_long_fields(
    fields: &[String],
    table: &mut ContingencyTable,
    stats: &mut LoadStats,
) -> Result<()> {
    match fields.len() {
        2 => {
            table.add(&fields[0], &fields[1])?;
            stats.data_records += 1;
            stats.cell_updates += 1;
            Ok(())
        }
        3 => {
            let count = parse_count(&fields[2])?;
            table.add_count(&fields[0], &fields[1], count)?;
            stats.data_records += 1;
            stats.cell_updates += 1;
            Ok(())
        }
        other => Err(ContingencyError::InvalidInput {
            message: format!(
                "long contingency record must have 2 or 3 fields, found {other}: {}",
                fields.join(",")
            ),
        }),
    }
}

fn load_wide_line(
    line: &str,
    table: &mut ContingencyTable,
    wide_columns: &[String],
    stats: &mut LoadStats,
) -> Result<()> {
    let fields = split_fields(line);
    if fields.len() < 2 {
        return Err(ContingencyError::InvalidInput {
            message: "wide row needs a row label and at least one count".to_owned(),
        });
    }
    let row = fields[0].clone();
    for (index, raw_count) in fields[1..].iter().enumerate() {
        let column = wide_columns
            .get(index)
            .cloned()
            .unwrap_or_else(|| format!("column_{index}"));
        let count = parse_count(raw_count)?;
        table.add_count(&row, &column, count)?;
        stats.cell_updates += 1;
    }
    stats.data_records += 1;
    Ok(())
}

fn load_json_line(line: &str, table: &mut ContingencyTable, stats: &mut LoadStats) -> Result<()> {
    let value = json_lite::parse(line)?;
    if value.get("cells").is_some() || value.get("matrix").is_some() {
        load_table_json_value(&value, table)?;
        stats.data_records += 1;
        return Ok(());
    }

    let (row, column, count) = match &value {
        JsonValue::Array(values) => {
            if values.len() < 2 || values.len() > 3 {
                return Err(ContingencyError::InvalidInput {
                    message: "JSON record array must contain [row, column] or [row, column, count]"
                        .to_owned(),
                });
            }
            let row = values[0]
                .as_str()
                .ok_or_else(|| invalid_json("row must be a string"))?
                .to_owned();
            let column = values[1]
                .as_str()
                .ok_or_else(|| invalid_json("column must be a string"))?
                .to_owned();
            let count = if values.len() == 3 {
                values[2]
                    .as_u128()
                    .ok_or_else(|| invalid_json("count must be an integer"))?
            } else {
                1
            };
            (row, column, count)
        }
        JsonValue::Object(_) => {
            let row = json_key_string(&value, &ROW_JSON_KEYS)
                .ok_or_else(|| invalid_json("missing row/group key"))?;
            let column = json_key_string(&value, &COLUMN_JSON_KEYS)
                .ok_or_else(|| invalid_json("missing column/category key"))?;
            let count = COUNT_JSON_KEYS
                .iter()
                .find_map(|key| value.get(key).and_then(JsonValue::as_u128))
                .unwrap_or(1);
            (row, column, count)
        }
        _ => {
            return Err(ContingencyError::InvalidInput {
                message: "JSONL record must be an object or array".to_owned(),
            })
        }
    };

    table.add_count(&row, &column, count)?;
    stats.data_records += 1;
    stats.cell_updates += 1;
    Ok(())
}

fn load_table_json_value(value: &JsonValue, table: &mut ContingencyTable) -> Result<()> {
    let row_labels = string_list_key(value, &["rows", "row_categories", "row_labels"]);
    let column_labels = string_list_key(value, &["columns", "column_categories", "column_labels"]);

    for label in &row_labels {
        table.declare_row(label);
    }
    for label in &column_labels {
        table.declare_column(label);
    }

    if let Some(matrix) = value.get("matrix").and_then(JsonValue::as_array) {
        for (row_index, row_value) in matrix.iter().enumerate() {
            let counts = row_value
                .as_array()
                .ok_or_else(|| invalid_json("matrix row must be array"))?;
            let row = row_labels
                .get(row_index)
                .cloned()
                .unwrap_or_else(|| format!("row_{row_index}"));
            for (column_index, count_value) in counts.iter().enumerate() {
                let column = column_labels
                    .get(column_index)
                    .cloned()
                    .unwrap_or_else(|| format!("column_{column_index}"));
                let count = count_value
                    .as_u128()
                    .ok_or_else(|| invalid_json("matrix counts must be integers"))?;
                table.add_count(&row, &column, count)?;
            }
        }
        return Ok(());
    }

    if let Some(cells) = value.get("cells").and_then(JsonValue::as_array) {
        for cell in cells {
            match cell {
                JsonValue::Object(_) => {
                    let row = json_key_string(cell, &ROW_JSON_KEYS)
                        .ok_or_else(|| invalid_json("cell missing row"))?;
                    let column = json_key_string(cell, &COLUMN_JSON_KEYS)
                        .ok_or_else(|| invalid_json("cell missing column"))?;
                    let count = COUNT_JSON_KEYS
                        .iter()
                        .find_map(|key| cell.get(key).and_then(JsonValue::as_u128))
                        .unwrap_or(1);
                    table.add_count(&row, &column, count)?;
                }
                JsonValue::Array(values) => {
                    if values.len() < 2 || values.len() > 3 {
                        return Err(invalid_json("cell array must have 2 or 3 entries"));
                    }
                    let row = values[0]
                        .as_str()
                        .ok_or_else(|| invalid_json("cell row must be string"))?;
                    let column = values[1]
                        .as_str()
                        .ok_or_else(|| invalid_json("cell column must be string"))?;
                    let count = if values.len() == 3 {
                        values[2]
                            .as_u128()
                            .ok_or_else(|| invalid_json("cell count must be integer"))?
                    } else {
                        1
                    };
                    table.add_count(row, column, count)?;
                }
                _ => return Err(invalid_json("cell must be object or array")),
            }
        }
    }

    Ok(())
}

fn string_list_key(value: &JsonValue, keys: &[&str]) -> Vec<String> {
    keys.iter()
        .find_map(|key| value.get(key).and_then(JsonValue::as_array))
        .map(|values| {
            values
                .iter()
                .filter_map(JsonValue::as_str)
                .map(str::to_owned)
                .collect()
        })
        .unwrap_or_default()
}

fn json_key_string(value: &JsonValue, keys: &[&str]) -> Option<String> {
    keys.iter()
        .find_map(|key| value.get(key).and_then(JsonValue::as_str))
        .map(str::to_owned)
}

fn invalid_json(message: &str) -> ContingencyError {
    ContingencyError::InvalidInput {
        message: message.to_owned(),
    }
}

fn is_long_header(fields: &[String]) -> bool {
    if fields.len() < 2 {
        return false;
    }
    let row = fields[0].trim().to_ascii_lowercase();
    let column = fields[1].trim().to_ascii_lowercase();
    ROW_HEADER_NAMES.contains(&row.as_str()) && COLUMN_HEADER_NAMES.contains(&column.as_str())
}

fn split_fields(line: &str) -> Vec<String> {
    if line.contains('\t') {
        parse_delimited_line(line, '\t')
    } else if line.contains(',') {
        parse_delimited_line(line, ',')
    } else {
        line.split_whitespace().map(str::to_owned).collect()
    }
}

fn parse_delimited_line(line: &str, delimiter: char) -> Vec<String> {
    let mut fields = Vec::new();
    let mut field = String::new();
    let mut in_quotes = false;
    let mut characters = line.chars().peekable();

    while let Some(character) = characters.next() {
        if in_quotes {
            if character == '"' {
                if characters.peek() == Some(&'"') {
                    field.push('"');
                    characters.next();
                } else {
                    in_quotes = false;
                }
            } else {
                field.push(character);
            }
        } else if character == '"' {
            in_quotes = true;
        } else if character == delimiter {
            fields.push(field.trim().to_owned());
            field = String::new();
        } else {
            field.push(character);
        }
    }
    fields.push(field.trim().to_owned());
    fields
}
