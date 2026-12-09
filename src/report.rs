use crate::stats::{ExtraTest, TestOutcome};
use crate::table::{CategoryOrder, ContingencyTable};

pub fn render_report(
    table: &ContingencyTable,
    outcome: &TestOutcome,
    order: CategoryOrder,
) -> String {
    let rows = table.canonical_row_margins(order);
    let columns = table.canonical_column_margins(order);
    let cells = table.canonical_cells(order);
    let total = table.total();

    let mut json = String::with_capacity(16_384);
    json.push_str("{\n");
    json.push_str("  \"schema_version\": 1,\n");
    json.push_str("  \"tool\": \"contingency-merge-test\",\n");
    json.push_str(&format!("  \"status\": \"{}\",\n", outcome.status.as_str()));
    json.push_str(&format!("  \"test\": \"{}\",\n", outcome.test_name));
    json.push_str(&format!("  \"conclusion\": \"{}\",\n", outcome.conclusion));
    json.push_str(&format!("  \"testable\": {},\n", outcome.testable));
    json.push_str(&format!("  \"alpha\": {},\n", number(outcome.alpha)));
    json.push_str(&format!("  \"chi2\": {},\n", number(outcome.statistic)));
    json.push_str(&format!("  \"p_value\": {},\n", number(outcome.p_value)));
    json.push_str(&format!("  \"df\": {},\n", outcome.df));
    json.push_str(&format!(
        "  \"critical_value\": {},\n",
        outcome
            .critical_value
            .map(number)
            .unwrap_or_else(|| "null".to_owned())
    ));
    json.push_str(&format!("  \"significant\": {},\n", outcome.reject));
    json.push_str(&format!("  \"reject_independence\": {},\n", outcome.reject));
    json.push_str(&format!("  \"total\": {},\n", total));
    json.push_str(&format!(
        "  \"row_category_count\": {},\n",
        outcome.row_category_count
    ));
    json.push_str(&format!(
        "  \"column_category_count\": {},\n",
        outcome.column_category_count
    ));
    json.push_str(&format!(
        "  \"active_row_count\": {},\n",
        outcome.active_row_count
    ));
    json.push_str(&format!(
        "  \"active_column_count\": {},\n",
        outcome.active_column_count
    ));
    json.push_str(&format!(
        "  \"empty_row_count\": {},\n",
        outcome.empty_row_count
    ));
    json.push_str(&format!(
        "  \"empty_column_count\": {},\n",
        outcome.empty_column_count
    ));
    json.push_str(&format!(
        "  \"cell_count\": {},\n",
        outcome.full_cell_count.unwrap_or(0)
    ));
    json.push_str(&format!(
        "  \"nonzero_cell_count\": {},\n",
        outcome.nonzero_cell_count
    ));
    json.push_str(&format!(
        "  \"category_order\": \"{}\",\n",
        match order {
            CategoryOrder::Lexicographic => "lexicographic",
            CategoryOrder::Numeric => "numeric",
            CategoryOrder::Natural => "natural",
        }
    ));

    json.push_str("  \"row_categories\": [");
    push_string_list(&mut json, rows.iter().map(|(label, _)| label.as_str()));
    json.push_str("],\n");
    json.push_str("  \"column_categories\": [");
    push_string_list(&mut json, columns.iter().map(|(label, _)| label.as_str()));
    json.push_str("],\n");

    json.push_str("  \"row_margins\": [");
    push_u128_list(&mut json, rows.iter().map(|(_, margin)| *margin));
    json.push_str("],\n");
    json.push_str("  \"column_margins\": [");
    push_u128_list(&mut json, columns.iter().map(|(_, margin)| *margin));
    json.push_str("],\n");

    json.push_str("  \"empty_row_categories\": [");
    push_string_list(
        &mut json,
        rows.iter()
            .filter(|(_, margin)| *margin == 0)
            .map(|(label, _)| label.as_str()),
    );
    json.push_str("],\n");
    json.push_str("  \"empty_column_categories\": [");
    push_string_list(
        &mut json,
        columns
            .iter()
            .filter(|(_, margin)| *margin == 0)
            .map(|(label, _)| label.as_str()),
    );
    json.push_str("],\n");

    json.push_str("  \"cells\": [\n");
    for (index, cell) in cells.iter().enumerate() {
        let row_margin = table.row_margin(cell.row).unwrap_or(0);
        let column_margin = table.column_margin(cell.column).unwrap_or(0);
        let expected = if total > 0 {
            row_margin as f64 * column_margin as f64 / total as f64
        } else {
            0.0
        };
        json.push_str("    {");
        json.push_str(&format!("\"row\": {}, ", json_string(cell.row)));
        json.push_str(&format!("\"column\": {}, ", json_string(cell.column)));
        json.push_str(&format!("\"count\": {}, ", cell.count));
        json.push_str(&format!("\"expected\": {}", number(expected)));
        json.push('}');
        if index + 1 < cells.len() {
            json.push(',');
        }
        json.push('\n');
    }
    json.push_str("  ],\n");

    json.push_str("  \"additional_tests\": {\n");
    json.push_str("    \"yates_2x2\": ");
    push_extra_test(&mut json, outcome.yates_2x2.as_ref());
    json.push_str(",\n");
    json.push_str("    \"likelihood_ratio\": ");
    push_extra_test(&mut json, outcome.likelihood_ratio.as_ref());
    json.push('\n');
    json.push_str("  }\n");
    json.push_str("}\n");
    json
}

fn push_extra_test(json: &mut String, test: Option<&ExtraTest>) {
    match test {
        None => json.push_str("null"),
        Some(test) => json.push_str(&format!(
            "{{\"statistic\": {}, \"p_value\": {}, \"df\": {}}}",
            number(test.statistic),
            number(test.p_value),
            test.df
        )),
    }
}

fn push_string_list<'a, I>(json: &mut String, values: I)
where
    I: IntoIterator<Item = &'a str>,
{
    for (index, value) in values.into_iter().enumerate() {
        if index > 0 {
            json.push_str(", ");
        }
        json.push_str(&json_string(value));
    }
}

fn push_u128_list<I>(json: &mut String, values: I)
where
    I: IntoIterator<Item = u128>,
{
    for (index, value) in values.into_iter().enumerate() {
        if index > 0 {
            json.push_str(", ");
        }
        json.push_str(&value.to_string());
    }
}

pub fn json_string(value: &str) -> String {
    let mut escaped = String::with_capacity(value.len() + 2);
    escaped.push('"');
    for character in value.chars() {
        match character {
            '"' => escaped.push_str("\\\""),
            '\\' => escaped.push_str("\\\\"),
            '\n' => escaped.push_str("\\n"),
            '\r' => escaped.push_str("\\r"),
            '\t' => escaped.push_str("\\t"),
            character if (character as u32) < 0x20 => {
                escaped.push_str(&format!("\\u{:04x}", character as u32));
            }
            character => escaped.push(character),
        }
    }
    escaped.push('"');
    escaped
}

fn number(value: f64) -> String {
    if value.is_nan() || value.is_infinite() {
        "null".to_owned()
    } else {
        format!("{value}")
    }
}
