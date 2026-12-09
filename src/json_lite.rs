use crate::error::{ContingencyError, Result};

#[derive(Debug, Clone)]
pub enum JsonValue {
    Null,
    Bool(bool),
    Number(String),
    String(String),
    Array(Vec<JsonValue>),
    Object(Vec<(String, JsonValue)>),
}

impl JsonValue {
    pub fn as_str(&self) -> Option<&str> {
        match self {
            Self::String(value) => Some(value.as_str()),
            Self::Number(value) => Some(value.as_str()),
            _ => None,
        }
    }

    pub fn as_u128(&self) -> Option<u128> {
        match self {
            Self::Number(raw) => raw.trim().parse::<u128>().ok(),
            Self::String(raw) => raw.trim().parse::<u128>().ok(),
            _ => None,
        }
    }

    pub fn get(&self, key: &str) -> Option<&JsonValue> {
        match self {
            Self::Object(entries) => entries
                .iter()
                .find(|(candidate, _)| candidate == key)
                .map(|(_, value)| value),
            _ => None,
        }
    }

    pub fn as_array(&self) -> Option<&Vec<JsonValue>> {
        match self {
            Self::Array(values) => Some(values),
            _ => None,
        }
    }

    pub fn as_object(&self) -> Option<&Vec<(String, JsonValue)>> {
        match self {
            Self::Object(entries) => Some(entries),
            _ => None,
        }
    }
}

pub fn parse(input: &str) -> Result<JsonValue> {
    let mut parser = Parser {
        chars: input.chars().collect(),
        position: 0,
    };
    parser.skip_whitespace();
    let value = parser.parse_value()?;
    parser.skip_whitespace();
    if parser.position != parser.chars.len() {
        return Err(ContingencyError::InvalidInput {
            message: "trailing characters after JSON value".to_owned(),
        });
    }
    Ok(value)
}

struct Parser {
    chars: Vec<char>,
    position: usize,
}

impl Parser {
    fn peek(&self) -> Option<char> {
        self.chars.get(self.position).copied()
    }

    fn next(&mut self) -> Option<char> {
        let value = self.peek();
        if value.is_some() {
            self.position += 1;
        }
        value
    }

    fn expect(&mut self, expected: char) -> Result<()> {
        match self.next() {
            Some(actual) if actual == expected => Ok(()),
            Some(actual) => Err(ContingencyError::InvalidInput {
                message: format!(
                    "expected {expected:?}, found {actual:?} at {}",
                    self.position
                ),
            }),
            None => Err(ContingencyError::InvalidInput {
                message: format!("expected {expected:?} at end of JSON"),
            }),
        }
    }

    fn skip_whitespace(&mut self) {
        while matches!(self.peek(), Some(' ' | '\t' | '\n' | '\r')) {
            self.position += 1;
        }
    }

    fn parse_value(&mut self) -> Result<JsonValue> {
        self.skip_whitespace();
        match self.peek() {
            Some('{') => self.parse_object(),
            Some('[') => self.parse_array(),
            Some('"') => Ok(JsonValue::String(self.parse_string()?)),
            Some('t') | Some('f') => self.parse_bool(),
            Some('n') => self.parse_null(),
            Some(character) if character == '-' || character.is_ascii_digit() => {
                self.parse_number()
            }
            Some(character) => Err(ContingencyError::InvalidInput {
                message: format!(
                    "unexpected JSON character {character:?} at {}",
                    self.position
                ),
            }),
            None => Err(ContingencyError::InvalidInput {
                message: "unexpected end of JSON".to_owned(),
            }),
        }
    }

    fn parse_object(&mut self) -> Result<JsonValue> {
        self.expect('{')?;
        let mut entries = Vec::new();
        self.skip_whitespace();
        if matches!(self.peek(), Some('}')) {
            self.next();
            return Ok(JsonValue::Object(entries));
        }
        loop {
            self.skip_whitespace();
            let key = self.parse_string()?;
            self.skip_whitespace();
            self.expect(':')?;
            let value = self.parse_value()?;
            entries.push((key, value));
            self.skip_whitespace();
            match self.next() {
                Some(',') => continue,
                Some('}') => break,
                Some(character) => {
                    return Err(ContingencyError::InvalidInput {
                        message: format!("expected ',' or '}}', found {character:?}"),
                    })
                }
                None => {
                    return Err(ContingencyError::InvalidInput {
                        message: "unterminated JSON object".to_owned(),
                    })
                }
            }
        }
        Ok(JsonValue::Object(entries))
    }

    fn parse_array(&mut self) -> Result<JsonValue> {
        self.expect('[')?;
        let mut values = Vec::new();
        self.skip_whitespace();
        if matches!(self.peek(), Some(']')) {
            self.next();
            return Ok(JsonValue::Array(values));
        }
        loop {
            values.push(self.parse_value()?);
            self.skip_whitespace();
            match self.next() {
                Some(',') => continue,
                Some(']') => break,
                Some(character) => {
                    return Err(ContingencyError::InvalidInput {
                        message: format!("expected ',' or ']', found {character:?}"),
                    })
                }
                None => {
                    return Err(ContingencyError::InvalidInput {
                        message: "unterminated JSON array".to_owned(),
                    })
                }
            }
        }
        Ok(JsonValue::Array(values))
    }

    #[allow(clippy::collapsible_if)]
    fn parse_string(&mut self) -> Result<String> {
        self.expect('"')?;
        let mut result = String::new();
        loop {
            match self.next() {
                Some('"') => return Ok(result),
                Some('\\') => {
                    let escape = self.next().ok_or_else(|| ContingencyError::InvalidInput {
                        message: "unterminated JSON escape".to_owned(),
                    })?;
                    match escape {
                        '"' => result.push('"'),
                        '\\' => result.push('\\'),
                        '/' => result.push('/'),
                        'b' => result.push('\u{0008}'),
                        'f' => result.push('\u{000C}'),
                        'n' => result.push('\n'),
                        'r' => result.push('\r'),
                        't' => result.push('\t'),
                        'u' => {
                            let mut code_unit = 0_u32;
                            for _ in 0..4 {
                                let digit =
                                    self.next().ok_or_else(|| ContingencyError::InvalidInput {
                                        message: "bad unicode escape".to_owned(),
                                    })?;
                                let value = digit.to_digit(16).ok_or_else(|| {
                                    ContingencyError::InvalidInput {
                                        message: "bad hex digit in unicode escape".to_owned(),
                                    }
                                })?;
                                code_unit = code_unit * 16 + value;
                            }
                            if (0xD800..=0xDBFF).contains(&code_unit) {
                                if self.peek() == Some('\\') {
                                    self.next();
                                    if self.peek() == Some('u') {
                                        self.next();
                                        let mut low = 0_u32;
                                        for _ in 0..4 {
                                            let digit = self.next().ok_or_else(|| {
                                                ContingencyError::InvalidInput {
                                                    message: "bad surrogate escape".to_owned(),
                                                }
                                            })?;
                                            low = low * 16 + digit.to_digit(16).unwrap_or(0);
                                        }
                                        if (0xDC00..=0xDFFF).contains(&low) {
                                            let codepoint = 0x1_0000
                                                + ((code_unit - 0xD800) << 10)
                                                + (low - 0xDC00);
                                            if let Some(character) = char::from_u32(codepoint) {
                                                result.push(character);
                                            }
                                            continue;
                                        }
                                    }
                                }
                            }
                            if let Some(character) = char::from_u32(code_unit) {
                                result.push(character);
                            }
                        }
                        other => {
                            return Err(ContingencyError::InvalidInput {
                                message: format!("unknown JSON escape \\{other}"),
                            })
                        }
                    }
                }
                Some(character) => result.push(character),
                None => {
                    return Err(ContingencyError::InvalidInput {
                        message: "unterminated JSON string".to_owned(),
                    })
                }
            }
        }
    }

    fn parse_bool(&mut self) -> Result<JsonValue> {
        if self.chars[self.position..].starts_with(&['t', 'r', 'u', 'e']) {
            self.position += 4;
            Ok(JsonValue::Bool(true))
        } else if self.chars[self.position..].starts_with(&['f', 'a', 'l', 's', 'e']) {
            self.position += 5;
            Ok(JsonValue::Bool(false))
        } else {
            Err(ContingencyError::InvalidInput {
                message: "invalid JSON boolean".to_owned(),
            })
        }
    }

    fn parse_null(&mut self) -> Result<JsonValue> {
        if self.chars[self.position..].starts_with(&['n', 'u', 'l', 'l']) {
            self.position += 4;
            Ok(JsonValue::Null)
        } else {
            Err(ContingencyError::InvalidInput {
                message: "invalid JSON null".to_owned(),
            })
        }
    }

    fn parse_number(&mut self) -> Result<JsonValue> {
        let start = self.position;
        if self.peek() == Some('-') {
            self.position += 1;
        }
        while matches!(self.peek(), Some(character) if character.is_ascii_digit() || matches!(character, '.' | 'e' | 'E' | '+' | '-'))
        {
            self.position += 1;
        }
        let raw: String = self.chars[start..self.position].iter().collect();
        Ok(JsonValue::Number(raw))
    }
}
