//! Minimal, allocation-conscious JSONL/CSV record extraction.
//!
//! Only the flat record shape used by the estimator is required, but the
//! parser is a real recursive-descent JSON parser so nested whitespace and
//! standard escaping are handled correctly.

use crate::error::{Error, Result};
use crate::estimator::ParsedRecord;
use crate::hash::{exact_key, fingerprint_bytes};

#[derive(Debug, Clone)]
pub enum Json {
    Null,
    Bool(bool),
    /// Number value plus its original lexical token (for exact integer ids).
    Number(f64, String),
    String(String),
    Array(Vec<Json>),
    Object(Vec<(String, Json)>),
}

impl Json {
    fn as_object(&self) -> Option<&[(String, Json)]> {
        match self {
            Json::Object(pairs) => Some(pairs),
            _ => None,
        }
    }

    pub fn get<'a>(&'a self, key: &str) -> Option<&'a Json> {
        self.as_object()?
            .iter()
            .find(|(name, _)| name.eq_ignore_ascii_case(key))
            .map(|(_, value)| value)
    }
}

struct Parser<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl<'a> Parser<'a> {
    fn new(input: &'a str) -> Self {
        Self {
            bytes: input.as_bytes(),
            pos: 0,
        }
    }

    fn skip_ws(&mut self) {
        while self.pos < self.bytes.len() {
            match self.bytes[self.pos] {
                b' ' | b'\t' | b'\n' | b'\r' => self.pos += 1,
                _ => break,
            }
        }
    }

    fn parse(mut self) -> Result<Json> {
        self.skip_ws();
        let value = self.parse_value()?;
        self.skip_ws();
        if self.pos != self.bytes.len() {
            return Err(Error::Parse(format!(
                "trailing characters at byte {}",
                self.pos
            )));
        }
        Ok(value)
    }

    fn parse_value(&mut self) -> Result<Json> {
        self.skip_ws();
        if self.pos >= self.bytes.len() {
            return Err(Error::Parse("unexpected end of JSON".into()));
        }
        match self.bytes[self.pos] {
            b'{' => self.parse_object(),
            b'[' => self.parse_array(),
            b'"' => Ok(Json::String(self.parse_string()?)),
            b't' | b'f' => self.parse_bool(),
            b'n' => self.parse_null(),
            b'-' | b'0'..=b'9' => self.parse_number(),
            other => Err(Error::Parse(format!(
                "unexpected byte {other:?} at {}",
                self.pos
            ))),
        }
    }

    fn parse_object(&mut self) -> Result<Json> {
        self.pos += 1; // '{'
        let mut pairs = Vec::new();
        self.skip_ws();
        if self.pos < self.bytes.len() && self.bytes[self.pos] == b'}' {
            self.pos += 1;
            return Ok(Json::Object(pairs));
        }
        loop {
            self.skip_ws();
            let key = self.parse_string()?;
            self.skip_ws();
            if self.pos >= self.bytes.len() || self.bytes[self.pos] != b':' {
                return Err(Error::Parse("expected ':' in object".into()));
            }
            self.pos += 1;
            let value = self.parse_value()?;
            pairs.push((key, value));
            self.skip_ws();
            if self.pos >= self.bytes.len() {
                return Err(Error::Parse("unterminated object".into()));
            }
            match self.bytes[self.pos] {
                b',' => {
                    self.pos += 1;
                }
                b'}' => {
                    self.pos += 1;
                    break;
                }
                other => return Err(Error::Parse(format!("expected ',' or '}}', got {other:?}"))),
            }
        }
        Ok(Json::Object(pairs))
    }

    fn parse_array(&mut self) -> Result<Json> {
        self.pos += 1; // '['
        let mut items = Vec::new();
        self.skip_ws();
        if self.pos < self.bytes.len() && self.bytes[self.pos] == b']' {
            self.pos += 1;
            return Ok(Json::Array(items));
        }
        loop {
            items.push(self.parse_value()?);
            self.skip_ws();
            if self.pos >= self.bytes.len() {
                return Err(Error::Parse("unterminated array".into()));
            }
            match self.bytes[self.pos] {
                b',' => {
                    self.pos += 1;
                }
                b']' => {
                    self.pos += 1;
                    break;
                }
                other => return Err(Error::Parse(format!("expected ',' or ']', got {other:?}"))),
            }
        }
        Ok(Json::Array(items))
    }

    fn parse_string(&mut self) -> Result<String> {
        if self.pos >= self.bytes.len() || self.bytes[self.pos] != b'"' {
            return Err(Error::Parse("expected string".into()));
        }
        self.pos += 1;
        let mut result = String::new();
        while self.pos < self.bytes.len() {
            let byte = self.bytes[self.pos];
            if byte == b'"' {
                self.pos += 1;
                return Ok(result);
            }
            if byte == b'\\' {
                self.pos += 1;
                if self.pos >= self.bytes.len() {
                    return Err(Error::Parse("unterminated escape".into()));
                }
                let escaped = self.bytes[self.pos];
                self.pos += 1;
                match escaped {
                    b'"' => result.push('"'),
                    b'\\' => result.push('\\'),
                    b'/' => result.push('/'),
                    b'b' => result.push('\u{0008}'),
                    b'f' => result.push('\u{000C}'),
                    b'n' => result.push('\n'),
                    b'r' => result.push('\r'),
                    b't' => result.push('\t'),
                    b'u' => {
                        let codepoint = self.parse_hex4()?;
                        if (0xD800..=0xDBFF).contains(&codepoint) {
                            // High surrogate; expect \uXXXX low surrogate.
                            if self.pos + 1 < self.bytes.len()
                                && self.bytes[self.pos] == b'\\'
                                && self.bytes[self.pos + 1] == b'u'
                            {
                                self.pos += 2;
                                let low = self.parse_hex4()?;
                                if (0xDC00..=0xDFFF).contains(&low) {
                                    let combined =
                                        0x1_0000 + ((codepoint - 0xD800) << 10) + (low - 0xDC00);
                                    if let Some(ch) = char::from_u32(combined) {
                                        result.push(ch);
                                    }
                                }
                            }
                        } else if let Some(ch) = char::from_u32(codepoint) {
                            result.push(ch);
                        }
                    }
                    other => return Err(Error::Parse(format!("bad escape \\{other:?}"))),
                }
            } else {
                // Copy UTF-8 bytes through; strings here are event ids/labels.
                let char_len = utf8_char_len(byte);
                let end = (self.pos + char_len).min(self.bytes.len());
                result.push_str(
                    std::str::from_utf8(&self.bytes[self.pos..end])
                        .map_err(|_| Error::Parse("invalid UTF-8 in string".into()))?,
                );
                self.pos = end;
            }
        }
        Err(Error::Parse("unterminated string".into()))
    }

    fn parse_hex4(&mut self) -> Result<u32> {
        let mut value = 0u32;
        for _ in 0..4 {
            if self.pos >= self.bytes.len() {
                return Err(Error::Parse("short unicode escape".into()));
            }
            let byte = self.bytes[self.pos];
            self.pos += 1;
            let digit = match byte {
                b'0'..=b'9' => u32::from(byte - b'0'),
                b'a'..=b'f' => u32::from(byte - b'a' + 10),
                b'A'..=b'F' => u32::from(byte - b'A' + 10),
                _ => return Err(Error::Parse("bad hex digit in unicode escape".into())),
            };
            value = value * 16 + digit;
        }
        Ok(value)
    }

    fn parse_bool(&mut self) -> Result<Json> {
        if self.bytes[self.pos..].starts_with(b"true") {
            self.pos += 4;
            Ok(Json::Bool(true))
        } else if self.bytes[self.pos..].starts_with(b"false") {
            self.pos += 5;
            Ok(Json::Bool(false))
        } else {
            Err(Error::Parse("invalid literal".into()))
        }
    }

    fn parse_null(&mut self) -> Result<Json> {
        if self.bytes[self.pos..].starts_with(b"null") {
            self.pos += 4;
            Ok(Json::Null)
        } else {
            Err(Error::Parse("invalid literal".into()))
        }
    }

    fn parse_number(&mut self) -> Result<Json> {
        let start = self.pos;
        if self.bytes[self.pos] == b'-' {
            self.pos += 1;
        }
        while self.pos < self.bytes.len() {
            match self.bytes[self.pos] {
                b'0'..=b'9' | b'.' | b'e' | b'E' | b'+' | b'-' => self.pos += 1,
                _ => break,
            }
        }
        let raw = std::str::from_utf8(&self.bytes[start..self.pos])
            .map_err(|_| Error::Parse("invalid number token".into()))?;
        let value = raw
            .parse::<f64>()
            .map_err(|_| Error::Parse(format!("bad number {raw:?}")))?;
        Ok(Json::Number(value, raw.to_string()))
    }
}

fn utf8_char_len(first: u8) -> usize {
    if first < 0x80 {
        1
    } else if first >> 5 == 0b110 {
        2
    } else if first >> 4 == 0b1110 {
        3
    } else if first >> 3 == 0b11110 {
        4
    } else {
        1
    }
}

const ID_FIELDS: [&str; 5] = ["event_id", "eventid", "event", "id", "eid"];
const OUTCOME_FIELDS: [&str; 8] = [
    "success",
    "is_success",
    "ok",
    "succeeded",
    "y",
    "label",
    "result",
    "outcome",
];
const WEIGHT_FIELDS: [&str; 5] = ["weight", "sample_weight", "mass", "importance", "w"];

fn find_field<'a>(object: &'a Json, names: &[&str]) -> Option<&'a Json> {
    names.iter().find_map(|name| object.get(name))
}

fn parse_outcome(value: &Json) -> Result<bool> {
    match value {
        Json::Bool(b) => Ok(*b),
        Json::Number(n, raw) => {
            if *n == 0.0 {
                Ok(false)
            } else if *n == 1.0 {
                Ok(true)
            } else if let Ok(integer) = raw.parse::<i64>() {
                Ok(integer != 0)
            } else {
                Err(Error::Parse(format!("outcome number {raw} is not 0/1")))
            }
        }
        Json::String(text) => {
            match text.trim().to_ascii_lowercase().as_str() {
                "1" | "true" | "yes" | "y" | "success" | "succeeded" | "ok" | "win"
                | "positive" => Ok(true),
                "0" | "false" | "no" | "n" | "failure" | "failed" | "fail" | "loss"
                | "negative" => Ok(false),
                other => Err(Error::Parse(format!("unrecognized outcome {other:?}"))),
            }
        }
        _ => Err(Error::Parse("outcome must be bool/0/1/string".into())),
    }
}

fn parse_weight(value: &Json) -> Result<f64> {
    match value {
        Json::Number(n, _) => Ok(*n),
        Json::String(text) => text
            .trim()
            .parse::<f64>()
            .map_err(|_| Error::Parse(format!("bad weight string {text:?}"))),
        _ => Err(Error::Parse("weight must be a number".into())),
    }
}

/// Resolve a JSON event id to a fixed 128-bit dedup key. Numeric ids and
/// pure-digit strings use the exact tagged path; other strings are
/// fingerprinted.
fn resolve_id(value: &Json) -> Result<u128> {
    match value {
        Json::Number(_, raw) => {
            let digits: String = raw.chars().filter(|c| c.is_ascii_digit()).collect();
            if let Ok(id) = digits.parse::<u64>() {
                return Ok(exact_key(id));
            }
            // Floating token (e.g. 1.0): fall back to its canonical text hash.
            Ok(fingerprint_bytes(raw.as_bytes()))
        }
        Json::String(text) => {
            let trimmed = text.trim();
            if !trimmed.is_empty() && trimmed.bytes().all(|b| b.is_ascii_digit()) {
                if let Ok(id) = trimmed.parse::<u64>() {
                    return Ok(exact_key(id));
                }
            }
            Ok(fingerprint_bytes(text.as_bytes()))
        }
        _ => Err(Error::Parse("event id must be a string or number".into())),
    }
}

/// Parse one JSONL line into a record. Blank lines yield `Ok(None)`.
pub fn parse_jsonl_line(line: &str) -> Result<Option<ParsedRecord>> {
    if line.trim().is_empty() {
        return Ok(None);
    }
    let json = Parser::new(line).parse()?;
    json.as_object()
        .ok_or_else(|| Error::Parse("record must be a JSON object".into()))?;
    let id_value = find_field(&json, &ID_FIELDS)
        .ok_or_else(|| Error::Parse("record missing event id field".into()))?;
    let outcome_value = find_field(&json, &OUTCOME_FIELDS)
        .ok_or_else(|| Error::Parse("record missing success/outcome field".into()))?;
    let key = resolve_id(id_value)?;
    let success = parse_outcome(outcome_value)?;
    let weight = match find_field(&json, &WEIGHT_FIELDS) {
        Some(value) => parse_weight(value)?,
        None => 1.0,
    };
    Ok(Some(ParsedRecord {
        key,
        success,
        weight,
    }))
}

/// Parse a simple CSV/TSV document with a header row. Columns are matched with
/// the same aliases as JSONL; quote handling covers doubled quotes.
pub fn parse_csv(text: &str, delimiter: u8) -> Result<Vec<ParsedRecord>> {
    let mut lines = text.lines();
    let header = lines
        .next()
        .ok_or_else(|| Error::Parse("CSV is empty (missing header)".into()))?;
    let headers: Vec<String> = split_csv_row(header, delimiter)
        .into_iter()
        .map(|field| field.trim().to_ascii_lowercase())
        .collect();
    let id_col = headers
        .iter()
        .position(|h| ID_FIELDS.iter().any(|alias| alias == h));
    let outcome_col = headers
        .iter()
        .position(|h| OUTCOME_FIELDS.iter().any(|alias| alias == h));
    let weight_col = headers
        .iter()
        .position(|h| WEIGHT_FIELDS.iter().any(|alias| alias == h));
    let (Some(id_col), Some(outcome_col)) = (id_col, outcome_col) else {
        return Err(Error::Parse(
            "CSV header must contain an event id and an outcome column".into(),
        ));
    };

    let mut records = Vec::new();
    for (line_index, line) in lines.enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let fields = split_csv_row(line, delimiter);
        let id_text = fields.get(id_col).map(String::as_str).unwrap_or("");
        let outcome_text = fields.get(outcome_col).map(String::as_str).unwrap_or("");
        if id_text.trim().is_empty() || outcome_text.trim().is_empty() {
            return Err(Error::Parse(format!(
                "CSV row {} has empty id/outcome",
                line_index + 2
            )));
        }
        let key = resolve_id(&Json::String(id_text.trim().to_string()))?;
        let success = parse_outcome(&Json::String(outcome_text.trim().to_string()))?;
        let weight = match weight_col.and_then(|col| fields.get(col)) {
            Some(raw) if !raw.trim().is_empty() => raw
                .trim()
                .parse::<f64>()
                .map_err(|_| Error::Parse(format!("bad CSV weight {raw:?}")))?,
            _ => 1.0,
        };
        records.push(ParsedRecord {
            key,
            success,
            weight,
        });
    }
    Ok(records)
}

fn split_csv_row(line: &str, delimiter: u8) -> Vec<String> {
    let mut fields = Vec::new();
    let mut current = String::new();
    let mut quoted = false;
    let delim = delimiter as char;
    let mut chars = line.chars().peekable();
    while let Some(ch) = chars.next() {
        if quoted {
            if ch == '"' {
                if chars.peek() == Some(&'"') {
                    current.push('"');
                    chars.next();
                    continue;
                }
                quoted = false;
                continue;
            }
            current.push(ch);
        } else if ch == '"' {
            quoted = true;
        } else if ch == delim {
            fields.push(std::mem::take(&mut current));
        } else {
            current.push(ch);
        }
    }
    fields.push(current);
    fields
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_full_jsonl_record() {
        let record = parse_jsonl_line(
            r#"{"event_id": "evt-7", "success": true, "weight": 1.5, "note": "x"}"#,
        )
        .unwrap()
        .unwrap();
        assert_eq!(record.weight, 1.5);
        assert!(record.success);
        assert_ne!(record.key, 0);
    }

    #[test]
    fn numeric_id_uses_exact_key() {
        let record = parse_jsonl_line(r#"{"id": 42, "ok": 1}"#).unwrap().unwrap();
        assert_eq!(record.key, exact_key(42));
        assert!(record.success);
        assert_eq!(record.weight, 1.0);
    }

    #[test]
    fn blank_line_is_none() {
        assert!(parse_jsonl_line("   \n").unwrap().is_none());
    }

    #[test]
    fn accepts_string_labels_and_weights() {
        let record = parse_jsonl_line(r#"{"eventId":"a1","result":"failure","w":"1e18"}"#)
            .unwrap()
            .unwrap();
        assert!(!record.success);
        assert_eq!(record.weight, 1e18);
    }

    #[test]
    fn rejects_bad_outcome() {
        assert!(parse_jsonl_line(r#"{"id":1,"success":"maybe"}"#).is_err());
    }

    #[test]
    fn parses_csv_with_aliases() {
        let csv = "event_id,success,sample_weight\n1,true,2.0\n2,0,\n";
        let records = parse_csv(csv, b',').unwrap();
        assert_eq!(records.len(), 2);
        assert!(records[0].success);
        assert_eq!(records[0].weight, 2.0);
        assert!(!records[1].success);
        assert_eq!(records[1].weight, 1.0);
    }
}
